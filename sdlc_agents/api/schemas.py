"""
api/schemas.py — Pydantic v2 request/response models.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID
from pydantic import BaseModel, Field


class RunCreateRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=255)
    brief: str = Field(..., min_length=20)


# ── HITL schemas ──────────────────────────────────────────────────────────────

class ApprovalRequest(BaseModel):
    feedback: Optional[str] = Field(None, description="Optional user feedback or edits")


class RejectionRequest(BaseModel):
    feedback: str = Field(..., min_length=1,
                          description="Required — tell the agent what to fix")


# ── Phase & Run responses ─────────────────────────────────────────────────────

class PhaseResultResponse(BaseModel):
    id: UUID
    phase_name: str
    phase_order: int
    status: str
    agent_name: Optional[str]
    raw_output: Optional[str]
    structured: Optional[Dict[str, Any]]
    extra_meta: Dict[str, Any] = {}
    is_checkpoint: bool = False
    user_feedback: Optional[str]
    approved_at: Optional[datetime]
    started_at: Optional[datetime]
    completed_at: Optional[datetime]

    model_config = {"from_attributes": True}


class RunResponse(BaseModel):
    id: UUID
    project_name: str
    brief: str
    status: str
    elapsed_secs: Optional[float]
    error_message: Optional[str]
    created_at: datetime
    completed_at: Optional[datetime]
    phases: List[PhaseResultResponse] = []

    model_config = {"from_attributes": True}


class RunSummaryResponse(BaseModel):
    id: UUID
    project_name: str
    status: str
    elapsed_secs: Optional[float]
    created_at: datetime
    completed_at: Optional[datetime]
    phase_count: int = 0

    model_config = {"from_attributes": True}


class StatsResponse(BaseModel):
    total_runs: int
    completed_runs: int
    avg_elapsed_secs: float


class AgentLogResponse(BaseModel):
    id: UUID
    agent_name: str
    event_type: str
    topic: Optional[str]
    message: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True}


class CheckpointResponse(BaseModel):
    run_id: str
    phase_name: str
    phase_order: int
    raw_output: Optional[str]
    structured: Optional[Dict[str, Any]]
    is_checkpoint: bool
    status: str

# ── Memory schemas ────────────────────────────────────────────────────────────

class MemoryResponse(BaseModel):
    id: str
    project_name: str
    memory_type: str
    phase_name: Optional[str]
    title: str
    content: str
    tags: List[str] = []
    importance: float
    use_count: int
    created_at: Optional[datetime]


class MemorySearchRequest(BaseModel):
    query: str = Field(..., min_length=3)
    project_name: Optional[str] = None
    top_k: int = Field(default=5, ge=1, le=20)


class MemorySearchResult(BaseModel):
    similarity: float
    memory: MemoryResponse


class MemoryStatsResponse(BaseModel):
    total_memories: int
    by_type: Dict[str, int]

# ── Sandbox schemas ───────────────────────────────────────────────────────────

class TestResultItem(BaseModel):
    name: str
    status: str
    duration: float = 0
    message: str = ""


class SandboxExecutionResponse(BaseModel):
    overall_status: str
    summary: str
    success: bool
    passed: int = 0
    failed: int = 0
    total: int = 0
    syntax_errors: List[Dict[str, Any]] = []
    import_errors: List[Dict[str, Any]] = []
    test_results: List[TestResultItem] = []
    stdout: str = ""
    has_test_failures: bool = False


class SandboxRunRequest(BaseModel):
    files: List[Dict[str, Any]]
    run_tests: bool = True
    timeout: int = Field(default=60, ge=10, le=120)

# ── Sandbox schemas ───────────────────────────────────────────────────────────

class TestResultItem(BaseModel):
    name: str
    status: str
    duration: float = 0
    message: str = ""


class SandboxExecutionResponse(BaseModel):
    overall_status: str
    summary: str
    success: bool
    passed: int = 0
    failed: int = 0
    total: int = 0
    syntax_errors: List[Dict[str, Any]] = []
    import_errors: List[Dict[str, Any]] = []
    test_results: List[TestResultItem] = []
    stdout: str = ""
    has_test_failures: bool = False


class SandboxRunRequest(BaseModel):
    files: List[Dict[str, Any]]
    run_tests: bool = True
    timeout: int = Field(default=60, ge=10, le=120)

# ── LLM Router schemas ────────────────────────────────────────────────────────

class ModelOverrideRequest(BaseModel):
    agent_name: str
    provider: str = Field(..., description="anthropic|openai|gemini|ollama")
    model: str
    fallbacks: Optional[List[Dict[str, str]]] = None


class RoutingTableEntry(BaseModel):
    primary: Dict[str, str]
    fallbacks: List[Dict[str, str]]
    overridden: bool
    note: str


class UsageStatsResponse(BaseModel):
    per_agent: Dict[str, Any]
    total_cost_usd: float
    total_calls: int
    total_tokens: int


class AvailableProvidersResponse(BaseModel):
    providers: Dict[str, List[str]]