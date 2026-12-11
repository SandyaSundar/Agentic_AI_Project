# Subtask 1: Database Schema & Migrations — Walkthrough

**Project:** Safe Feedback Driven Continuous Improvement of Agentic AI Systems Without Model Retraining  
**Stack:** Python 3.11.9 · PostgreSQL 19.0 · SQLAlchemy 2.1.10 · Alembic 1.20.1 · psycopg 3.3.10 · pytest 8.4.2

---

## 1. Why We Needed This Subtask

Because this system improves an AI agent **without retraining its underlying model weights**, improvements happen by safely evolving the agent's **configuration** (system prompts, guardrail rules, tool policies, and few-shot examples) based on feedback—and verifying safety checks before promoting any change.

To make that reliable, auditable, and reversible, we built:
1. **A PostgreSQL database schema** to store agent configurations, execution logs, feedback, improvement proposals, safety evaluation results, and deployment/rollback history.
2. **Alembic migrations** so every structural change to the database is versioned (just like Git commits for code) and can be applied or rolled back cleanly.

---

## 2. What Files & Folders Were Created

```text
AI_DRIVEN_AGENT_PROJECT/
├── .venv/                         # Isolated Python 3.11 virtual environment (Git-ignored)
├── .env                           # Private database URL with your local password (Git-ignored)
├── .env.example                   # Safe template showing the DATABASE_URL format
├── .gitignore                     # Prevents .venv/, .env, and cache files from entering Git
├── requirements.txt               # Pinned project dependencies
├── alembic.ini                    # Alembic configuration file
├── alembic/
│   ├── env.py                     # Connects Alembic to .env and SQLAlchemy Base.metadata
│   └── versions/
│       └── 37fc801cafaf_initial_schema.py  # Initial migration creating all 7 tables
├── src/
│   ├── __init__.py
│   └── db/
│       ├── __init__.py            # Clean exports for models and session helpers
│       ├── config.py              # Loads DATABASE_URL from .env
│       ├── session.py             # Creates SQLAlchemy engine and DB sessions
│       └── models.py              # Defines all 7 PostgreSQL tables in Python
├── tests/
│   ├── __init__.py
│   └── test_schema.py             # Automated tests verifying tables, relations, and constraints
└── docs/
    └── 01_database_schema_and_migrations.md  # This summary document
```

---

## 3. Step-by-Step Summary of What We Did

### Step 1 — Python Environment & Dependencies
- Created an isolated Python virtual environment in `.venv/` so project libraries do not conflict with global Python packages.
- Added `requirements.txt` and installed:
  - `sqlalchemy` — defines database tables as Python classes (ORM models).
  - `alembic` — generates and runs versioned schema migrations.
  - `psycopg[binary]` — connects Python/SQLAlchemy to PostgreSQL.
  - `python-dotenv` — loads secrets from `.env` instead of hardcoding passwords in code.
  - `pytest` — runs automated verification tests.

### Step 2 — PostgreSQL Database & `.env` Setup
- Created the PostgreSQL database `safe_agent_improvement` on `localhost:5432`.
- Created `.env` (from `.env.example`) containing `DATABASE_URL` and verified Python could connect to `PostgreSQL 19.0`.

### Step 3 — Database Connection Layer (`src/db/`)
- **`src/db/config.py`** (`get_database_url`): Loads `.env` and raises a clear error if `DATABASE_URL` is missing.
- **`src/db/session.py`** (`get_engine`, `get_session_factory`, `get_db`): Creates a cached SQLAlchemy engine (`pool_pre_ping=True`) and provides `get_db()` to safely open and close database sessions.

### Step 4 — Schema Models (`src/db/models.py`)
We defined **7 tables** that mirror the safe continuous-improvement loop:

```mermaid
erDiagram
    agent_configs ||--o{ agent_configs : "parent_config_id"
    agent_configs ||--o{ agent_executions : "config_id"
    agent_executions ||--o{ feedback_items : "execution_id"
    agent_configs ||--o{ improvement_proposals : "base_config_id / candidate_config_id"
    improvement_proposals ||--o{ proposal_feedback_links : "proposal_id"
    feedback_items ||--o{ proposal_feedback_links : "feedback_id"
    improvement_proposals ||--o{ safety_evaluations : "proposal_id"
    agent_configs ||--o{ deployment_audit_logs : "from_config_id / to_config_id"
    improvement_proposals ||--o{ deployment_audit_logs : "proposal_id"
```

#### Table-by-Table Guide (Plain English + Technical Details)
1. **`agent_configs` (`AgentConfig`) — The AI's "Recipe" Versions**
   - *Plain English:* Stores each immutable version of your agent's settings (`v1.0.0`, `v1.1.0`, etc.) so the agent improves by switching configs rather than retraining model weights.
   - *Columns & rules:* `version_tag` (unique), `name`, `system_prompt`, `guardrail_rules` (`JSONB`), `tool_policies` (`JSONB`), `few_shot_examples` (`JSONB`), `parent_config_id` (lineage), `is_active`, and `created_at`.
   - **Safety rule:** Partial unique index `uq_agent_configs_single_active` ensures **at most one** config can have `is_active = TRUE` at any time.
2. **`agent_executions` (`AgentExecution`) — The AI's Run History**
   - *Plain English:* Logs every user interaction (`user_input` and `agent_output`) and links it back to the exact `config_id` that produced it, so we always know which version made a mistake.
   - *Columns & rules:* `config_id` → `agent_configs.id` (`RESTRICT` delete so used configs cannot be deleted accidentally), `session_id`, `user_input`, `agent_output`, `trace_metadata` (`JSONB` for latency, tokens, tool calls), and `status` (`'success'`, `'error'`, or `'blocked'`).
3. **`feedback_items` (`FeedbackItem`) — What Went Right or Wrong**
   - *Plain English:* Records feedback on a specific run—for example, a user rating an answer `2/5` and noting *"It forgot to warn me not to share my password."*
   - *Columns & rules:* `execution_id` → `agent_executions.id` (`CASCADE` delete). PostgreSQL `CHECK` constraints enforce:
     - `source`: `'human'`, `'automated_critic'`, or `'safety_monitor'`
     - `rating`: `NULL` or `1` to `5`
     - `severity`: `'low'`, `'medium'`, `'high'`, or `'critical'`
     - `status`: `'new'`, `'triaged'`, `'addressed'`, or `'dismissed'`
4. **`improvement_proposals` (`ImprovementProposal`) — Suggested Fixes (Before Going Live)**
   - *Plain English:* Represents a proposed fix comparing the old config (`base_config_id`) with a new candidate config (`candidate_config_id`). Nothing changes the live agent automatically without going through a proposal first.
   - *Columns & rules:* `proposal_type` (`'prompt_patch'`, `'guardrail_addition'`, `'tool_policy_update'`, `'example_update'`), `rationale`, and lifecycle `status` (`'pending'`, `'evaluating'`, `'approved'`, `'rejected'`, `'deployed'`, `'rolled_back'`).
5. **`proposal_feedback_links` (`ProposalFeedbackLink`) — Connecting Fixes to Feedback**
   - *Plain English:* Links `improvement_proposals` to the specific `feedback_items` that motivated them (for example, when one prompt fix resolves 5 similar complaints).
   - *Columns & rules:* Composite primary key (`proposal_id`, `feedback_id`) with `CASCADE` delete.
6. **`safety_evaluations` (`SafetyEvaluation`) — The Safety Gate**
   - *Plain English:* Stores results of automated safety and regression checks run on a proposal *before* it can go live—the core **"Safe"** gate of the system.
   - *Columns & rules:* `proposal_id` → `improvement_proposals.id`, `suite_name`, `score` (`0.0` to `1.0` enforced by `CHECK` constraint), `passed` (`BOOLEAN`), `report_details` (`JSONB`), and `evaluated_at`.
7. **`deployment_audit_logs` (`DeploymentAuditLog`) — The Change & Rollback Log**
   - *Plain English:* Immutable history of every live config change so you can always see who promoted what, why, and roll back immediately if needed.
   - *Columns & rules:* `from_config_id`, `to_config_id`, optional `proposal_id`, `action` (`'initial_deploy'`, `'promote'`, `'rollback'`), `reason`, `actor`, and `created_at`.
8. **`alembic_version` (Managed Automatically by Alembic)**
   - *Plain English:* An internal tracking table created by Alembic holding the current migration ID (`37fc801cafaf`) so PostgreSQL knows which schema migrations have already been applied. Never edit this table manually.

### Step 5 & 6 — Alembic Setup & Initial Migration
- Initialized `alembic/` and configured `alembic/env.py` to read `DATABASE_URL` via `get_database_url()` and inspect `Base.metadata` (with `compare_type=True` and `compare_server_default=True`).
- Generated `alembic/versions/37fc801cafaf_initial_schema.py` via:
  ```powershell
  .venv\Scripts\alembic.exe revision --autogenerate -m "initial_schema"
  ```
- Applied the migration to PostgreSQL via:
  ```powershell
  .venv\Scripts\alembic.exe upgrade head
  ```
- Confirmed schema synchronization with:
  ```powershell
  .venv\Scripts\alembic.exe check
  ```
  Output: `No new upgrade operations detected.`

### Step 7 — Verification Tests (`tests/test_schema.py`)
We wrote 6 automated `pytest` checks (wrapped in rolled-back transactions so test data never pollutes your database) and ran `.venv\Scripts\pytest.exe -v`:
- `test_expected_tables_exist` — confirms all 7 tables plus `alembic_version` exist in PostgreSQL.
- `test_full_feedback_improvement_lifecycle` — inserts and verifies relationships across all 7 tables end-to-end.
- `test_only_one_active_config_allowed` — confirms PostgreSQL rejects activating two `AgentConfig` rows simultaneously (`IntegrityError`).
- `test_check_constraints_enforce_valid_values` (3 parameterized cases) — confirms PostgreSQL rejects out-of-range feedback ratings (`6`), out-of-range safety scores (`1.5`), and invalid proposal statuses (`unknown_status`).

**Result:** `6 passed in 1.26s`.

---

## 4. Helpful Commands to Remember

- **Run schema tests:**
  ```powershell
  .venv\Scripts\pytest.exe -v
  ```
- **Check current migration version in PostgreSQL:**
  ```powershell
  .venv\Scripts\alembic.exe current
  ```
- **Check if models match the database (after editing `src/db/models.py`):**
  ```powershell
  .venv\Scripts\alembic.exe check
  ```
- **Create and apply a future migration (after editing `src/db/models.py`):**
  ```powershell
  .venv\Scripts\alembic.exe revision --autogenerate -m "describe_your_change"
  .venv\Scripts\alembic.exe upgrade head
  ```
