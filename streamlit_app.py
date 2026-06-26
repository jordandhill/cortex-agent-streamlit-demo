"""
Demo: Connecting a Streamlit App (Container Runtime) to Snowflake Cortex Agents

This app demonstrates how to call the Cortex Agents REST API from a Streamlit
app running on a container runtime (compute pool). It supports:
  - Calling a named Cortex Agent object via /api/v2/databases/{db}/schemas/{schema}/agents/{name}:run
  - Calling the objectless agent:run endpoint with inline tool config
  - Streaming SSE responses with a typewriter effect
  - Thread-based multi-turn conversations

REQUIREMENTS:
  - Streamlit app must use a CONTAINER RUNTIME (compute pool), NOT a warehouse runtime.
  - The Cortex Agents API is NOT supported from warehouse-runtime SiS apps.
  - The calling user's default role must have SNOWFLAKE.CORTEX_USER or
    SNOWFLAKE.CORTEX_AGENT_USER database role.
  - An EAI for PyPI is needed to install the `requests` package (or bundle it as a wheel).

DEPLOYMENT:
  1. Upload this folder to a Snowflake stage
  2. CREATE STREAMLIT my_agent_demo
       FROM '@my_stage/cortex_agent_streamlit_demo'
       MAIN_FILE = 'streamlit_app.py'
       RUNTIME_NAME = 'SYSTEM$ST_CONTAINER_RUNTIME_PY3_11'
       COMPUTE_POOL = my_compute_pool
       QUERY_WAREHOUSE = my_warehouse;
  3. ALTER STREAMLIT my_agent_demo SET EXTERNAL_ACCESS_INTEGRATIONS = (pypi_eai);
"""

import json
import os
import streamlit as st
import requests


# --- Helper: get SPCS OAuth token and host ---
def get_token() -> str:
    """
    Read the OAuth token embedded into the SPCS container.
    This file is automatically provisioned by Snowpark Container Services
    and is the correct auth mechanism for container-runtime Streamlit apps.
    """
    with open("/snowflake/session/token", "r") as f:
        return f.read()


def get_account_url() -> str:
    """
    Get the Snowflake host URL from the SNOWFLAKE_HOST environment variable.
    This is automatically set in SPCS containers.
    """
    host = os.getenv("SNOWFLAKE_HOST")
    if host:
        return f"https://{host}"
    # Fallback: try to get from st.connection
    conn = st.connection("snowflake")
    session = conn.session()
    return f"https://{session.connection.host}"


# --- Core: Call a named Cortex Agent object ---
def call_agent_object(
    database: str,
    schema: str,
    agent_name: str,
    user_message: str,
    thread_id: int = None,
    parent_message_id: int = None,
    stream: bool = True,
):
    """
    Call a named Cortex Agent object.
    POST /api/v2/databases/{db}/schemas/{schema}/agents/{name}:run
    """
    token = get_token()
    account_url = get_account_url()

    url = f"{account_url}/api/v2/databases/{database}/schemas/{schema}/agents/{agent_name}:run"

    headers = {
        "Authorization": f"Bearer {token}",
        "X-Snowflake-Authorization-Token-Type": "OAUTH",
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
    }

    body = {
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": user_message}],
            }
        ],
        "stream": stream,
    }

    if thread_id is not None:
        body["thread_id"] = thread_id
        body["parent_message_id"] = parent_message_id or 0

    response = requests.post(url, headers=headers, json=body, stream=stream)
    response.raise_for_status()
    return response


# --- Core: Call the objectless agent:run endpoint ---
def call_agent_inline(
    user_message: str,
    tools: list = None,
    tool_resources: dict = None,
    model: str = None,
    instructions: dict = None,
    stream: bool = True,
):
    """
    Call the objectless Cortex Agent endpoint with inline config.
    POST /api/v2/cortex/agent:run
    """
    token = get_token()
    account_url = get_account_url()

    url = f"{account_url}/api/v2/cortex/agent:run"

    headers = {
        "Authorization": f"Bearer {token}",
        "X-Snowflake-Authorization-Token-Type": "OAUTH",
        "Content-Type": "application/json",
        "Accept": "text/event-stream" if stream else "application/json",
    }

    body = {
        "messages": [
            {
                "role": "user",
                "content": [{"type": "text", "text": user_message}],
            }
        ],
        "stream": stream,
    }

    if model:
        body["models"] = {"orchestration": model}
    if instructions:
        body["instructions"] = instructions
    if tools:
        body["tools"] = tools
    if tool_resources:
        body["tool_resources"] = tool_resources

    response = requests.post(url, headers=headers, json=body, stream=stream)
    response.raise_for_status()
    return response


# --- Helper: Parse SSE streaming response ---
def parse_sse_stream(response):
    """
    Generator that yields parsed SSE events from a streaming response.
    Each yielded item is (event_type, data_dict).
    """
    for line in response.iter_lines(decode_unicode=True):
        if not line:
            continue
        if line.startswith("event:"):
            current_event = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_str = line[len("data:"):].strip()
            try:
                data = json.loads(data_str)
                yield current_event, data
            except json.JSONDecodeError:
                continue


# --- Streamlit UI ---
def main():
    st.set_page_config(
        page_title="Cortex Agent Demo",
        page_icon="🤖",
        layout="wide",
    )

    st.title("Cortex Agent + Streamlit Demo")
    st.caption(
        "This app demonstrates calling Snowflake Cortex Agents from a "
        "Streamlit app running on a container runtime (compute pool)."
    )

    # --- Sidebar: Configuration ---
    with st.sidebar:
        st.header("Agent Configuration")

        mode = st.radio(
            "Connection Mode",
            ["Named Agent Object", "Inline (Objectless)"],
            help="Named Agent: references a pre-created agent object. "
            "Inline: passes tools/config in each request.",
        )

        if mode == "Named Agent Object":
            agent_db = st.text_input("Database", value="MY_DB")
            agent_schema = st.text_input("Schema", value="MY_SCHEMA")
            agent_name = st.text_input("Agent Name", value="MY_AGENT")
        else:
            st.subheader("Inline Tool Config")
            model_choice = st.selectbox(
                "Model",
                ["auto", "claude-4-sonnet", "llama3.1-70b", "claude-sonnet-4-5"],
                index=0,
            )

            # Example: configure a Cortex Analyst tool
            use_analyst = st.checkbox("Add Cortex Analyst Tool", value=False)
            semantic_view = ""
            analyst_warehouse = ""
            if use_analyst:
                semantic_view = st.text_input(
                    "Semantic View (fully qualified)",
                    value="DB.SCHEMA.MY_SEMANTIC_VIEW",
                )
                analyst_warehouse = st.text_input(
                    "Execution Warehouse", value="COMPUTE_WH"
                )

            # Example: configure a Cortex Search tool
            use_search = st.checkbox("Add Cortex Search Tool", value=False)
            search_service = ""
            if use_search:
                search_service = st.text_input(
                    "Search Service (fully qualified)",
                    value="DB.SCHEMA.MY_SEARCH_SERVICE",
                )

        st.divider()
        stream_response = st.checkbox("Stream response (SSE)", value=True)

    # --- Chat Interface ---
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "thread_id" not in st.session_state:
        st.session_state.thread_id = None
    if "parent_message_id" not in st.session_state:
        st.session_state.parent_message_id = None

    # Display chat history
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    # Chat input
    if prompt := st.chat_input("Ask the agent a question..."):
        # Display user message
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Call the agent
        with st.chat_message("assistant"):
            try:
                if mode == "Named Agent Object":
                    response = call_agent_object(
                        database=agent_db,
                        schema=agent_schema,
                        agent_name=agent_name,
                        user_message=prompt,
                        thread_id=st.session_state.thread_id,
                        parent_message_id=st.session_state.parent_message_id,
                        stream=stream_response,
                    )
                else:
                    # Build tools list for inline mode
                    tools = []
                    tool_resources = {}

                    if use_analyst and semantic_view:
                        tools.append(
                            {
                                "tool_spec": {
                                    "type": "cortex_analyst_text_to_sql",
                                    "name": "analyst_tool",
                                }
                            }
                        )
                        tool_resources["analyst_tool"] = {
                            "semantic_view": semantic_view,
                            "execution_environment": {
                                "type": "warehouse",
                                "warehouse": analyst_warehouse,
                            },
                        }

                    if use_search and search_service:
                        tools.append(
                            {
                                "tool_spec": {
                                    "type": "cortex_search",
                                    "name": "search_tool",
                                }
                            }
                        )
                        tool_resources["search_tool"] = {
                            "search_service": search_service,
                        }

                    response = call_agent_inline(
                        user_message=prompt,
                        tools=tools if tools else None,
                        tool_resources=tool_resources if tool_resources else None,
                        model=model_choice if model_choice != "auto" else None,
                        stream=stream_response,
                    )

                # Process response
                if stream_response:
                    # Stream with typewriter effect
                    response_text = ""
                    placeholder = st.empty()

                    for event_type, data in parse_sse_stream(response):
                        if event_type == "response.text.delta":
                            delta_text = data.get("text", "")
                            response_text += delta_text
                            placeholder.markdown(response_text + "▌")

                        elif event_type == "response.text":
                            # Final aggregated text for this content block
                            pass

                        elif event_type == "response.status":
                            # Optional: show status in a subtle way
                            pass

                        elif event_type == "metadata":
                            # Capture thread/message IDs for multi-turn
                            meta = data.get("metadata", data)
                            if "message_id" in meta:
                                st.session_state.parent_message_id = meta[
                                    "message_id"
                                ]

                        elif event_type == "response":
                            # Final aggregated response event
                            meta = data.get("metadata", {})
                            if "thread_id" in meta:
                                st.session_state.thread_id = meta["thread_id"]
                            if "assistant_message_id" in meta:
                                st.session_state.parent_message_id = meta[
                                    "assistant_message_id"
                                ]

                        elif event_type == "error":
                            st.error(
                                f"Agent error ({data.get('code')}): "
                                f"{data.get('message')}"
                            )

                    # Remove cursor
                    if response_text:
                        placeholder.markdown(response_text)

                else:
                    # Non-streaming: parse JSON response
                    result = response.json()
                    response_text = ""

                    for content_item in result.get("content", []):
                        if content_item.get("type") == "text":
                            response_text += content_item.get("text", "")

                    st.markdown(response_text or "_No text response from agent._")

                    # Capture thread info
                    meta = result.get("metadata", {})
                    if "thread_id" in meta:
                        st.session_state.thread_id = meta["thread_id"]
                    if "assistant_message_id" in meta:
                        st.session_state.parent_message_id = meta[
                            "assistant_message_id"
                        ]

                # Save assistant response
                if response_text:
                    st.session_state.messages.append(
                        {"role": "assistant", "content": response_text}
                    )

            except requests.exceptions.HTTPError as e:
                st.error(f"HTTP Error: {e.response.status_code} - {e.response.text}")
            except Exception as e:
                st.error(f"Error calling agent: {str(e)}")

    # --- Footer: Reset conversation ---
    if st.sidebar.button("Clear Conversation"):
        st.session_state.messages = []
        st.session_state.thread_id = None
        st.session_state.parent_message_id = None
        st.rerun()


if __name__ == "__main__":
    main()
