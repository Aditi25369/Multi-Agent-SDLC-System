# 🤖 SDLC Multi-Agent System

> A fully automated Software Development Life Cycle platform powered by **9 specialised AI agents**, real-time WebSocket streaming, vector memory, live code execution, multi-LLM routing, and a beautiful animated dashboard.

---

## 🎬 What It Does

Feed it a plain-English project brief. Get back:

- ✅ Structured requirements document
- ✅ Full system architecture with API contracts
- ✅ Sprint-ready task backlog
- ✅ Production-quality source code
- ✅ Automated code review with security checklist
- ✅ OWASP security & compliance audit
- ✅ Runnable pytest test suite (executed in sandbox)
- ✅ Dockerfile + GitHub Actions CI/CD
- ✅ SLOs, alerting rules, monitoring strategy

---

## 🏗️ Architecture

```
User Brief
    │
    ▼
┌──────────────────────────────────────────────────────────────┐
│                        ORCHESTRATOR                          │
│   Sequencing · HITL checkpoints · Self-correction loops      │
└───────────────────────┬──────────────────────────────────────┘
                        │ pub/sub via
                        ▼
┌──────────────────────────────────────────────────────────────┐
│                      MESSAGE BUS                             │
│        Async pub/sub · asyncio.Queue · wildcard topics       │
└──────────────────────────────────────────────────────────────┘
         │         │         │         │         │
         ▼         ▼         ▼         ▼         ▼
   [Agent 1]  [Agent 2]  [Agent 3]  [Agent 4]  [Agent 5]
   [Agent 6]  [Agent 7]  [Agent 8]  [Agent 9]
```

### Message Flow

```
sdlc.brief
  └─► RequirementsAgent   ──► sdlc.requirements
        └─► SystemDesignAgent  ──► sdlc.design
              └─► TaskPlanningAgent   ──► sdlc.tasks
                    └─► CodeGenerationAgent ──► sdlc.code
                          └─► CodeReviewAgent   ──► sdlc.review
                                └─► SecurityAgent    ──► sdlc.security
                                      └─► TestingAgent    ──► sdlc.tests
                                            └─► DeploymentAgent ──► sdlc.deployment
                                                  └─► MonitoringAgent ──► sdlc.monitoring
```

---

## 🤖 9 Specialised Agents

| # | Agent | Role | Input → Output |
|---|-------|------|----------------|
| 1 | **RequirementsAgent** | Senior Business Analyst | Brief → FRs, NFRs, User Stories |
| 2 | **SystemDesignAgent** | Principal Architect | Requirements → Architecture, API contracts |
| 3 | **TaskPlanningAgent** | Engineering Manager | Design → Epics, Stories, Sprint plan |
| 4 | **CodeGenerationAgent** | Senior Full-Stack Engineer | Tasks → Runnable source code |
| 5 | **CodeReviewAgent** | Staff Engineer | Code → Review issues, score |
| 6 | **SecurityAgent** | AppSec Engineer | Code → OWASP audit, secrets scan |
| 7 | **TestingAgent** | QA Architect | Code → pytest suite (executed in sandbox) |
| 8 | **DeploymentAgent** | DevOps Engineer | Tests → Dockerfile, CI/CD pipeline |
| 9 | **MonitoringAgent** | SRE Specialist | Deployment → SLOs, alerts, dashboards |

---

## ✨ Key Features

### 🔄 Self-Correction Loops
If Code Review score < 6 or Security finds Critical issues → automatically retries Code Generation with specific feedback. Up to 3 retry attempts. UI shows `🔄 retry #N` badge.

### ✋ Human-in-the-Loop (HITL)
Pipeline pauses at **Requirements**, **System Design**, and **Code Review** for human approval. User can edit feedback before proceeding or reject to stop.

### 🧠 Project Memory (pgvector)
Every pipeline run stores knowledge as vector embeddings. Future runs on similar projects recall:
- Past architectural decisions
- Known bugs and fixes
- Code patterns and conventions

### 🧪 Live Code Execution Sandbox
Generated code is actually **executed** in an isolated Docker container:
- Syntax check → Import check → pytest run
- Real pass/fail results streamed to UI
- Failures trigger self-correction automatically

### 🤖 Multi-LLM Routing
Route different agents to different models:
- Planning agents → `claude-haiku` (fast + cheap)
- Code generation → `claude-sonnet` (best quality)
- Supports: Anthropic, OpenAI, Google Gemini, Ollama (local)
- Automatic fallback chain if primary model fails

### 💰 Cost & Token Tracking
Per-agent, per-run cost tracking with session totals visible in the UI dashboard.

### 📐 Architecture Diagrams
Auto-rendered Mermaid.js diagrams:
- Pipeline flow
- Agent communication graph
- System architecture (generated dynamically from design phase)

### 🔐 Security Governance
Dedicated SecurityAgent runs OWASP Top 10 audit, secrets detection, dependency CVE scan, and compliance checks before any code reaches deployment.

---

## 🚀 Quick Start

### Prerequisites
- Python 3.11+
- Docker + Docker Compose
- Anthropic API key (required)
- OpenAI / Gemini API keys (optional, for multi-LLM)

### Setup

```bash
# 1. Clone the project
cd sdlc_agents

# 2. Configure environment
cp .env.example .env
# Edit .env — set your ANTHROPIC_API_KEY

# 3. Run with Docker (recommended)
docker compose up --build

# 4. Open the dashboard
open http://localhost:8000
```

### Run without Docker

```bash
# Install dependencies
pip install -r requirements.txt

# Start PostgreSQL and Redis locally, then:
python -m uvicorn api.server:app --reload --port 8000

# Or use the CLI directly:
python main.py                                      # built-in example
python main.py --brief "Build a URL shortener"     # custom brief
python main.py --interactive                        # type brief in terminal
```

---

## 📁 Project Structure

```
sdlc_agents/
├── main.py                          ← CLI entry point
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
├── README.md
│
├── core/                            ← Infrastructure
│   ├── message_bus.py               ← Async pub/sub backbone
│   ├── base_agent.py                ← Abstract agent base class
│   ├── orchestrator.py              ← Pipeline controller
│   ├── config.py                    ← Settings (reads .env)
│   ├── llm_router.py                ← Multi-LLM routing
│   ├── llm_providers.py             ← Provider implementations
│   ├── memory_manager.py            ← Agent memory interface
│   ├── sandbox_manager.py           ← Code execution sandbox
│   ├── cost_tracker.py              ← Token + cost tracking
│   ├── task_queue.py                ← Celery / asyncio queue
│   └── export_manager.py            ← ZIP export
│
├── agents/                          ← 9 specialised agents
│   ├── requirements_agent.py        ← Phase 1
│   ├── system_design_agent.py       ← Phase 2
│   ├── task_planning_agent.py       ← Phase 3
│   ├── code_generation_agent.py     ← Phase 4
│   ├── code_review_agent.py         ← Phase 5
│   ├── security_agent.py            ← Phase 6 (OWASP audit)
│   ├── testing_agent.py             ← Phase 7
│   ├── deployment_agent.py          ← Phase 8
│   └── monitoring_agent.py          ← Phase 9
│
├── api/                             ← FastAPI backend
│   ├── server.py                    ← App factory + lifespan
│   ├── routes.py                    ← REST + WebSocket endpoints
│   └── schemas.py                   ← Pydantic models
│
├── db/                              ← Database layer
│   ├── models.py                    ← SQLAlchemy models + pgvector
│   ├── repository.py                ← CRUD operations
│   └── vector_store.py              ← Semantic search
│
├── sandbox/                         ← Code execution sandbox
│   ├── Dockerfile.sandbox
│   └── runner.py
│
├── frontend/
│   └── index.html                   ← Animated dashboard UI
│
├── output/                          ← Generated artefacts
└── logs/                            ← Run logs
```

---

## 🌐 API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/runs` | Start a new pipeline run |
| `GET`  | `/api/runs` | List all runs |
| `GET`  | `/api/runs/{id}` | Get run detail |
| `DELETE` | `/api/runs/{id}` | Delete a run |
| `GET`  | `/api/runs/{id}/logs` | Agent event logs |
| `GET`  | `/api/runs/{id}/checkpoint` | Get pending HITL checkpoint |
| `POST` | `/api/runs/{id}/approve/{phase}` | Approve a checkpoint |
| `POST` | `/api/runs/{id}/reject/{phase}` | Reject a checkpoint |
| `POST` | `/api/runs/{id}/execute` | Run code in sandbox |
| `WS`   | `/api/ws/{run_id}` | Real-time WebSocket stream |
| `GET`  | `/api/stats` | Aggregate pipeline stats |
| `GET`  | `/api/memories` | List project memories |
| `POST` | `/api/memories/search` | Semantic memory search |
| `GET`  | `/api/llm/routing` | Current model routing table |
| `POST` | `/api/llm/override` | Override agent model |
| `GET`  | `/api/llm/usage` | Token usage + cost stats |
| `GET`  | `/api/sandbox/status` | Sandbox availability |
| `GET`  | `/health` | Health check |
| `GET`  | `/docs` | Auto Swagger UI |

---

## 🔧 Configuration (`.env`)

| Variable | Required | Description |
|----------|----------|-------------|
| `ANTHROPIC_API_KEY` | ✅ Yes | Your Anthropic API key |
| `OPENAI_API_KEY` | Optional | Enables GPT-4o fallback |
| `GEMINI_API_KEY` | Optional | Enables Gemini fallback |
| `OLLAMA_BASE_URL` | Optional | Local Ollama endpoint |
| `DATABASE_URL` | ✅ Yes | PostgreSQL connection string |
| `REDIS_URL` | ✅ Yes | Redis connection string |
| `ANTHROPIC_MODEL` | Optional | Default model (claude-sonnet-4-20250514) |

---

## 💰 Cost Estimate

Each pipeline run makes ~9 API calls. With optimised routing:

| Config | Cost/Run |
|--------|----------|
| All claude-sonnet | ~$0.45 |
| Mixed haiku + sonnet (default) | ~$0.18 |
| With OpenAI fallback | ~$0.20 |
| Ollama local models | $0.00 |

---

## 🔌 WebSocket Events

```javascript
// Events streamed to connected clients:
{ type: "agent_message",    data: { topic, sender, message_id } }
{ type: "awaiting_approval",data: { phase_name, raw_output } }
{ type: "approved",         data: { phase_name } }
{ type: "rejected",         data: { phase_name, feedback } }
{ type: "self_correction",  data: { retry_phase, attempt, max, reason } }
{ type: "sandbox_result",   data: { overall_status, passed, failed, ... } }
{ type: "done",             data: { elapsed_secs } }
{ type: "error",            data: { error } }
```

---

## 🧩 Extending the System

### Add a new agent

```python
# 1. Create agents/my_agent.py
class MyAgent(BaseAgent):
    @property
    def name(self): return "MyAgent"
    @property
    def subscribed_topics(self): return ["sdlc.monitoring"]
    @property
    def output_topic(self): return "sdlc.my_output"
    @property
    def system_prompt(self): return "You are..."
    def build_prompt(self, message): return f"Do this: {message.payload}"

# 2. Add Phase to SDLC_PIPELINE in orchestrator.py
Phase(name="My Phase", trigger_topic="sdlc.monitoring", result_topic="sdlc.my_output")

# 3. Register in main.py and agents/__init__.py
```

### Switch models at runtime

```bash
curl -X POST http://localhost:8000/api/llm/override \
  -H "Content-Type: application/json" \
  -d '{"agent_name": "CodeGenerationAgent", "provider": "openai", "model": "gpt-4o"}'
```

---

## 🧱 Improvements Implemented

| # | Feature | Description |
|---|---------|-------------|
| ✅ 1 | HITL Checkpoints | Human approval gates at Requirements, Design, Code Review |
| ✅ 2 | Self-Correction Loops | Auto-retry Code Gen when Review/Tests fail |
| ✅ 3 | Project Memory | pgvector semantic search across past runs |
| ✅ 4 | Live Sandbox | Real pytest execution in isolated Docker container |
| ✅ 5 | Multi-LLM Routing | Anthropic + OpenAI + Gemini + Ollama with fallbacks |
| ✅ 6 | Cost Tracking | Per-agent token + USD cost tracking with Redis persistence |
| ✅ 7 | Background Queue | Celery + asyncio fallback for pipeline execution |
| ✅ 8 | ZIP Export | Download complete generated project as archive |
| ✅ 9 | Architecture Diagrams | Mermaid.js pipeline/agent/system diagrams |
| ✅ 10 | Security Agent | OWASP Top 10, secrets scan, compliance audit |

---

## 🐳 Docker Services

| Service | Image | Port | Purpose |
|---------|-------|------|---------|
| `sdlc_app` | Custom (Python 3.11) | 8000 | FastAPI application |
| `sdlc_postgres` | pgvector/pgvector:pg16 | 5433 | Database + vector store |
| `sdlc_redis` | redis:7-alpine | 6379 | Cache + job queue |

## 📄 License

MIT — build whatever you want with this.

---

Built with ❤️ using Python, FastAPI, SQLAlchemy, pgvector, and Claude.