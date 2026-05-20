"""
core/dead_letter_queue.py — Dead Letter Queue for failed agent messages

When an agent fails after all retries:
  1. Message goes to DLQ instead of disappearing
  2. DLQ stores it in Redis with full context
  3. Admin can inspect, replay, or dismiss failed messages
  4. Alerts are logged for monitoring

This prevents silent failures and enables recovery.
"""

import json
import logging
import time
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

DLQ_KEY        = "sdlc:dlq:messages"
DLQ_MAX_SIZE   = 1000
DLQ_TTL_DAYS   = 7


@dataclass
class DLQMessage:
    """A failed message stored in the dead letter queue."""
    id:           str
    run_id:       str
    agent_name:   str
    topic:        str
    payload:      Dict[str, Any]
    error:        str
    retry_count:  int
    failed_at:    float
    context:      Dict[str, Any]

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "DLQMessage":
        return cls(**data)


class DeadLetterQueue:
    """
    Redis-backed dead letter queue.
    Falls back to in-memory list if Redis unavailable.
    """

    def __init__(self):
        self._redis     = None
        self._memory:   List[Dict] = []   # fallback

    async def init_redis(self, redis_url: str) -> None:
        try:
            import redis.asyncio as aioredis
            self._redis = await aioredis.from_url(redis_url, decode_responses=True)
            logger.info("✅ DeadLetterQueue connected to Redis")
        except Exception as e:
            logger.warning(f"DLQ Redis unavailable: {e} — using memory fallback")

    # ── Enqueue ───────────────────────────────────────────────────────────────

    async def push(
        self,
        run_id:      str,
        agent_name:  str,
        topic:       str,
        payload:     Dict[str, Any],
        error:       str,
        retry_count: int = 0,
        context:     Optional[Dict] = None,
    ) -> str:
        """Push a failed message to DLQ. Returns message ID."""
        import uuid
        msg_id = str(uuid.uuid4())[:8]

        msg = DLQMessage(
            id=msg_id,
            run_id=run_id,
            agent_name=agent_name,
            topic=topic,
            payload=payload,
            error=error,
            retry_count=retry_count,
            failed_at=time.time(),
            context=context or {},
        )

        logger.warning(
            f"💀 DLQ: [{agent_name}] failed after {retry_count} retries "
            f"on topic '{topic}' | run={run_id} | error={error[:100]}"
        )

        if self._redis:
            await self._push_redis(msg)
        else:
            self._push_memory(msg)

        return msg_id

    async def _push_redis(self, msg: DLQMessage) -> None:
        try:
            data = json.dumps(msg.to_dict())
            # Use sorted set with timestamp as score for ordering
            await self._redis.zadd(DLQ_KEY, {data: msg.failed_at})
            # Trim to max size (keep most recent)
            size = await self._redis.zcard(DLQ_KEY)
            if size > DLQ_MAX_SIZE:
                await self._redis.zremrangebyrank(DLQ_KEY, 0, size - DLQ_MAX_SIZE - 1)
            # Set TTL on the key
            await self._redis.expire(DLQ_KEY, DLQ_TTL_DAYS * 86400)
        except Exception as e:
            logger.error(f"DLQ Redis push failed: {e}")
            self._push_memory(msg)

    def _push_memory(self, msg: DLQMessage) -> None:
        self._memory.append(msg.to_dict())
        if len(self._memory) > DLQ_MAX_SIZE:
            self._memory = self._memory[-DLQ_MAX_SIZE:]

    # ── Inspect ───────────────────────────────────────────────────────────────

    async def list(
        self,
        limit:  int = 50,
        offset: int = 0,
    ) -> List[Dict]:
        """List DLQ messages (most recent first)."""
        if self._redis:
            return await self._list_redis(limit, offset)
        return list(reversed(self._memory))[offset:offset+limit]

    async def _list_redis(self, limit: int, offset: int) -> List[Dict]:
        try:
            # Get most recent messages (highest scores = latest timestamps)
            items = await self._redis.zrevrangebyscore(
                DLQ_KEY, "+inf", "-inf",
                start=offset, num=limit,
            )
            return [json.loads(item) for item in items]
        except Exception as e:
            logger.error(f"DLQ list failed: {e}")
            return []

    async def count(self) -> int:
        if self._redis:
            try:
                return await self._redis.zcard(DLQ_KEY)
            except Exception:
                pass
        return len(self._memory)

    async def get(self, msg_id: str) -> Optional[Dict]:
        """Get a specific DLQ message by ID."""
        messages = await self.list(limit=DLQ_MAX_SIZE)
        for msg in messages:
            if msg.get("id") == msg_id:
                return msg
        return None

    # ── Replay ────────────────────────────────────────────────────────────────

    async def replay(self, msg_id: str, bus) -> bool:
        """
        Re-publish a DLQ message back onto the message bus.
        Removes it from DLQ on success.
        """
        msg_data = await self.get(msg_id)
        if not msg_data:
            return False

        try:
            from core.message_bus import Message
            msg = Message(
                topic=msg_data["topic"],
                sender="dlq_replay",
                payload=msg_data["payload"],
            )
            await bus.publish(msg)
            await self.dismiss(msg_id)
            logger.info(f"♻️  DLQ: Replayed message {msg_id}")
            return True
        except Exception as e:
            logger.error(f"DLQ replay failed for {msg_id}: {e}")
            return False

    async def dismiss(self, msg_id: str) -> bool:
        """Remove a message from DLQ without replaying."""
        if self._redis:
            try:
                messages = await self._list_redis(DLQ_MAX_SIZE, 0)
                for raw in messages:
                    if raw.get("id") == msg_id:
                        await self._redis.zrem(DLQ_KEY, json.dumps(raw))
                        return True
            except Exception as e:
                logger.error(f"DLQ dismiss failed: {e}")
        else:
            original = len(self._memory)
            self._memory = [m for m in self._memory if m.get("id") != msg_id]
            return len(self._memory) < original
        return False

    async def clear(self) -> int:
        """Clear all DLQ messages. Returns count cleared."""
        count = await self.count()
        if self._redis:
            try:
                await self._redis.delete(DLQ_KEY)
            except Exception:
                pass
        self._memory.clear()
        return count


# Shared instance
dead_letter_queue = DeadLetterQueue()