# Cortex Agent + Streamlit Demo (Container Runtime)

This demo shows how to connect a Streamlit app (running on a **container runtime / compute pool**)
to Snowflake Cortex Agents.

## Prerequisites

1. A compute pool for the Streamlit container runtime
2. A PyPI External Access Integration (EAI) — needed to install `requests`
3. The calling user's default role must have `SNOWFLAKE.CORTEX_USER` database role
4. (Optional) A pre-created Cortex Agent object, or semantic views/search services for inline mode

## Deployment

```sql
-- 1. Upload files to a stage
PUT file://cortex_agent_streamlit_demo/* @MY_DB.MY_SCHEMA.MY_STAGE/cortex_agent_demo/
  AUTO_COMPRESS = FALSE OVERWRITE = TRUE;

-- 2. Create the Streamlit app on a container runtime
CREATE OR REPLACE STREAMLIT MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO
  FROM '@MY_DB.MY_SCHEMA.MY_STAGE/cortex_agent_demo'
  MAIN_FILE = 'streamlit_app.py'
  RUNTIME_NAME = 'SYSTEM$ST_CONTAINER_RUNTIME_PY3_11'
  COMPUTE_POOL = MY_COMPUTE_POOL
  QUERY_WAREHOUSE = MY_WAREHOUSE;

-- 3. Attach the PyPI EAI so `requests` can be installed
ALTER STREAMLIT MY_DB.MY_SCHEMA.CORTEX_AGENT_DEMO
  SET EXTERNAL_ACCESS_INTEGRATIONS = (MY_PYPI_EAI);
```

## Package Installation Without EAI

If your admin cannot or will not create an EAI, there are two alternatives:

### Option A: Use only pre-installed packages
The container runtime ships with `streamlit`, `snowflake-snowpark-python`, `pandas`, and
other common packages. If the `requests` library is pre-installed (check your runtime),
you may not need an EAI at all. Remove the `pyproject.toml` to use only defaults.

### Option B: Bundle wheel files
Download `.whl` files locally and include them in your project:

```
cortex_agent_streamlit_demo/
├── pyproject.toml          (or requirements.txt)
├── wheels/
│   └── requests-2.31.0-py3-none-any.whl
│   └── urllib3-2.2.0-py3-none-any.whl
│   └── charset_normalizer-3.3.2-py3-none-any.whl
│   └── certifi-2024.2.2-py3-none-any.whl
│   └── idna-3.6-py3-none-any.whl
└── streamlit_app.py
```

In `requirements.txt`:
```
./wheels/requests-2.31.0-py3-none-any.whl
./wheels/urllib3-2.2.0-py3-none-any.whl
./wheels/charset_normalizer-3.3.2-py3-none-any.whl
./wheels/certifi-2024.2.2-py3-none-any.whl
./wheels/idna-3.6-py3-none-any.whl
```

**Note:** For packages with compiled C extensions (scipy, scikit-learn), the wheel must
match the container's platform (`manylinux_2_17_x86_64`, `cp311`). The container runtime
only has pre-installed system libraries, so if a wheel requires additional system libs
(like BLAS/LAPACK for scipy), it will fail. For those packages, the EAI route is
strongly recommended.

## Architecture

```
┌──────────────────────────────┐
│  Streamlit App               │
│  (Container Runtime /        │
│   Compute Pool)              │
│                              │
│  /snowflake/session/token    │
│  (SPCS OAuth token)         │
│         │                    │
│  + X-Snowflake-Authorization │
│    -Token-Type: OAUTH        │
│         │                    │
└─────────┼────────────────────┘
          │ HTTPS POST
          ▼
┌──────────────────────────────┐
│ Cortex Agent REST API        │
│                              │
│ Option A (named object):     │
│ /api/v2/databases/{db}/      │
│   schemas/{s}/agents/{n}:run │
│                              │
│ Option B (inline):           │
│ /api/v2/cortex/agent:run     │
│                              │
│ Tools:                       │
│  • Cortex Analyst (SQL)      │
│  • Cortex Search (RAG)       │
│  • Code Execution (Python)   │
│  • Custom UDFs/Procs         │
│  • MCP Connectors            │
│  • Web Search                │
└──────────────────────────────┘
```

## Key Points

- **Container runtime required**: Cortex Agents APIs are NOT supported from warehouse-runtime SiS apps.
- **Thread-safe sessions**: Use `st.connection("snowflake")` instead of `get_active_session()`.
- **Streaming**: The agent:run API streams SSE events by default for typewriter UX.
- **Threads**: Use `thread_id` + `parent_message_id` for multi-turn conversations.
