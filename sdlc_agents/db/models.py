"""
db/models.py — SQLAlchemy async models.
Now includes User, AuditLog tables for auth + audit trail.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, Column, DateTime, Enum, Float, ForeignKey,
    Integer, String, Text, UniqueConstraint, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, relationship
from sqlalchemy.sql import func

from core.config import settings


class Base(DeclarativeBase):
    pass


# ── Enums ─────────────────────────────────────────────────────────────────────

class RunStatus(str, enum.Enum):
    PENDING   = "pending"
    RUNNING   = "running"
    COMPLETED = "completed"
    FAILED    = "failed"
    TIMEOUT   = "timeout"


class PhaseStatus(str, enum.Enum):
    PENDING           = "pending"
    RUNNING           = "running"
    COMPLETED         = "completed"
    FAILED            = "failed"
    SKIPPED           = "skipped"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED          = "approved"
    REJECTED          = "rejected"


class MemoryType(str, enum.Enum):
    REQUIREMENT  = "requirement"
    DESIGN       = "design"
    CODE_PATTERN = "code_pattern"
    BUG_FIX      = "bug_fix"
    DECISION     = "decision"
    CONVENTION   = "convention"


class UserRole(str, enum.Enum):
    ADMIN    = "admin"     # full access + user management
    OPERATOR = "operator"  # create runs, approve HITL
    VIEWER   = "viewer"    # read-only


class AuditAction(str, enum.Enum):
    LOGIN          = "login"
    LOGOUT         = "logout"
    REGISTER       = "register"
    RUN_CREATE     = "run_create"
    RUN_DELETE     = "run_delete"
    PHASE_APPROVE  = "phase_approve"
    PHASE_REJECT   = "phase_reject"
    LLM_OVERRIDE   = "llm_override"
    USER_CREATE    = "user_create"
    USER_UPDATE    = "user_update"
    USER_DELETE    = "user_delete"
    MEMORY_DELETE  = "memory_delete"
    SANDBOX_RUN    = "sandbox_run"


# ── User ──────────────────────────────────────────────────────────────────────

class User(Base):
    """System user with role-based access."""
    __tablename__ = "users"

    id            = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email         = Column(String(255), unique=True, nullable=False, index=True)
    username      = Column(String(100), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    role          = Column(Enum(UserRole), default=UserRole.VIEWER, nullable=False)
    is_active     = Column(Boolean, default=True, nullable=False)
    last_login    = Column(DateTime(timezone=True), nullable=True)
    created_at    = Column(DateTime(timezone=True), server_default=func.now())
    updated_at    = Column(DateTime(timezone=True), onupdate=func.now())

    # relationships
    pipeline_runs = relationship("PipelineRun", back_populates="owner")
    audit_logs    = relationship("AuditLog", back_populates="user")

    def to_dict(self):
        return {
            "id":         str(self.id),
            "email":      self.email,
            "username":   self.username,
            "role":       self.role.value if self.role else None,
            "is_active":  self.is_active,
            "last_login": self.last_login.isoformat() if self.last_login else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# ── Audit Log ─────────────────────────────────────────────────────────────────

class AuditLog(Base):
    """Immutable audit trail of all user actions."""
    __tablename__ = "audit_logs"

    id         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id    = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    action     = Column(Enum(AuditAction), nullable=False, index=True)
    resource   = Column(String(100), nullable=True)   # e.g. "run", "phase", "user"
    resource_id= Column(String(100), nullable=True)   # id of the resource
    details    = Column(JSONB, nullable=True)          # extra context
    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)

    user = relationship("User", back_populates="audit_logs")

    def to_dict(self):
        return {
            "id":          str(self.id),
            "user_id":     str(self.user_id) if self.user_id else None,
            "action":      self.action.value if self.action else None,
            "resource":    self.resource,
            "resource_id": self.resource_id,
            "details":     self.details,
            "ip_address":  self.ip_address,
            "created_at":  self.created_at.isoformat() if self.created_at else None,
        }


# ── Pipeline Run ──────────────────────────────────────────────────────────────

class PipelineRun(Base):
    __tablename__ = "pipeline_runs"

    id            = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id      = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    project_name  = Column(String(255), nullable=False, index=True)
    brief         = Column(Text, nullable=False)
    status        = Column(Enum(RunStatus), default=RunStatus.PENDING, nullable=False, index=True)
    elapsed_secs  = Column(Float, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at    = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at  = Column(DateTime(timezone=True), nullable=True)

    owner      = relationship("User", back_populates="pipeline_runs")
    phases     = relationship("PhaseResult", back_populates="run",
                              cascade="all, delete-orphan", order_by="PhaseResult.phase_order")
    agent_logs = relationship("AgentLog", back_populates="run", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id":           str(self.id),
            "owner_id":     str(self.owner_id) if self.owner_id else None,
            "project_name": self.project_name,
            "brief":        self.brief,
            "status":       self.status.value if self.status else None,
            "elapsed_secs": self.elapsed_secs,
            "error_message":self.error_message,
            "created_at":   self.created_at.isoformat() if self.created_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "phases":       [p.to_dict() for p in (self.phases or [])],
        }


# ── Phase Result ──────────────────────────────────────────────────────────────

class PhaseResult(Base):
    __tablename__ = "phase_results"
    __table_args__ = (UniqueConstraint("run_id", "phase_name"),)

    id            = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id        = Column(UUID(as_uuid=True), ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    phase_name    = Column(String(100), nullable=False)
    phase_order   = Column(Integer, nullable=False)
    status        = Column(Enum(PhaseStatus), default=PhaseStatus.PENDING, nullable=False)
    agent_name    = Column(String(100), nullable=True)
    raw_output    = Column(Text, nullable=True)
    structured    = Column(JSONB, nullable=True)
    extra_meta    = Column(JSONB, nullable=True)
    is_checkpoint = Column(Boolean, default=False, nullable=False)
    user_feedback = Column(Text, nullable=True)
    approved_at   = Column(DateTime(timezone=True), nullable=True)
    retry_count   = Column(Integer, default=0, nullable=False)
    started_at    = Column(DateTime(timezone=True), nullable=True)
    completed_at  = Column(DateTime(timezone=True), nullable=True)

    run = relationship("PipelineRun", back_populates="phases")

    def to_dict(self):
        return {
            "id":            str(self.id),
            "phase_name":    self.phase_name,
            "phase_order":   self.phase_order,
            "status":        self.status.value if self.status else None,
            "agent_name":    self.agent_name,
            "raw_output":    self.raw_output,
            "structured":    self.structured,
            "extra_meta":    self.extra_meta or {},
            "is_checkpoint": self.is_checkpoint,
            "user_feedback": self.user_feedback,
            "approved_at":   self.approved_at.isoformat() if self.approved_at else None,
            "retry_count":   self.retry_count,
            "started_at":    self.started_at.isoformat() if self.started_at else None,
            "completed_at":  self.completed_at.isoformat() if self.completed_at else None,
        }


# ── Agent Log ─────────────────────────────────────────────────────────────────

class AgentLog(Base):
    __tablename__ = "agent_logs"

    id         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id     = Column(UUID(as_uuid=True), ForeignKey("pipeline_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_name = Column(String(100), nullable=False)
    event_type = Column(String(50), nullable=False)
    topic      = Column(String(100), nullable=True)
    message    = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    run = relationship("PipelineRun", back_populates="agent_logs")


# ── Memory ────────────────────────────────────────────────────────────────────

class ProjectMemory(Base):
    __tablename__ = "project_memories"

    id           = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id       = Column(UUID(as_uuid=True), ForeignKey("pipeline_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    project_name = Column(String(255), nullable=False, index=True)
    memory_type  = Column(Enum(MemoryType), nullable=False, index=True)
    phase_name   = Column(String(100), nullable=True)
    title        = Column(String(500), nullable=False)
    content      = Column(Text, nullable=False)
    tags         = Column(JSONB, default=list)
    importance   = Column(Float, default=0.5)
    use_count    = Column(Integer, default=0)
    created_at   = Column(DateTime(timezone=True), server_default=func.now())
    updated_at   = Column(DateTime(timezone=True), onupdate=func.now())

    embeddings = relationship("MemoryEmbedding", back_populates="memory", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id":           str(self.id),
            "project_name": self.project_name,
            "memory_type":  self.memory_type.value if self.memory_type else None,
            "phase_name":   self.phase_name,
            "title":        self.title,
            "content":      self.content,
            "tags":         self.tags or [],
            "importance":   self.importance,
            "use_count":    self.use_count,
            "created_at":   self.created_at.isoformat() if self.created_at else None,
        }


class MemoryEmbedding(Base):
    __tablename__ = "memory_embeddings"

    id         = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    memory_id  = Column(UUID(as_uuid=True), ForeignKey("project_memories.id", ondelete="CASCADE"), nullable=False, index=True)
    embedding  = Column(JSONB, nullable=False)
    model      = Column(String(100), default="text-embedding-3-small")
    dimensions = Column(Integer, default=1536)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    memory = relationship("ProjectMemory", back_populates="embeddings")


# ── Engine & Session ──────────────────────────────────────────────────────────

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=(settings.LOG_LEVEL == "DEBUG"),
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))

        # Create enums safely
        enums = {
            "runstatus":   "('pending','running','completed','failed','timeout')",
            "phasestatus": "('pending','running','completed','failed','skipped','awaiting_approval','approved','rejected')",
            "memorytype":  "('requirement','design','code_pattern','bug_fix','decision','convention')",
            "userrole":    "('admin','operator','viewer')",
            "auditaction": "('login','logout','register','run_create','run_delete','phase_approve','phase_reject','llm_override','user_create','user_update','user_delete','memory_delete','sandbox_run')",
        }
        for name, values in enums.items():
            await conn.execute(text(f"""
                DO $$ BEGIN
                    CREATE TYPE {name} AS ENUM {values};
                EXCEPTION WHEN duplicate_object THEN null; END $$;
            """))

        # Safe enum value additions
        safe_additions = [
            ("phasestatus", "awaiting_approval"),
            ("phasestatus", "approved"),
            ("phasestatus", "rejected"),
        ]
        for enum_name, value in safe_additions:
            await conn.execute(text(f"""
                DO $$ BEGIN
                    ALTER TYPE {enum_name} ADD VALUE IF NOT EXISTS '{value}';
                EXCEPTION WHEN duplicate_object THEN null; END $$;
            """))

        await conn.run_sync(Base.metadata.create_all)


import logging
logger = logging.getLogger(__name__)


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()