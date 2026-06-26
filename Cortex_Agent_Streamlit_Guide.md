# Connecting Streamlit in Snowflake to Cortex Agents — Complete Guide

## Overview

This document covers two customer questions:

1. **How to connect a Streamlit app to Snowflake Cortex Agents** — enabling sophisticated multi-step reasoning, structured data queries (via Cortex Analyst), and unstructured retrieval (via Cortex Search) from within a Streamlit UI.

2. **How to install Python packages (scipy, scikit-learn, etc.) on the container runtime** — since the legacy `environment.yml` approach only works on warehouse runtimes.

---

## Part 1: Connecting Streamlit to Cortex Agents

### Critical Requirement: Container Runtime

> **Cortex Agents APIs are NOT supported from within a Streamlit in Snowflake (SiS) application using a warehouse runtime.**

Your Streamlit app **must** run on a **container runtime** (compute pool). This is documented at:
https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents

### Architecture

```
┌──────────────────────────────────┐
│  Streamlit App                   │
│  (Container Runtime / SPCS)      │
│                                  │
│  /snowflake/session/token        │
│  (SPCS OAuth token)             │
│         │                        │
│  + X-Snowflake-Authorization-    │
│    Token-Type: OAUTH             │
│         │                        │
└─────────┼────────────────────────┘
          │ HTTPS POST (streaming SSE)
          ▼
┌──────────────────────────────────┐
│  Cortex Agent REST API           │
│                                  │
│  Tools available:                │
│  • Cortex Analyst (text-to-SQL)  │
│  • Cortex Search (RAG)           │
│  • Code Execution (Python)       │
│  • Custom UDFs/Stored Procs      │
│  • MCP Connectors (Jira, etc.)   │
│  • Web Search                    │
│  • Data to Chart                 │
└──────────────────────────────────┘
```

### Two Connection Patterns

#### Pattern A: Named Agent Object (Recommended for Production)

First, create an Agent object in Snowsight or via SQL. Then call it from Streamlit:

```python
import requests
import os

# In container runtime (SPCS), auth token is at /snowflake/session/token
# and the host is in the SNOWFLAKE_HOST env var
def get_token():
    with open("/snowflake/session/token", "r") as f:
        return f.read()

host = os.getenv("SNOWFLAKE_HOST")
token = get_token()

url = f"https://{host}/api/v2/databases/MY_DB/schemas/MY_SCHEMA/agents/MY_AGENT:run"

headers = {
    "Authorization": f"Bearer {token}",
    "X-Snowflake-Authorization-Token-Type": "OAUTH",
    "Content-Type": "application/json",
    "Accept": "text/event-stream",
}

body = {
    "messages": [{"role": "user", "content": [{"type": "text", "text": user_question}]}],
    "stream": True,
}

response = requests.post(url, headers=headers, json=body, stream=True)
```

**Advantages:** Agent config (model, tools, instructions) is managed centrally. Updates don't require app redeployment.

**Key Auth Details:**
- The token is read from `/snowflake/session/token` — this is the SPCS OAuth token automatically provisioned inside the container
- You **must** include `X-Snowflake-Authorization-Token-Type: OAUTH` header
- The host comes from the `SNOWFLAKE_HOST` environment variable (auto-set in SPCS containers)
- Do NOT use `session.connection.rest.token` — that produces an invalid/internal token that the Cortex REST API rejects with error 390303

#### Pattern B: Inline / Objectless (Good for Experimentation)

Pass the full agent configuration in every request:

```python
url = f"https://{host}/api/v2/cortex/agent:run"

body = {
    "messages": [{"role": "user", "content": [{"type": "text", "text": user_question}]}],
    "stream": True,
    "models": {"orchestration": "claude-4-sonnet"},
    "instructions": {
        "response": "Respond in a friendly but concise manner",
        "orchestration": "Use Analyst for revenue questions; use Search for policy questions"
    },
    "tools": [
        {"tool_spec": {"type": "cortex_analyst_text_to_sql", "name": "analyst_tool"}},
        {"tool_spec": {"type": "cortex_search", "name": "search_tool"}},
    ],
    "tool_resources": {
        "analyst_tool": {
            "semantic_view": "DB.SCHEMA.MY_SEMANTIC_VIEW",
            "execution_environment": {"type": "warehouse", "warehouse": "MY_WH"}
        },
        "search_tool": {
            "search_service": "DB.SCHEMA.MY_SEARCH_SERVICE"
        }
    }
}

response = requests.post(url, headers=headers, json=body, stream=True)
```

### Handling Streaming Responses (SSE)

The agent:run API streams Server-Sent Events. Key events:

| Event | Purpose |
|-------|---------|
| `response.text.delta` | Text token (for typewriter effect) |
| `response.text` | Completed text block |
| `response.tool_use` | Agent is calling a tool |
| `response.tool_result` | Tool finished, includes results |
| `response.table` | SQL result table |
| `response.chart` | Vega-Lite chart spec |
| `response.status` | Status updates (planning, executing, etc.) |
| `response` | Final aggregated response (last event) |
| `metadata` | Thread/message IDs for multi-turn |
| `error` | Fatal error |

```python
import json

for line in response.iter_lines(decode_unicode=True):
    if line.startswith("event:"):
        event_type = line[len("event:"):].strip()
    elif line.startswith("data:"):
        data = json.loads(line[len("data:"):].strip())
        if event_type == "response.text.delta":
            # Append data["text"] to your display
            pass
```

### Multi-Turn Conversations with Threads

Use `thread_id` and `parent_message_id` to maintain conversation state server-side:

```python
# First message
body = {
    "messages": [{"role": "user", "content": [{"type": "text", "text": "..."}]}],
    "stream": True,
}

# After receiving the `response` event, extract:
# thread_id = metadata["thread_id"]
# parent_message_id = metadata["assistant_message_id"]

# Follow-up message
body = {
    "thread_id": thread_id,
    "parent_message_id": parent_message_id,
    "messages": [{"role": "user", "content": [{"type": "text", "text": "follow-up question"}]}],
    "stream": True,
}
```

### Privileges Required

| Requirement | Details |
|------------|---------|
| Database role | User's default role must have `SNOWFLAKE.CORTEX_USER` or `SNOWFLAKE.CORTEX_AGENT_USER` |
| Agent object | `USAGE` on the agent (if using named agent pattern) |
| Semantic views | `SELECT` and relevant privileges on underlying tables |
| Search services | `USAGE` on the Cortex Search service |
| Custom tools | `USAGE` on the warehouse, `EXECUTE` on UDF/procedure |

### Non-Streaming Alternative

Set `"stream": false` and `Accept: application/json` to get a single JSON response:

```python
headers["Accept"] = "application/json"
body["stream"] = False

response = requests.post(url, headers=headers, json=body)
result = response.json()

# Extract text from content array
for item in result["content"]:
    if item["type"] == "text":
        print(item["text"])
```

---

## Part 2: Installing Python Packages on Container Runtime

### Why environment.yml No Longer Works

| Runtime | Package Manager | Config File | Package Source |
|---------|----------------|-------------|----------------|
| **Warehouse** (legacy) | conda | `environment.yml` | Snowflake Anaconda Channel |
| **Container** (current) | uv (pip-like) | `pyproject.toml` or `requirements.txt` | PyPI (requires EAI) or bundled wheels |

When you switch to a container runtime (compute pool), the `environment.yml` is **ignored entirely**. The container uses `uv` and looks for `pyproject.toml` or `requirements.txt`.

### Option 1: PyPI via External Access Integration (Recommended)

This is the **most reliable** path, especially for packages with compiled C extensions like scipy and scikit-learn.

#### Admin Setup (One-Time)

```sql
-- Snowflake provides a managed network rule for PyPI
-- Your admin creates the EAI:
CREATE OR REPLACE EXTERNAL ACCESS INTEGRATION PYPI_ACCESS_INTEGRATION
  ALLOWED_NETWORK_RULES = (SNOWFLAKE.EXTERNAL_ACCESS.PYPI_RULE)
  ENABLED = TRUE;

-- Grant to app developer roles
GRANT USAGE ON INTEGRATION PYPI_ACCESS_INTEGRATION TO ROLE my_developer_role;
```

#### Developer Setup

1. Create `pyproject.toml` in your app directory:

```toml
[project]
name = "my-streamlit-app"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "streamlit[snowflake]==1.52.2",
    "scipy>=1.11.0",
    "scikit-learn>=1.3.0",
    "requests>=2.31.0",
]
```

2. Attach the EAI to your Streamlit app:

```sql
ALTER STREAMLIT my_app SET
  EXTERNAL_ACCESS_INTEGRATIONS = (PYPI_ACCESS_INTEGRATION);
```

3. Remove your old `environment.yml` — it's ignored by the container runtime.

### Option 2: Bundle Wheel Files (No EAI Required)

You can include `.whl` files in your project directory:

```
my_app/
├── requirements.txt
├── wheels/
│   ├── scipy-1.11.4-cp311-cp311-manylinux_2_17_x86_64.whl
│   └── scikit_learn-1.3.2-cp311-cp311-manylinux_2_17_x86_64.whl
└── streamlit_app.py
```

In `requirements.txt`:
```
./wheels/scipy-1.11.4-cp311-cp311-manylinux_2_17_x86_64.whl
./wheels/scikit_learn-1.3.2-cp311-cp311-manylinux_2_17_x86_64.whl
```

**Caveats for scipy/scikit-learn:**
- The wheels must be `manylinux_2_17_x86_64` compatible with `cp311`
- They require system libraries (BLAS, LAPACK, libgfortran) that may or may not be pre-installed in the container
- "For non-Python dependencies in container runtimes, you can only use the pre-installed system libraries. Installing additional non-Python dependencies isn't supported yet."
- **If the container lacks the required system libs, the wheel install will fail silently or at import time**

### Option 3: Use Only Pre-Installed Packages (No EAI, No Wheels)

The container runtime ships with: `streamlit`, `snowflake-snowpark-python`, `pandas`, and standard Python 3.11 stdlib. If your needs are limited to those, you need no EAI and no dependency file.

### Recommendation

For scipy and scikit-learn specifically, **use the EAI approach** (Option 1). The wheel-bundling approach is unreliable for packages with native C/Fortran extensions because of system library dependencies you cannot control.

The PyPI EAI admin setup is a one-time operation and enables all future container-runtime apps to install any pure-Python or pre-compiled package from PyPI.

### Why the `.toml` File Alone Didn't Work

If the customer added packages to `pyproject.toml` or `requirements.txt` but packages failed to install, the most likely cause is:

1. **No EAI attached** — Without an EAI, the container cannot reach PyPI. Packages in the dependency file are simply ignored (or error out silently).
2. **Using `environment.yml` instead** — This file is for warehouse runtimes only. Container runtimes ignore it.
3. **Wrong package names** — Some packages have different names between conda and pip (e.g., `opencv` → `opencv-python`).

---

## Deployment

### Quick Start SQL

```sql
-- Create stage
CREATE STAGE IF NOT EXISTS MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO_STAGE
  DIRECTORY = (ENABLE = TRUE);

-- Upload files
PUT file://streamlit_app.py @MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO_STAGE/ AUTO_COMPRESS=FALSE OVERWRITE=TRUE;
PUT file://pyproject.toml @MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO_STAGE/ AUTO_COMPRESS=FALSE OVERWRITE=TRUE;

-- Create Streamlit on container runtime
CREATE OR REPLACE STREAMLIT MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO
  FROM '@MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO_STAGE'
  MAIN_FILE = 'streamlit_app.py'
  RUNTIME_NAME = 'SYSTEM$ST_CONTAINER_RUNTIME_PY3_11'
  COMPUTE_POOL = MY_COMPUTE_POOL
  QUERY_WAREHOUSE = MY_WAREHOUSE;

-- Attach PyPI EAI (required for `requests` package)
ALTER STREAMLIT MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO
  SET EXTERNAL_ACCESS_INTEGRATIONS = (MY_PYPI_EAI);
```

To view it in Snowsight: **Projects → Streamlit → CORTEX_AGENT_DEMO**

The demo supports:
- Calling a named Cortex Agent object
- Calling the objectless agent:run endpoint with inline tool configuration
- Streaming SSE responses with typewriter effect
- Multi-turn conversations via threads
- Configurable tools (Analyst + Search)

---

## Troubleshooting

### Error 390303: "Invalid OAuth access token"

**Symptom:** `HTTP Error: 401 - { "code" : "390303", "message" : "Invalid OAuth access token." }`

**Cause:** Using `session.connection.rest.token` (the internal Snowpark connector token) instead of the SPCS container OAuth token.

**Fix:** Read the token from `/snowflake/session/token` and include `X-Snowflake-Authorization-Token-Type: OAUTH`:

```python
import os

def get_token():
    with open("/snowflake/session/token", "r") as f:
        return f.read()

headers = {
    "Authorization": f"Bearer {get_token()}",
    "X-Snowflake-Authorization-Token-Type": "OAUTH",  # REQUIRED
    "Content-Type": "application/json",
}
```

**Why:** In SPCS containers (which is what container-runtime Streamlit apps run on), the OAuth token is provisioned at `/snowflake/session/token`. The Cortex REST API expects this token with the explicit `OAUTH` token-type header. The `session.connection.rest.token` is an internal session token for the Snowpark connector, not a valid OAuth token for REST API calls.

### Error: "Cortex Agents APIs are not supported"

**Cause:** Trying to call the agent:run API from a warehouse-runtime SiS app.

**Fix:** Migrate your app to a container runtime:
```sql
ALTER STREAMLIT my_app
  COMPUTE_POOL = my_compute_pool
  QUERY_WAREHOUSE = my_warehouse
  RUNTIME_NAME = SYSTEM$ST_CONTAINER_RUNTIME_PY3_11;
```

### Packages fail to install (scipy, scikit-learn)

**Cause:** No External Access Integration (EAI) attached, so the container can't reach PyPI.

**Fix:**
```sql
ALTER STREAMLIT my_app SET EXTERNAL_ACCESS_INTEGRATIONS = (my_pypi_eai);
```

---

## References

- [Cortex Agents Overview](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents)
- [Cortex Agents Run API](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-run)
- [Create and Manage Agents](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-manage)
- [Runtime Environments for Streamlit Apps](https://docs.snowflake.com/en/developer-guide/streamlit/app-development/runtime-environments)
- [Manage Dependencies (Container Runtime)](https://docs.snowflake.com/en/developer-guide/streamlit/app-development/dependency-management)
- [Migrating Between Runtime Environments](https://docs.snowflake.com/en/developer-guide/streamlit/migrations-and-upgrades/runtime-migration)
