"""
db/vector_store.py — Vector similarity search using pgvector.

Uses Anthropic's API to generate embeddings, then stores and
searches them in PostgreSQL via pgvector.

Falls back to keyword search if embeddings are unavailable.
"""

import json
import logging
import math
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

import httpx
from sqlalchemy import select, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import MemoryEmbedding, MemoryType, ProjectMemory
from core.config import settings

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "voyage-3"          # Anthropic's embedding model
EMBEDDING_DIMS  = 1024
SIMILARITY_THRESHOLD = 0.75           # minimum cosine similarity to return


class VectorStore:
    """
    Manages memory storage and semantic retrieval.

    Flow:
      store()  → generate embedding → save ProjectMemory + MemoryEmbedding
      search() → generate query embedding → cosine similarity → return top-k
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    # ── Embedding generation ──────────────────────────────────────────────────

    async def _get_embedding(self, text: str) -> Optional[List[float]]:
        """
        Call Anthropic Voyage API to get text embedding.
        Falls back to a simple TF-IDF-like hash vector if API fails.
        """
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(
                    "https://api.voyageai.com/v1/embeddings",
                    headers={
                        "Authorization": f"Bearer {settings.ANTHROPIC_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": EMBEDDING_MODEL,
                        "input": text[:8000],  # cap input size
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return data["data"][0]["embedding"]
        except Exception as e:
            logger.warning(f"Embedding API failed: {e} — using fallback")

        # Fallback: simple hash-based pseudo-embedding
        return self._fallback_embedding(text)

    def _fallback_embedding(self, text: str) -> List[float]:
        """
        Simple deterministic pseudo-embedding when API is unavailable.
        Based on character n-gram frequencies — not semantic but consistent.
        """
        dims = 128  # smaller fallback
        vec = [0.0] * dims
        words = text.lower().split()
        for word in words:
            h = hash(word) % dims
            vec[h] += 1.0
        # Normalize
        magnitude = math.sqrt(sum(x*x for x in vec)) or 1.0
        return [x / magnitude for x in vec]

    def _cosine_similarity(self, a: List[float], b: List[float]) -> float:
        """Compute cosine similarity between two vectors."""
        if len(a) != len(b):
            # Pad shorter vector
            max_len = max(len(a), len(b))
            a = a + [0.0] * (max_len - len(a))
            b = b + [0.0] * (max_len - len(b))

        dot = sum(x * y for x, y in zip(a, b))
        mag_a = math.sqrt(sum(x * x for x in a)) or 1.0
        mag_b = math.sqrt(sum(x * x for x in b)) or 1.0
        return dot / (mag_a * mag_b)

    # ── Storage ───────────────────────────────────────────────────────────────

    async def store(
        self,
        project_name: str,
        memory_type: MemoryType,
        title: str,
        content: str,
        phase_name: Optional[str] = None,
        tags: Optional[List[str]] = None,
        importance: float = 0.5,
        run_id: Optional[str] = None,
    ) -> ProjectMemory:
        """Store a memory with its embedding."""

        # Create memory record
        memory = ProjectMemory(
            project_name=project_name,
            memory_type=memory_type,
            title=title,
            content=content[:10000],
            phase_name=phase_name,
            tags=tags or [],
            importance=importance,
            run_id=UUID(run_id) if run_id else None,
        )
        self.session.add(memory)
        await self.session.flush()

        # Generate and store embedding
        embedding_text = f"{title}\n{content}"
        embedding = await self._get_embedding(embedding_text)

        if embedding:
            emb = MemoryEmbedding(
                memory_id=memory.id,
                embedding=embedding,
                model=EMBEDDING_MODEL,
                dimensions=len(embedding),
            )
            self.session.add(emb)
            await self.session.flush()

        logger.info(
            f"💾 Memory stored: [{memory_type.value}] {title[:50]} "
            f"(project={project_name})"
        )
        return memory

    # ── Retrieval ─────────────────────────────────────────────────────────────

    async def search(
        self,
        query: str,
        project_name: Optional[str] = None,
        memory_types: Optional[List[MemoryType]] = None,
        top_k: int = 5,
        min_similarity: float = SIMILARITY_THRESHOLD,
    ) -> List[Dict[str, Any]]:
        """
        Semantic search over stored memories.
        Returns top-k most similar memories with similarity scores.
        """
        # Generate query embedding
        query_embedding = await self._get_embedding(query)
        if not query_embedding:
            return await self._keyword_search(query, project_name, memory_types, top_k)

        # Fetch candidate memories with embeddings
        stmt = (
            select(ProjectMemory, MemoryEmbedding)
            .join(MemoryEmbedding, MemoryEmbedding.memory_id == ProjectMemory.id)
        )
        if project_name:
            stmt = stmt.where(ProjectMemory.project_name == project_name)
        if memory_types:
            stmt = stmt.where(ProjectMemory.memory_type.in_(memory_types))

        result = await self.session.execute(stmt)
        rows = result.all()

        # Compute cosine similarities in Python
        scored: List[Tuple[float, ProjectMemory]] = []
        for memory, embedding_row in rows:
            stored_emb = embedding_row.embedding
            if isinstance(stored_emb, list):
                sim = self._cosine_similarity(query_embedding, stored_emb)
                if sim >= min_similarity:
                    scored.append((sim, memory))

        # Sort by similarity descending
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:top_k]

        # Increment use_count for retrieved memories
        for _, memory in top:
            memory.use_count = (memory.use_count or 0) + 1
        await self.session.flush()

        return [
            {
                "similarity": round(sim, 3),
                "memory": mem.to_dict(),
            }
            for sim, mem in top
        ]

    async def _keyword_search(
        self,
        query: str,
        project_name: Optional[str],
        memory_types: Optional[List[MemoryType]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """Fallback: simple keyword search when embeddings unavailable."""
        stmt = select(ProjectMemory)
        if project_name:
            stmt = stmt.where(ProjectMemory.project_name == project_name)
        if memory_types:
            stmt = stmt.where(ProjectMemory.memory_type.in_(memory_types))
        stmt = stmt.order_by(
            ProjectMemory.importance.desc(),
            ProjectMemory.use_count.desc(),
        ).limit(top_k * 3)

        result = await self.session.execute(stmt)
        memories = result.scalars().all()

        # Simple keyword scoring
        query_words = set(query.lower().split())
        scored = []
        for mem in memories:
            text = f"{mem.title} {mem.content}".lower()
            matches = sum(1 for w in query_words if w in text)
            if matches > 0:
                scored.append((matches / len(query_words), mem))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {"similarity": round(s, 3), "memory": m.to_dict()}
            for s, m in scored[:top_k]
        ]

    # ── Memory management ─────────────────────────────────────────────────────

    async def list_memories(
        self,
        project_name: Optional[str] = None,
        memory_type: Optional[MemoryType] = None,
        limit: int = 50,
    ) -> List[Dict]:
        stmt = select(ProjectMemory).order_by(
            ProjectMemory.importance.desc(),
            ProjectMemory.created_at.desc(),
        ).limit(limit)
        if project_name:
            stmt = stmt.where(ProjectMemory.project_name == project_name)
        if memory_type:
            stmt = stmt.where(ProjectMemory.memory_type == memory_type)

        result = await self.session.execute(stmt)
        return [m.to_dict() for m in result.scalars().all()]

    async def delete_memory(self, memory_id: str) -> bool:
        result = await self.session.execute(
            select(ProjectMemory).where(
                ProjectMemory.id == UUID(memory_id)
            )
        )
        memory = result.scalar_one_or_none()
        if not memory:
            return False
        await self.session.delete(memory)
        await self.session.flush()
        return True

    async def get_memory_stats(self) -> Dict[str, Any]:
        total = await self.session.execute(
            select(func.count()).select_from(ProjectMemory)
        )
        by_type = await self.session.execute(
            select(ProjectMemory.memory_type, func.count())
            .group_by(ProjectMemory.memory_type)
        )
        return {
            "total_memories": total.scalar() or 0,
            "by_type": {
                row[0].value: row[1] for row in by_type.all()
            },
        }