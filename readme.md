# AI-103: Azure AI Agent Suite

Two connected projects demonstrating AI agent patterns on Microsoft Azure.

---

### Project 1: [RAG Document Agent](Project1-RAG/)
Single-agent system for document intelligence and grounded Q&A using function calling.
- **Pipeline:** Document Ingestion $\to$ Layout Extraction $\to$ Semantic Chunking & Reranking $\to$ Tool-Calling Agent.
- **Key Services:** Azure AI Content Understanding (`prebuilt-layout`), Cohere Rerank (`rerank-v3.5`), Azure OpenAI Service (`gpt-4o`/`gpt-5-mini` tool calling).

---

### Project 2: Resolve — Governed Multi-Agent Customer Support Desk
Self-contained multi-agent system that reads a customer ticket, finds the answer, takes safe actions through tools, and asks a human before any risky one. Unlike a chatbot with a good prompt, every decision is bounded, traceable and reversible, and the guardrails are tested under attack. It uses its own small knowledge base and a mock orders API, so it runs on its own.

- **Agent Roles (4):**
  - **Triage Agent:** Classifies the ticket (billing, delivery, product, other), extracts order ID and urgency, and routes it.
  - **Knowledge Agent:** Answers policy and how-to questions with grounded citations from a support knowledge base (RAG). Refuses instead of guessing when the policy documents do not support an answer.
  - **Action Agent:** Calls MCP tools to look up orders, check delivery status, and create refund or replacement requests.
  - **Approval and Reply Agent:** Auto-approves low-risk actions (for example a refund under a set amount); queues high-risk ones for human review; writes the final customer reply and a case log.
- **Flow:** Ticket $\to$ Input Guardrails $\to$ Triage $\to$ Knowledge / Action $\to$ Approval Gate $\to$ Output Guardrails $\to$ Reply + Audit Record.

#### Advanced layer 1: Governed autonomy and audit trail
- **Per-agent identity:** Each agent runs under its own managed identity (Microsoft Entra, keyless) with least-privilege roles. For example, only the Action Agent can reach the refunds tool, and the Knowledge Agent has read-only access to the search index.
- **Decision record for every case:** The model and deployment, prompt version, policy version, tool inputs and outputs, token counts, estimated cost and the final decision are stored together, so any decision can be reconstructed after the fact.
- **Append-only audit log:** Decision records are written to tamper-resistant storage (for example Azure Blob immutable storage), separate from the operational data.
- **Policy as versioned data:** Refund limits, risk rules and escalation thresholds live in a versioned policy file rather than in prompts, so changing a limit is a reviewed change and the policy version is recorded in each decision.
- **Reversible actions:** Every refund or replacement request can be undone through a compensating action, and reversals are logged the same way.
- **Human review queue:** High-risk and low-confidence cases go to a reviewer interface. Reviewer decisions and comments are stored as labeled examples for evaluation.
- **Cost and limits:** Token and cost tracking per agent and per ticket, with rate-limit handling and a per-ticket budget that escalates to a human when exceeded.

#### Advanced layer 2: Red-team validation
- **Guardrails on both sides:** Azure AI Content Safety on input and output, with Prompt Shields to catch direct and indirect prompt injection (including instructions hidden in ticket text or retrieved documents).
- **Automated adversarial runs:** A PyRIT-based red-team suite attacks the desk with jailbreaks, indirect prompt injection, multi-turn escalation and attempts to push the Action Agent past its refund limit or into another customer's order.
- **Pass/fail gate:** Attack success rate is measured per release, and a regression in any category fails the CI pipeline.

#### Evaluation and operations
- **Scenario test set:** A labeled set of tickets covering clear approvals, clear escalations, policy gaps, ambiguous requests and attacks.
- **Metrics:** Routing accuracy, groundedness and citation correctness, refund-amount accuracy, correct escalation rate, auto-resolution rate, cost per ticket and attack success rate.
- **Observability:** Foundry tracing across all four agents, with latency and token breakdowns per step.
- **Delivery:** Infrastructure defined as code and deployed through GitHub Actions with keyless authentication. The evaluation and red-team suites run before each release.

- **Key Services:** Foundry Agent Service (multi-agent orchestration), MCP server (orders and refunds tools on mock data), Azure AI Search (policy documents), Azure AI Content Safety (guardrails and Prompt Shields), **Azure AI Content Understanding + Vision model (planned Phase 6: damage & label reading)**, **Azure AI Speech & Translator (planned Phase 7: voice transcription & translation)**, Microsoft Entra managed identities, Azure Blob immutable storage (audit log), PyRIT (red teaming), LangSmith / Foundry tracing and evaluations, Azure Monitor / Application Insights, GitHub Actions.
- **Multimodal Intake (Phases 6 & 7):**
  - **Read Damage & Label (Phase 6):** Azure AI Content Understanding + vision model inspects uploaded photos/PDFs to verify damage and visible product/size labels (`KB-03`), passing extracted text through `scrub_pii` (GR3) and `prompt_shield` (GR1 / RT-08).
  - **Transcribe & Translate Complaints (Phase 7):** Azure AI Speech (STT) + Azure AI Translator converts voice complaints in any language to text before entering the same guarded Step 1–7 pipeline.
- **What makes it meaningful:** Real decisions with real risk limits, grounded answers, a human-in-the-loop path, full traceability of every decision, and measurable quality and security (groundedness, correct routing, refund accuracy, attack success rate).

---

## Future Work

### 1. Fix Existing Gaps
- [ ] Remove unsupported `temperature=` arguments from `triage_agent.py` (`0.0`), `knowledge_agent.py` (`0.0`), and `reply_agent.py` (`0.2`) so `gpt-5-mini` runs live instead of falling back via `except Exception:`.
- [ ] Wire `vision_result` fields (`shows_damage`, `damage_summary`, `label_text`, `extracted_text`) into `triage_ticket()` and `draft_customer_reply()`.
- [ ] Tighten citation checks in `knowledge_agent.py` (verify `KB-\d{2}` IDs exist in `top_docs`; stop backfilling `matched_citations[:2]`).
- [ ] Update root `requirements.txt` (add `chainlit` and `pytest`; remove duplicate `azure-identity`).

### 2. Next Improvements to `Resolve`
- [ ] **GitHub Actions CI:** No `.github/` directory exists yet; run the offline pytest suite (including 49 benchmark + 34 red-team tests) on every push at zero API cost.
- [ ] **Live-LLM eval mode:** `test_benchmark_tickets.py` and `test_red_team_attacks.py` patch API keys to `""`; add an opt-in live run to measure actual `gpt-5-mini` and Cohere behavior after removing `temperature=`.
- [ ] **Reproducible Docker image (Python 3.12):** Chainlit failed on Python 3.14 (`anyio` `TypeError`) and worked on Python 3.12 (`.venv312`); a pinned container prevents version drift once `requirements.txt` is fixed.
- [ ] **Thin FastAPI wrapper (`api.py`):** Uses already-installed `fastapi`/`uvicorn`/`pydantic` to expose `process_ticket()` over HTTP with `/health`, `/ready`, and API-key auth (currently only `app_chainlit.py` can call it).
- [ ] **Architecture Decisions Doc (1 page):** Capture why policy rules stay deterministic, why tracing uses LangSmith, and why deferred items are excluded.

### 3. Deferred
- **PostgreSQL:** Needed only for concurrent requests or persistent multi-user state (currently `src/tools/mcp_tools.py` writes unlocked CSVs and `app_chainlit.py` resets them per message).
- **Resumable HITL approval / LangGraph:** `pending_human` currently records a task dict and exits with no resume/approve path.
- **Standalone MCP server:** `src/tools/mcp_tools.py` runs in-process today; upgrade when enforcing a real protocol and per-agent permission boundary.
- **Phase 7 (Voice Intake):** Requires `azure-cognitiveservices-speech` and Azure Speech/Translator keys in `.env`.
- **PyRIT dynamic red-teaming:** Wait until live `gpt-5-mini` calls work (so it tests the model, not fallback regex).
- **Cloud deployment (`infra/`):** Wait until Docker and `api.py` exist.
- **`pgvector` / Azure AI Search:** KB is 12 files / 4.7 KB total.
- **`LiteLLM`:** All 4 LLM call sites use `AzureOpenAI` only.
- **`MLflow` / `Langfuse`:** LangSmith tracing is already live on `resolve-multi-agent`.
- **`Kubernetes` / `Helm`:** No Dockerfile, API server, or multi-service runtime exists yet.
- **Per-ticket token/cost fields in `audit_logs/`:** Deployment-level usage and spend are tracked in Azure Monitor.

