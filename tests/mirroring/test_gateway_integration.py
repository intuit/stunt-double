"""Exercise actual HTTP + SDK sessions without a gateway, IdP or backend process."""

import asyncio
import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from stuntdouble.mirroring.catalog import RegistryCatalogDiscoverer
from stuntdouble.mirroring.mcp_client import MCPClient, MCPServerConfig
from stuntdouble.mirroring.mirror import ToolMirror

pytest.importorskip("mcp")

SCHEMA = {
    "type": "object",
    "properties": {"customer": {"type": "object", "properties": {"id": {"type": "string", "minLength": 1}}}},
    "required": ["customer"],
    "additionalProperties": False,
}
INVOICE_SCHEMA = {
    "type": "object",
    "properties": {"customer_id": {"type": "string"}, "include_paid": {"type": "boolean", "default": False}},
    "required": ["customer_id"],
    "additionalProperties": False,
}


def entry(name="get_customer", path="/crm"):
    return {
        "tool_name": name,
        "server_path": path,
        "server_name": path.strip("/"),
        "description": "Look up a customer",
        "input_schema": copy.deepcopy(SCHEMA),
        "available_versions": ["v1"],
    }


@pytest.fixture
def endpoint():
    original_threads = set(threading.enumerate())
    tools = [
        entry(),
        {
            **entry("list_invoices", "/billing"),
            "description": "List invoices for a customer",
            "input_schema": INVOICE_SCHEMA,
        },
    ]
    state = {
        "requests": [],
        "mode": "json",
        "session": True,
        "protocol_version": "2025-06-18",
        "status": 200,
        "delay": 0,
        "catalog": {"tools": copy.deepcopy(tools)},
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data=b"", content_type="application/json", session=False):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if state.get("redirect"):
                self.send_header("Location", state["redirect"])
            if session:
                self.send_header("Mcp-Session-Id", "test-session")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            state["requests"].append(("GET", self.path, dict(self.headers), None))
            if self.path != "/prefix/api/tool-catalog":
                self.reply(405)
                return
            payload = state["catalog"]
            if self.headers.get("Authorization") == "Bearer restricted":
                payload = {"tools": []}
            self.reply(state["status"], json.dumps(payload).encode())

        def do_DELETE(self):
            state["requests"].append(("DELETE", self.path, dict(self.headers), None))
            self.reply(405)  # Session termination is optional.

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append(("POST", self.path, dict(self.headers), data))
            if self.path != "/prefix/virtual/test":
                self.reply(404)
                return
            if state["status"] != 200:
                self.reply(state["status"], b"secret-server-body")
                return
            if data["method"] in state.get("denied_methods", ()):
                self.reply(
                    403,
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": data.get("id"),
                            "error": {
                                "code": -32003,
                                "message": "Access denied: secret-server-body",
                                "data": {"reason": "not_permitted"},
                            },
                        }
                    ).encode(),
                )
                return
            if "id" not in data:
                self.reply(202)
                return
            method = data["method"]
            if method == "initialize":
                result = {
                    "protocolVersion": state["protocol_version"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "fixture", "version": "1"},
                }
            elif method == "tools/list":
                time.sleep(state["delay"])
                second = data.get("params", {}).get("cursor") == "page-2"
                tool = tools[1 if second else 0]
                result = {
                    "tools": [
                        {
                            "name": tool["tool_name"],
                            "description": tool["description"],
                            "inputSchema": tool["input_schema"],
                        }
                    ]
                }
                if not second or state.get("repeat_cursor"):
                    result["nextCursor"] = "page-2"
            else:
                result = {"content": [{"type": "text", "text": "real response"}]}
            body = json.dumps({"jsonrpc": "2.0", "id": data["id"], "result": result}).encode()
            if state["mode"] == "sse":
                # Exercise an SSE notification preceding the response, not just a JSON body.
                notice = b'event: message\ndata: {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n\n'
                body = notice + b"event: message\ndata: " + body + b"\n\n"
            self.reply(
                200,
                body,
                "text/event-stream" if state["mode"] == "sse" else "application/json",
                session=state["session"] and method == "initialize",
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state["base"] = f"http://127.0.0.1:{server.server_port}/prefix"
    state["url"] = state["base"] + "/virtual/test"
    yield state
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)
    assert not thread.is_alive()
    assert not [t for t in threading.enumerate() if t not in original_threads and "portal" in t.name]


@pytest.mark.parametrize("mode", ["json", "sse"])
@pytest.mark.parametrize("session", [True, False])
@pytest.mark.parametrize("protocol_version", ["2025-06-18", "2025-11-25"])
def test_transport_lifecycle_pagination_and_headers(endpoint, mode, session, protocol_version):
    endpoint.update(mode=mode, session=session, protocol_version=protocol_version)
    config = MCPServerConfig(
        name="gateway",
        transport="streamable-http",
        http_url=endpoint["url"],
        headers={"Authorization": "Bearer fixture", "X-Test": "retained"},
    )
    client = MCPClient(config)
    with client:
        tools = client.list_tools()
        assert [t.name for t in tools] == ["get_customer", "list_invoices"]
        assert tools[0].input_schema == SCHEMA
        assert client.call_tool("get_customer", {})["content"][0]["text"] == "real response"
    assert client._streamable_client is None
    for method, path, headers, body in endpoint["requests"]:
        headers = {key.lower(): value for key, value in headers.items()}
        assert path == "/prefix/virtual/test"
        assert headers["authorization"] == "Bearer fixture"
        assert headers["x-test"] == "retained"
        if body and body["method"] == "tools/list":
            assert headers["mcp-protocol-version"] == protocol_version
            assert headers.get("mcp-session-id") == ("test-session" if session else None)
    assert any(r[3] and r[3]["method"] == "notifications/initialized" for r in endpoint["requests"])
    assert any(r[0] == "DELETE" for r in endpoint["requests"]) == session


def test_sync_client_inside_running_event_loop(endpoint):
    async def run():
        with MCPClient(MCPServerConfig(name="test", transport="streamable-http", http_url=endpoint["url"])) as client:
            assert len(client.list_tools()) == 2

    asyncio.run(run())


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failure_cleans_up_and_does_not_leak(endpoint, status, caplog):
    endpoint["status"] = status
    client = MCPClient(
        MCPServerConfig(
            name="test",
            transport="streamable-http",
            http_url=endpoint["url"],
            headers={"Authorization": "Bearer secret-token"},
            read_timeout=1,
        )
    )
    with pytest.raises(RuntimeError, match=f"HTTP {status}") as exc:
        client.connect()
    assert not client._connected
    assert client._streamable_client is None
    assert "secret-token" not in str(exc.value) + caplog.text
    assert "secret-server-body" not in str(exc.value) + caplog.text


def test_timeout_and_repeated_cursor(endpoint):
    config = MCPServerConfig(name="test", transport="streamable-http", http_url=endpoint["url"], read_timeout=0.15)
    endpoint["delay"] = 0.5
    with MCPClient(config) as client:
        with pytest.raises(RuntimeError):
            client.list_tools()
    endpoint["delay"] = 0
    endpoint["repeat_cursor"] = True
    with MCPClient(config) as client:
        with pytest.raises(RuntimeError, match="pagination"):
            client.list_tools()


@pytest.mark.parametrize("source", ["catalog", "streamable-http", "catalog-fallback"])
def test_gateway_discovery_to_local_agent(endpoint, source):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition

    from stuntdouble import CallRecorder, create_mockable_tool_wrapper, inject_scenario_metadata

    endpoint["denied_methods"] = {"tools/call"}
    headers = {"Authorization": "Bearer fixture"}
    mirror = ToolMirror.for_langgraph(quality="fast")
    if source == "catalog-fallback":
        endpoint["catalog"]["tools"][1]["input_schema"] = {}
        with pytest.raises(ValueError, match="empty input_schema.*Streamable HTTP"):
            mirror.mirror(registry_url=endpoint["base"], headers=headers)
        assert mirror.list_mirrors() == []
        assert mirror.langgraph_registry.list_registered() == []

    if source == "catalog":
        # Different backends can report the same name. The agent uses the configured local alias.
        endpoint["catalog"]["tools"][1]["tool_name"] = "get_customer"
        result = mirror.mirror(
            registry_url=endpoint["base"],
            headers=headers,
            tool_name_map={("/billing", "get_customer"): "list_invoices"},
        )
    else:
        result = mirror.mirror(http_url=endpoint["url"], transport="streamable-http", headers=headers)

    assert result["tools"] == ["get_customer", "list_invoices"]
    tools = mirror.to_langchain_tools()
    assert tools[0].args_schema == SCHEMA
    assert tools[0].description == "Look up a customer"
    assert tools[1].args_schema == INVOICE_SCHEMA
    assert tools[1].description == "List invoices for a customer"
    discovery_requests = list(endpoint["requests"])
    for _, _, request_headers, _ in discovery_requests:
        assert {key.lower(): value for key, value in request_headers.items()}["authorization"] == headers[
            "Authorization"
        ]
    if source == "catalog":
        assert [(method, path) for method, path, _, _ in discovery_requests] == [("GET", "/prefix/api/tool-catalog")]
    else:
        assert [
            body.get("params", {}).get("cursor")
            for _, _, _, body in discovery_requests
            if body and body["method"] == "tools/list"
        ] == [None, "page-2"]

    mirror.customize("get_customer", {"id": "C1"})
    mirror.customize("list_invoices", {"invoices": [{"id": "INV1"}]})
    recorder = CallRecorder()

    def agent(state: MessagesState):
        message = state["messages"][-1]
        if isinstance(message, HumanMessage):
            call = {"id": "customer", "name": "get_customer", "args": {"customer": {"id": "lookup"}}}
        else:
            assert isinstance(message, ToolMessage)
            result = json.loads(message.content)
            if message.name == "list_invoices":
                return {"messages": [AIMessage(content=f"Found invoice {result['invoices'][0]['id']}.")]}
            assert message.name == "get_customer"
            call = {"id": "invoices", "name": "list_invoices", "args": {"customer_id": result["id"]}}
        return {"messages": [AIMessage(content="", tool_calls=[call])]}

    builder = StateGraph(MessagesState)
    builder.add_node("agent", agent)
    wrapper = create_mockable_tool_wrapper(mirror.langgraph_registry, recorder=recorder)
    builder.add_node("tools", ToolNode(tools, awrap_tool_call=wrapper))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", tools_condition)
    builder.add_edge("tools", "agent")
    graph = builder.compile()
    config = inject_scenario_metadata({}, {"scenario_id": "gateway-test"})

    output = asyncio.run(
        graph.ainvoke({"messages": [HumanMessage(content="List this customer's invoices.")]}, config=config)
    )

    assert output["messages"][-1].content == "Found invoice INV1."
    assert [message.tool_call_id for message in output["messages"] if isinstance(message, ToolMessage)] == [
        "customer",
        "invoices",
    ]
    assert [call.tool_name for call in recorder.calls] == ["get_customer", "list_invoices"]
    recorder.assert_called_with("get_customer", customer={"id": "lookup"})
    recorder.assert_called_with("list_invoices", customer_id="C1")
    assert all(call.was_mocked for call in recorder.calls)
    assert endpoint["requests"] == discovery_requests


def test_catalog_duplicate_names_mapping_provenance_and_identity(endpoint):
    endpoint["catalog"] = {"tools": [entry(), entry(path="/other")]}
    mirror = ToolMirror.for_ci()
    with pytest.raises(ValueError, match="Duplicate"):
        mirror.mirror(registry_url=endpoint["base"])
    assert mirror.list_mirrors() == []
    mapping = {("/crm", "get_customer"): "crm_customer", ("/other", "get_customer"): "other_customer"}
    result = mirror.mirror(registry_url=endpoint["base"], tool_name_map=mapping)
    assert result["tools"] == ["crm_customer", "other_customer"]
    definition = mirror.registry.get_tool_definition("crm_customer")
    assert definition.metadata["server_path"] == "/crm"
    assert definition.metadata["original_tool_name"] == "get_customer"
    assert definition.metadata["available_versions"] == ["v1"]
    definition.input_schema.clear()
    assert mirror.registry.get_tool_definition("crm_customer").input_schema == SCHEMA
    # No cached catalog is shared between caller identities.
    with pytest.raises(ValueError, match="fresh ToolMirror"):
        mirror.mirror(registry_url=endpoint["base"], headers={"Authorization": "Bearer restricted"})
    restricted = ToolMirror.for_ci()
    assert (
        restricted.mirror(registry_url=endpoint["base"], headers={"Authorization": "Bearer restricted"})["tools"] == []
    )
    assert restricted.list_mirrors() == []
    with pytest.raises(ValueError, match="already registered"):
        mirror.mirror(registry_url=endpoint["base"], tool_name_map=mapping)


@pytest.mark.parametrize("payload", [{}, {"tools": None}, {"tools": [None]}, {"tools": [entry(), {}]}])
def test_catalog_invalid_payload_has_no_partial_registration(endpoint, payload):
    endpoint["catalog"] = payload
    mirror = ToolMirror.for_ci()
    with pytest.raises(ValueError):
        mirror.mirror(registry_url=endpoint["base"])
    assert mirror.list_mirrors() == []


def test_catalog_missing_upstream_schema_fails_without_partial_registration(endpoint):
    missing_schema = entry("missing_schema")
    missing_schema["input_schema"] = {}
    endpoint["catalog"] = {"tools": [entry(), missing_schema]}
    mirror = ToolMirror.for_ci()

    with pytest.raises(ValueError, match="empty input_schema.*Streamable HTTP"):
        mirror.mirror(registry_url=endpoint["base"])

    assert mirror.list_mirrors() == []


def test_visible_catalog_can_be_mirrored_without_gateway_invocation_grants(endpoint, caplog):
    # A registry view_all identity can read the REST catalog while MCP access is denied.
    endpoint["denied_methods"] = {"initialize", "tools/list", "tools/call"}
    headers = {"Authorization": "Bearer read-only-secret"}
    mirror = ToolMirror.for_ci()

    assert mirror.mirror(registry_url=endpoint["base"], headers=headers)["mirrored_count"] == 2
    mirror.customize("get_customer", {"id": "local-only"})
    assert mirror.registry.get_mock_function("get_customer")(customer={"id": "C1"}) == {"id": "local-only"}
    assert [request[0] for request in endpoint["requests"]] == ["GET"]

    client = MCPClient(
        MCPServerConfig(name="read-only", transport="streamable-http", http_url=endpoint["url"], headers=headers)
    )
    with pytest.raises(RuntimeError, match="HTTP 403") as exc:
        client.connect()
    assert not client._connected
    assert client._streamable_client is None
    assert "read-only-secret" not in str(exc.value) + caplog.text
    assert "secret-server-body" not in str(exc.value) + caplog.text
    assert not any(request[3] and request[3]["method"] == "tools/call" for request in endpoint["requests"])


def test_discovery_success_does_not_hide_gateway_call_denial(endpoint, caplog):
    endpoint["denied_methods"] = {"tools/call"}
    client = MCPClient(
        MCPServerConfig(
            name="list-only",
            transport="streamable-http",
            http_url=endpoint["url"],
            headers={"Authorization": "Bearer list-only-secret"},
            read_timeout=2,
        )
    )
    with client:
        assert len(client.list_tools()) == 2
        with pytest.raises(RuntimeError, match="HTTP 403") as exc:
            client.call_tool("get_customer", {"customer": {"id": "C1"}})
        with pytest.raises(RuntimeError, match="HTTP 403"):
            client.call_tool("get_customer", {"customer": {"id": "C1"}})
    assert client._streamable_client is None
    assert "list-only-secret" not in str(exc.value) + caplog.text
    assert "secret-server-body" not in str(exc.value) + caplog.text
    assert sum(bool(request[3] and request[3]["method"] == "tools/call") for request in endpoint["requests"]) == 1
    # An explicit reconnect starts a new session without retaining the old failure.
    endpoint["denied_methods"] = set()
    with client:
        assert client.call_tool("get_customer", {})["content"][0]["text"] == "real response"


def test_catalog_preserves_explicit_no_argument_tool_schema(endpoint):
    no_arguments = {"type": "object", "properties": {}, "additionalProperties": False}
    tool = entry()
    tool["input_schema"] = no_arguments
    endpoint["catalog"] = {"tools": [tool]}
    mirror = ToolMirror.for_ci()

    assert mirror.mirror(registry_url=endpoint["base"])["mirrored_count"] == 1
    assert mirror.to_langchain_tools()[0].args_schema == no_arguments


@pytest.mark.parametrize("status", [302, 401, 403, 500])
def test_catalog_errors_never_become_empty_success(endpoint, status):
    endpoint["status"] = status
    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        ToolMirror.for_ci().mirror(registry_url=endpoint["base"])


def test_catalog_mapping_typos_and_missing_selection(endpoint):
    with pytest.raises(ValueError, match="absent"):
        RegistryCatalogDiscoverer.parse(endpoint["catalog"], tool_name_map={("/missing", "tool"): "x"})
    mirror = ToolMirror.for_ci()
    with pytest.raises(ValueError, match="absent"):
        mirror.mirror(registry_url=endpoint["base"], tools=["missing"])
    assert mirror.list_mirrors() == []
    assert mirror.mirror(registry_url=endpoint["base"], tools=[])["mirrored_count"] == 0


def test_source_conflicts_and_invalid_config(endpoint):
    mirror = ToolMirror.for_ci()
    with pytest.raises(ValueError, match="cannot be combined"):
        mirror.mirror(registry_url=endpoint["base"], http_url=endpoint["url"])
    with pytest.raises(ValueError, match="require"):
        mirror.mirror(["python"], transport="streamable-http")
    for timeout in [0, -1, float("inf"), float("nan")]:
        with pytest.raises(ValueError):
            MCPServerConfig(name="test", transport="streamable-http", http_url=endpoint["url"], read_timeout=timeout)


def test_definition_survives_metadata_roundtrip(endpoint, tmp_path):
    from stuntdouble.mirroring.mirror_registry import MirroredToolRegistry

    mirror = ToolMirror.for_ci()
    mirror.registry = MirroredToolRegistry(storage_dir=tmp_path)
    mirror.mirror(registry_url=endpoint["base"])
    restored = MirroredToolRegistry(storage_dir=tmp_path)
    assert restored.get_tool_definition("get_customer").input_schema == SCHEMA
    assert restored.get_tool_definition("get_customer").metadata["server_path"] == "/crm"


def test_cross_origin_redirect_is_not_followed(endpoint):
    endpoint.update(status=307, redirect="http://127.0.0.1:1/must-not-receive-token")
    config = MCPServerConfig(
        name="redirect",
        transport="streamable-http",
        http_url=endpoint["url"],
        headers={"Authorization": "Bearer fixture"},
        read_timeout=1,
    )
    with pytest.raises(RuntimeError, match="HTTP 307"):
        MCPClient(config).connect()
    assert len(endpoint["requests"]) == 1


@pytest.mark.parametrize("source", ["http", "catalog"])
@pytest.mark.parametrize("use_langgraph", [False, True])
def test_generation_failure_rolls_back_new_tools_and_allows_retry(endpoint, monkeypatch, source, use_langgraph):
    mirror = ToolMirror.for_langgraph(quality="fast") if use_langgraph else ToolMirror.for_ci()
    mirror.customize("existing_tool", {"source": "existing"})
    existing_mock = mirror.registry.get_mock_function("existing_tool")
    original = mirror.generator.generate_mock
    options = (
        {"http_url": endpoint["url"], "transport": "streamable-http"}
        if source == "http"
        else {"registry_url": endpoint["base"]}
    )

    def fail_second(definition, *args, **kwargs):
        if definition.name == "list_invoices":
            raise RuntimeError("generation failed")
        return original(definition, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(mirror.generator, "generate_mock", fail_second)
        with pytest.raises(RuntimeError, match="generation failed"):
            mirror.mirror(**options)
    assert mirror.list_mirrors() == []
    assert mirror.registry.list_mock_functions() == {"existing_tool": existing_mock}
    if use_langgraph:
        assert mirror.langgraph_registry.list_registered() == ["existing_tool"]
        assert mirror.langgraph_registry.resolve("existing_tool", {}) is existing_mock

    result = mirror.mirror(**options)
    assert result["tools"] == ["get_customer", "list_invoices"]
    assert set(mirror.registry.list_mock_functions()) == {"existing_tool", "get_customer", "list_invoices"}
    assert mirror.registry.get_mock_function("existing_tool") is existing_mock
    if use_langgraph:
        assert set(mirror.langgraph_registry.list_registered()) == {"existing_tool", "get_customer", "list_invoices"}
        assert mirror.langgraph_registry.resolve("existing_tool", {}) is existing_mock


@pytest.mark.parametrize("source", ["http", "catalog"])
def test_metadata_failure_rolls_back_owned_mocks(endpoint, monkeypatch, source):
    mirror = ToolMirror.for_langgraph(quality="fast")
    options = (
        {"http_url": endpoint["url"], "transport": "streamable-http"}
        if source == "http"
        else {"registry_url": endpoint["base"]}
    )

    def manual_mock():
        return {"source": "manual"}

    mirror.langgraph_registry.register("manual_tool", lambda metadata: manual_mock)
    original_save = mirror.registry._save_metadata

    def fail_second_save(metadata):
        if metadata.tool_name == "list_invoices":
            raise OSError("metadata save failed")
        return original_save(metadata)

    with monkeypatch.context() as patch:
        patch.setattr(mirror.registry, "_save_metadata", fail_second_save)
        with pytest.raises(OSError, match="metadata save failed"):
            mirror.mirror(**options)

    assert mirror.list_mirrors() == []
    assert mirror.registry.list_mock_functions() == {}
    assert mirror.langgraph_registry.list_registered() == ["manual_tool"]
    assert mirror.langgraph_registry.resolve("manual_tool", {}) is manual_mock

    result = mirror.mirror(**options)
    assert result["mirrored_count"] == 2
    assert set(mirror.langgraph_registry.list_registered()) == {"manual_tool", "get_customer", "list_invoices"}
    assert mirror.langgraph_registry.resolve("manual_tool", {}) is manual_mock


def test_catalog_persistence_treats_remote_names_as_data(endpoint, tmp_path):
    from stuntdouble.mirroring.mirror_registry import MirroredToolRegistry

    remote = entry("../../outside", "/unusual")
    remote["server_name"] = "../outside"
    endpoint["catalog"] = {"tools": [remote]}
    mirror = ToolMirror.for_ci()
    mirror.registry = MirroredToolRegistry(storage_dir=tmp_path)
    mirror.mirror(registry_url=endpoint["base"])
    files = list(tmp_path.rglob("*.json"))
    assert len(files) == 1
    assert files[0].resolve().is_relative_to(tmp_path.resolve())
    assert MirroredToolRegistry(storage_dir=tmp_path).get_tool_definition("../../outside").name == "../../outside"
