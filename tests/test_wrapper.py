"""
Unit tests for create_mockable_tool_wrapper.

Tests the mockable tool wrapper factory and its behavior.
"""

import asyncio
import json
from typing import Any
from unittest.mock import MagicMock

import pytest


def run_async(coro):
    """Helper to run async code in sync tests."""
    return asyncio.run(coro)


def create_mock_tool_runtime(config: dict | None = None):
    """Create a mock ToolRuntime for testing."""
    from langgraph.prebuilt.tool_node import ToolRuntime

    return ToolRuntime(
        state={},
        context=None,
        config=config or {},
        stream_writer=None,
        tool_call_id=None,
        store=None,
    )


class TestCreateMockableToolWrapper:
    """Tests for create_mockable_tool_wrapper factory."""

    def _create_request(
        self,
        tool_name: str = "test_tool",
        tool_args: dict | None = None,
        scenario_metadata: dict | None = None,
        thread_id: str | None = None,
    ):
        """Create a mock ToolCallRequest using native LangGraph types."""
        from langgraph.prebuilt.tool_node import ToolCallRequest

        tool_call = {
            "name": tool_name,
            "args": tool_args or {},
            "id": "call-123",
        }

        config = {}
        if scenario_metadata is not None:
            config = {"configurable": {"scenario_metadata": scenario_metadata}}
            if thread_id is not None:
                config["configurable"]["thread_id"] = thread_id

        tool = MagicMock()
        tool.name = tool_name

        runtime = create_mock_tool_runtime(config)

        return ToolCallRequest(
            tool_call=tool_call,
            tool=tool,
            state={},
            runtime=runtime,
        )

    def test_creates_callable_wrapper(self):
        """Test that factory returns a callable wrapper."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        wrapper = create_mockable_tool_wrapper(registry)

        assert callable(wrapper)

    def test_no_scenario_metadata_calls_execute(self):
        """Test that without scenario_metadata, execute is called."""
        from langchain_core.messages import ToolMessage

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        wrapper = create_mockable_tool_wrapper(registry)

        request = self._create_request(scenario_metadata=None)

        execute_called = False
        expected_result = ToolMessage(
            content="real_result",
            name="test_tool",
            tool_call_id="call-123",
        )

        async def mock_execute(req):
            nonlocal execute_called
            execute_called = True
            return expected_result

        result = run_async(wrapper(request, mock_execute))

        assert execute_called is True
        assert result == expected_result

    def test_with_mock_returns_mocked_result(self):
        """Test that with scenario_metadata and mock, mocked result is returned."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register(
            "test_tool",
            mock_fn=lambda md: lambda **kw: {"mocked": True, **kw},
        )

        wrapper = create_mockable_tool_wrapper(registry)

        request = self._create_request(
            tool_args={"city": "NYC"},
            scenario_metadata={"mode": "mock"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert result.status == "success"
        assert "mocked" in result.content
        assert "NYC" in result.content

    def test_missing_mock_raises_error_in_strict_mode(self):
        """Test that missing mock raises MissingMockError in strict mode."""
        from stuntdouble import (
            MissingMockError,
            MockToolsRegistry,
            create_mockable_tool_wrapper,
        )

        registry = MockToolsRegistry()
        # No mock registered for test_tool

        wrapper = create_mockable_tool_wrapper(
            registry,
            require_mock_when_scenario=True,
        )

        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        with pytest.raises(MissingMockError) as exc_info:
            run_async(wrapper(request, mock_execute))

        assert exc_info.value.tool_name == "test_tool"

    def test_missing_mock_falls_back_in_lenient_mode(self):
        """Test that missing mock falls back to execute in lenient mode."""
        from langchain_core.messages import ToolMessage

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        # No mock registered for test_tool

        wrapper = create_mockable_tool_wrapper(
            registry,
            require_mock_when_scenario=False,  # Lenient mode
        )

        request = self._create_request(scenario_metadata={"mode": "mock"})

        execute_called = False
        expected_result = ToolMessage(
            content="fallback_result",
            name="test_tool",
            tool_call_id="call-123",
        )

        async def mock_execute(req):
            nonlocal execute_called
            execute_called = True
            return expected_result

        result = run_async(wrapper(request, mock_execute))

        assert execute_called is True
        assert result == expected_result

    def test_mock_error_returns_error_message(self):
        """Test that mock execution errors return error ToolMessage."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        def failing_mock(**kwargs):
            raise ValueError("Mock failed")

        registry.register(
            "test_tool",
            mock_fn=lambda md: failing_mock,
        )

        wrapper = create_mockable_tool_wrapper(registry)

        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert result.status == "error"
        assert "Mock error" in result.content

    def test_strict_mock_errors_reraises(self):
        """Test that strict_mock_errors=True re-raises mock exceptions."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        def failing_mock(**kwargs):
            raise ValueError("Mock failed")

        registry.register(
            "test_tool",
            mock_fn=lambda md: failing_mock,
        )

        wrapper = create_mockable_tool_wrapper(registry, strict_mock_errors=True)

        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        with pytest.raises(ValueError, match="Mock failed"):
            run_async(wrapper(request, mock_execute))

    def test_input_not_matched_raises_missing_mock_in_strict_mode(self):
        """Test that InputNotMatchedError from builder triggers MissingMockError."""
        from stuntdouble import (
            MissingMockError,
            MockToolsRegistry,
            create_mockable_tool_wrapper,
        )

        registry = MockToolsRegistry()
        registry.mock("test_tool").when(status="active").returns({"bills": []})

        wrapper = create_mockable_tool_wrapper(registry, require_mock_when_scenario=True)

        request = self._create_request(
            tool_args={"status": "inactive"},
            scenario_metadata={"mode": "mock"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        with pytest.raises(MissingMockError, match="conditions were not met"):
            run_async(wrapper(request, mock_execute))

    def test_input_not_matched_falls_back_in_lenient_mode(self):
        """Test that InputNotMatchedError falls back to real tool in lenient mode."""
        from langchain_core.messages import ToolMessage

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.mock("test_tool").when(status="active").returns({"bills": []})

        wrapper = create_mockable_tool_wrapper(registry, require_mock_when_scenario=False)

        request = self._create_request(
            tool_args={"status": "inactive"},
            scenario_metadata={"mode": "mock"},
        )

        expected_result = ToolMessage(
            content="real_result",
            name="test_tool",
            tool_call_id="call-123",
        )

        async def mock_execute(req):
            return expected_result

        result = run_async(wrapper(request, mock_execute))
        assert result == expected_result

    def test_mock_with_dict_result(self):
        """Test that dict mock results are JSON-serialized."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register(
            "test_tool",
            mock_fn=lambda md: lambda: {"customers": [{"name": "Test"}]},
        )

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert "customers" in result.content
        assert "Test" in result.content

    def test_mock_with_string_result(self):
        """Test that string mock results are used directly."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register(
            "test_tool",
            mock_fn=lambda md: lambda: "Simple string result",
        )

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert result.content == "Simple string result"

    def test_async_mock_function(self):
        """Test that async mock functions are awaited."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        async def async_mock(**kwargs):
            return {"async_result": True}

        registry.register(
            "test_tool",
            mock_fn=lambda md: async_mock,
        )

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert "async_result" in result.content

    def test_async_factory_is_awaited_before_mock_execution(self):
        """Test that async mock factories are awaited before calling the resolved mock."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        async def async_factory(scenario_metadata, config=None):
            await asyncio.sleep(0)
            return lambda city: {"city": city, "mode": scenario_metadata["mode"]}

        registry.register("test_tool", mock_fn=async_factory)

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(
            tool_args={"city": "NYC"},
            scenario_metadata={"mode": "mock"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert result.status == "success"
        assert '"city": "NYC"' in result.content
        assert '"mode": "mock"' in result.content

    def test_async_factory_error_reraises_in_strict_mode(self):
        """Test that strict mode re-raises exceptions from async mock factories as MockFactoryError."""
        from stuntdouble import MockFactoryError, MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        async def failing_factory(scenario_metadata, config=None):
            await asyncio.sleep(0)
            raise RuntimeError("factory blew up")

        registry.register("test_tool", mock_fn=failing_factory)

        wrapper = create_mockable_tool_wrapper(registry, strict_mock_errors=True)
        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        with pytest.raises(MockFactoryError, match="factory blew up") as exc_info:
            run_async(wrapper(request, mock_execute))
        assert isinstance(exc_info.value.__cause__, RuntimeError)


class TestMockFactoryErrors:
    """A mock factory that raises during resolution (#58)."""

    def _setup(self, **wrapper_kwargs):
        from stuntdouble import CallRecorder, MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        def factory(md):
            return md["mocks"]["t"][0]["output"]  # KeyError: this scenario has no "mocks"

        registry.register("test_tool", mock_fn=factory)
        recorder = CallRecorder()
        wrapper = create_mockable_tool_wrapper(registry, recorder=recorder, **wrapper_kwargs)
        return wrapper, recorder

    def _request(self):
        return TestCreateMockableToolWrapper()._create_request(scenario_metadata={"scenario_id": "x"})

    async def _execute(self, req):
        raise AssertionError("the real tool must not run")

    def test_returns_an_error_tool_message(self):
        wrapper, recorder = self._setup()
        result = run_async(wrapper(self._request(), self._execute))
        assert result.status == "error"
        assert "Mock error" in result.content and "KeyError" in result.content
        (call,) = recorder.get_calls("test_tool")
        assert call.error is not None and call.was_mocked

    def test_strict_mode_raises_the_factory_error_not_missing_mock(self):
        from stuntdouble import MissingMockError, MockFactoryError

        wrapper, _ = self._setup(strict_mock_errors=True, require_mock_when_scenario=True)
        with pytest.raises(MockFactoryError) as exc_info:
            run_async(wrapper(self._request(), self._execute))
        assert not isinstance(exc_info.value, MissingMockError)
        assert isinstance(exc_info.value.__cause__, KeyError)


class TestAsyncMockFactoryErrors:
    """An async mock factory that raises during resolution (#79)."""

    def _setup(self, **wrapper_kwargs):
        from stuntdouble import CallRecorder, MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        async def factory(md):
            await asyncio.sleep(0)
            return md["mocks"]["t"][0]["output"]  # KeyError: this scenario has no "mocks"

        registry.register("test_tool", mock_fn=factory)
        recorder = CallRecorder()
        wrapper = create_mockable_tool_wrapper(registry, recorder=recorder, **wrapper_kwargs)
        return wrapper, recorder

    def _request(self):
        return TestCreateMockableToolWrapper()._create_request(scenario_metadata={"scenario_id": "x"})

    async def _execute(self, req):
        raise AssertionError("the real tool must not run")

    def test_returns_an_error_tool_message(self):
        from stuntdouble import MockFactoryError

        wrapper, recorder = self._setup()
        result = run_async(wrapper(self._request(), self._execute))
        assert result.status == "error"
        assert "Mock error" in result.content and "KeyError" in result.content
        (call,) = recorder.get_calls("test_tool")
        assert call.error is not None and call.was_mocked
        assert isinstance(call.error, MockFactoryError)

    def test_strict_mode_raises_the_factory_error_not_missing_mock(self):
        from stuntdouble import MissingMockError, MockFactoryError

        wrapper, _ = self._setup(strict_mock_errors=True, require_mock_when_scenario=True)
        with pytest.raises(MockFactoryError) as exc_info:
            run_async(wrapper(self._request(), self._execute))
        assert not isinstance(exc_info.value, MissingMockError)
        assert isinstance(exc_info.value.__cause__, KeyError)


class TestMockResponseTypes:
    """Mocks can return what a real tool returns instead of being stringified (#64)."""

    def _run(self, mock_result, tool=None, recorder=None):
        """Run a mock that returns mock_result through the wrapper."""
        from langgraph.prebuilt.tool_node import ToolCallRequest

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register("test_tool", mock_fn=lambda md: lambda **kw: mock_result)
        wrapper = create_mockable_tool_wrapper(registry, recorder=recorder)

        request = ToolCallRequest(
            tool_call={"name": "test_tool", "args": {}, "id": "call-123"},
            tool=tool or MagicMock(),
            state={},
            runtime=create_mock_tool_runtime({"configurable": {"scenario_metadata": {"mode": "mock"}}}),
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        return run_async(wrapper(request, mock_execute))

    def test_tool_message_is_not_stringified(self):
        from langchain_core.messages import ToolMessage

        result = self._run(ToolMessage(content="hello", tool_call_id=""))

        assert isinstance(result, ToolMessage)
        assert result.content == "hello"

    def test_tool_message_missing_fields_are_filled_in(self):
        from langchain_core.messages import ToolMessage

        result = self._run(ToolMessage(content="hello", tool_call_id=""))

        assert result.name == "test_tool"
        assert result.tool_call_id == "call-123"

    def test_tool_message_fields_set_by_the_mock_are_kept(self):
        from langchain_core.messages import ToolMessage

        result = self._run(
            ToolMessage(content="boom", name="custom", tool_call_id="fixed", status="error", artifact={"raw": 1})
        )

        assert result.name == "custom"
        assert result.tool_call_id == "fixed"
        assert result.status == "error"
        assert result.artifact == {"raw": 1}

    def test_shared_tool_message_is_not_mutated(self):
        from langchain_core.messages import ToolMessage

        shared = ToolMessage(content="hello", tool_call_id="")

        self._run(shared)

        assert shared.tool_call_id == ""
        assert shared.name is None

    def test_command_passes_through_with_its_other_fields(self):
        from langgraph.types import Command

        result = self._run(Command(update={"flag": "on"}, goto="next"))

        assert isinstance(result, Command)
        assert result.update == {"flag": "on"}
        assert result.goto == "next"

    def test_command_tool_messages_get_the_tool_call_id(self):
        from langchain_core.messages import AIMessage, ToolMessage
        from langgraph.types import Command

        ai_message = AIMessage(content="kept")
        original = ToolMessage(content="ok", tool_call_id="")

        result = self._run(Command(update={"flag": "on", "messages": [ai_message, original]}))

        assert result.update["flag"] == "on"
        assert result.update["messages"][0] is ai_message
        assert result.update["messages"][1].tool_call_id == "call-123"
        assert result.update["messages"][1].name == "test_tool"
        assert original.tool_call_id == ""

    def test_command_list_update_tool_messages_get_the_tool_call_id(self):
        from langchain_core.messages import ToolMessage
        from langgraph.types import Command

        result = self._run(Command(update=[ToolMessage(content="ok", tool_call_id="")]))

        assert result.update[0].tool_call_id == "call-123"

    def test_command_with_a_single_tool_message_gets_the_tool_call_id(self):
        from langchain_core.messages import ToolMessage
        from langgraph.types import Command

        result = self._run(Command(update={"messages": ToolMessage(content="ok", tool_call_id="")}))

        assert result.update["messages"].tool_call_id == "call-123"

    def test_command_messages_that_are_not_tool_messages_are_left_alone(self):
        from langgraph.types import Command

        raw = {"role": "tool", "content": "ok", "tool_call_id": ""}

        result = self._run(Command(update={"messages": [raw]}))

        assert result.update["messages"] == [raw]

    def test_empty_tool_call_id_is_not_replaced_when_the_call_has_none(self):
        from langchain_core.messages import ToolMessage

        from stuntdouble.wrapper import _build_tool_response

        message = _build_tool_response(ToolMessage(content="ok", tool_call_id=""), "test_tool", None, None)

        assert message.tool_call_id == ""
        assert message.name == "test_tool"

    def test_command_without_messages_is_unchanged(self):
        from langgraph.types import Command

        command = Command(update={"flag": "on"})

        assert self._run(command) is command

    def test_command_mock_updates_graph_state_through_tool_node(self):
        """A real graph: the state update applies and the ToolMessage answers the model's call."""
        from typing import Annotated

        from langchain_core.messages import AIMessage, ToolMessage
        from langchain_core.tools import InjectedToolCallId, tool
        from langgraph.graph import END, START, MessagesState, StateGraph
        from langgraph.prebuilt import ToolNode
        from langgraph.types import Command

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        @tool
        def set_flag(value: str, tool_call_id: Annotated[str, InjectedToolCallId]) -> Command:
            """Real tool, must not run."""
            raise AssertionError("Real tool should not be called")

        class State(MessagesState):
            flag: str

        registry = MockToolsRegistry()
        registry.register(
            "set_flag",
            mock_fn=lambda md: (
                lambda **kw: Command(
                    update={"flag": kw["value"], "messages": [ToolMessage(content="done", tool_call_id="")]}
                )
            ),
        )
        builder = StateGraph(State)
        builder.add_node("tools", ToolNode([set_flag], awrap_tool_call=create_mockable_tool_wrapper(registry)))
        builder.add_edge(START, "tools")
        builder.add_edge("tools", END)
        graph = builder.compile()

        model_call = AIMessage(content="", tool_calls=[{"name": "set_flag", "args": {"value": "on"}, "id": "call-1"}])
        result = run_async(
            graph.ainvoke(
                {"messages": [model_call]},
                config={"configurable": {"scenario_metadata": {"mode": "mock"}}},
            )
        )

        assert result["flag"] == "on"
        assert result["messages"][-1].tool_call_id == "call-1"

    def test_content_and_artifact_tuple_builds_a_tool_message(self):
        tool = MagicMock()
        tool.response_format = "content_and_artifact"

        result = self._run(({"summary": "ok"}, {"rows": [1, 2]}), tool=tool)

        assert result.content == '{"summary": "ok"}'
        assert result.artifact == {"rows": [1, 2]}
        assert result.status == "success"

    @pytest.mark.parametrize(
        "content",
        [
            [
                {"type": "text", "text": "Two results"},
                {"type": "image_url", "image_url": {"url": "https://x.test/a.png"}},
            ],
            [],
        ],
        ids=["text-and-image", "empty"],
    )
    def test_content_and_artifact_tuple_keeps_content_blocks(self, content):
        tool = MagicMock()
        tool.response_format = "content_and_artifact"

        result = self._run((content, {"rows": [1, 2]}), tool=tool)

        assert result.content == content
        assert result.artifact == {"rows": [1, 2]}

    def test_content_and_artifact_tuple_formats_a_list_that_is_not_content_blocks(self):
        tool = MagicMock()
        tool.response_format = "content_and_artifact"

        result = self._run(([{"id": 1}, {"type": "unknown"}], None), tool=tool)

        assert result.content == '[{"id": 1}, {"type": "unknown"}]'

    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            (["Two results", {"type": "text", "text": "more"}], '["Two results", {"type": "text", "text": "more"}]'),
            (["Bill"], '["Bill"]'),
        ],
        ids=["strings-and-blocks", "strings"],
    )
    def test_content_and_artifact_tuple_serializes_a_list_with_strings(self, content, expected):
        """ToolNode JSON-serializes a real tool's list content unless every item is a block dict."""
        tool = MagicMock()
        tool.response_format = "content_and_artifact"

        result = self._run((content, None), tool=tool)

        assert result.content == expected

    @pytest.mark.parametrize(
        "content",
        [
            [
                {"type": "text", "text": "Two results"},
                {"type": "image_url", "image_url": {"url": "https://example.test/fixture.png"}},
            ],
            (
                {"type": "text", "text": "Bill BILL-001"},
                {"type": "image_url", "image_url": {"url": "https://example.test/bill.png"}},
            ),
            ("Bill", {"type": "text", "text": "details"}),
            ["Bill", {"type": "text", "text": "details"}],
            ["Bill"],
            [],
            {"total": 2},
        ],
        ids=["blocks", "tuple-of-blocks", "tuple-with-strings", "strings-and-blocks", "strings", "empty", "dict"],
    )
    @pytest.mark.parametrize("is_async", [False, True], ids=["sync-tool", "async-tool"])
    def test_content_and_artifact_mock_matches_the_real_tool_through_tool_node(self, content, is_async):
        """A real graph: the mocked ToolMessage has the same content and artifact as the real tool's.

        How a tuple of content blocks comes out depends on the langchain-core version (a list on
        newer ones, a JSON string on older ones), so this compares against the real tool rather
        than a fixed value.
        """
        from langchain_core.messages import AIMessage
        from langchain_core.tools import tool
        from langgraph.graph import END, START, MessagesState, StateGraph
        from langgraph.prebuilt import ToolNode

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        artifact = {"rows": [1, 2]}

        if is_async:

            @tool(response_format="content_and_artifact")
            async def search(query: str) -> tuple[Any, dict]:
                """Search."""
                return content, artifact

        else:

            @tool(response_format="content_and_artifact")
            def search(query: str) -> tuple[Any, dict]:
                """Search."""
                return content, artifact

        registry = MockToolsRegistry()
        registry.register("search", mock_fn=lambda md: lambda **kw: (content, artifact))
        builder = StateGraph(MessagesState)
        builder.add_node("tools", ToolNode([search], awrap_tool_call=create_mockable_tool_wrapper(registry)))
        builder.add_edge(START, "tools")
        builder.add_edge("tools", END)
        graph = builder.compile()

        def call(configurable):
            model_call = AIMessage(content="", tool_calls=[{"name": "search", "args": {"query": "q"}, "id": "call-1"}])
            result = run_async(graph.ainvoke({"messages": [model_call]}, config={"configurable": configurable}))
            return result["messages"][-1]

        real = call({})
        mocked = call({"scenario_metadata": {"mode": "mock"}})

        assert mocked.content == real.content
        assert mocked.artifact == real.artifact == artifact
        assert mocked.tool_call_id == real.tool_call_id == "call-1"

    @pytest.mark.parametrize(
        "response_format,value",
        [("content", ("a", "b")), ("content_and_artifact", ("a", "b", "c"))],
        ids=["tool-without-artifacts", "wrong-length"],
    )
    def test_other_tuples_keep_the_existing_formatting(self, response_format, value):
        tool = MagicMock()
        tool.response_format = response_format

        result = self._run(value, tool=tool)

        assert result.content == str(value)
        assert result.artifact is None

    def test_recorder_stores_the_mocks_raw_result(self):
        from langgraph.types import Command

        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        command = Command(update={"flag": "on"})

        self._run(command, recorder=recorder)

        assert recorder.get_calls("test_tool")[0].result is command


class TestWrapperIntegration:
    """Integration tests for wrapper with registry."""

    def _create_request(
        self,
        tool_name: str = "test_tool",
        tool_args: dict | None = None,
        scenario_metadata: dict | None = None,
    ):
        """Create a mock ToolCallRequest using native LangGraph types."""
        from langgraph.prebuilt.tool_node import ToolCallRequest

        tool_call = {
            "name": tool_name,
            "args": tool_args or {},
            "id": "call-123",
        }

        config = {}
        if scenario_metadata is not None:
            config = {"configurable": {"scenario_metadata": scenario_metadata}}

        tool = MagicMock()
        tool.name = tool_name

        runtime = create_mock_tool_runtime(config)

        return ToolCallRequest(
            tool_call=tool_call,
            tool=tool,
            state={},
            runtime=runtime,
        )

    def test_when_predicate_respected(self):
        """Test that registry when predicate is respected."""
        from langchain_core.messages import ToolMessage

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register(
            "conditional_tool",
            mock_fn=lambda md: lambda: "mocked",
            when=lambda md: md.get("mode") == "mock",
        )

        wrapper = create_mockable_tool_wrapper(
            registry,
            require_mock_when_scenario=False,
        )

        # When predicate returns True (mode=mock)
        request_mock = self._create_request(
            tool_name="conditional_tool",
            scenario_metadata={"mode": "mock"},
        )

        async def mock_execute(req):
            return ToolMessage(
                content="real",
                name=req.tool_call["name"],
                tool_call_id="123",
            )

        result = run_async(wrapper(request_mock, mock_execute))
        assert result.content == "mocked"

        # When predicate returns False (mode=real)
        request_real = self._create_request(
            tool_name="conditional_tool",
            scenario_metadata={"mode": "real"},
        )

        result = run_async(wrapper(request_real, mock_execute))
        assert result.content == "real"


class TestConfigPassingToMockFactory:
    """Tests for passing config to mock factories."""

    def _create_request(
        self,
        tool_name: str = "test_tool",
        tool_args: dict | None = None,
        scenario_metadata: dict | None = None,
        agent_context: dict | None = None,
    ):
        """Create a mock ToolCallRequest with optional agent_context in config."""
        from langgraph.prebuilt.tool_node import ToolCallRequest

        tool_call = {
            "name": tool_name,
            "args": tool_args or {},
            "id": "call-123",
        }

        config = {}
        configurable = {}
        if scenario_metadata is not None:
            configurable["scenario_metadata"] = scenario_metadata
        if agent_context is not None:
            configurable["agent_context"] = agent_context
        if configurable:
            config = {"configurable": configurable}

        tool = MagicMock()
        tool.name = tool_name

        runtime = create_mock_tool_runtime(config)

        return ToolCallRequest(
            tool_call=tool_call,
            tool=tool,
            state={},
            runtime=runtime,
        )

    def test_old_factory_signature_still_works(self):
        """Test that old mock factories with 1 param still work."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        # Old-style factory: only takes scenario_metadata
        def old_style_factory(scenario_metadata):
            return lambda: {"old_style": True}

        registry.register("test_tool", mock_fn=old_style_factory)

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(scenario_metadata={"mode": "mock"})

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert "old_style" in result.content

    def test_new_factory_signature_receives_config(self):
        """Test that new mock factories with 2 params receive config."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        received_config = None

        # New-style factory: takes scenario_metadata and config
        def new_style_factory(scenario_metadata, config=None):
            nonlocal received_config
            received_config = config
            return lambda: {"new_style": True}

        registry.register("test_tool", mock_fn=new_style_factory)

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(
            scenario_metadata={"mode": "mock"},
            agent_context={"user_id": "user_123"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert "new_style" in result.content
        assert received_config is not None
        assert "configurable" in received_config
        assert received_config["configurable"]["agent_context"]["user_id"] == "user_123"

    def test_factory_with_kwargs_receives_config(self):
        """Test that factory with **kwargs receives config via kwargs."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()

        received_kwargs = None

        # Factory with **kwargs
        def kwargs_factory(scenario_metadata, **kwargs):
            nonlocal received_kwargs
            received_kwargs = kwargs
            return lambda: {"kwargs_style": True}

        registry.register("test_tool", mock_fn=kwargs_factory)

        wrapper = create_mockable_tool_wrapper(registry)
        request = self._create_request(
            scenario_metadata={"mode": "mock"},
            agent_context={"user_id": "user_456"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert "kwargs_style" in result.content
        # Config should be passed as second positional arg, not in kwargs
        # sig.bind({}, {}) succeeds, so it's called with 2 args

    def test_context_aware_mock_returns_user_specific_data(self):
        """Test that context-aware mocks can return user-specific data."""
        from stuntdouble import (
            MockToolsRegistry,
            create_mockable_tool_wrapper,
            get_configurable_context,
        )

        registry = MockToolsRegistry()

        # Context-aware factory that returns different data per user
        def user_aware_factory(scenario_metadata, config=None):
            ctx = get_configurable_context(config)
            agent_context = ctx.get("agent_context", {})
            user_id = agent_context.get("user_id")

            mock_data = scenario_metadata.get("mocks", {}).get("test_tool", {})
            user_data = mock_data.get(user_id, mock_data.get("default", {}))

            return lambda: user_data

        registry.register("test_tool", mock_fn=user_aware_factory)

        wrapper = create_mockable_tool_wrapper(registry)

        # Test user_123 gets their specific data
        request_user_123 = self._create_request(
            scenario_metadata={
                "mode": "mock",
                "mocks": {
                    "test_tool": {
                        "user_123": {"approval": "Excellent"},
                        "user_456": {"approval": "Poor"},
                        "default": {"approval": "Fair"},
                    }
                },
            },
            agent_context={"user_id": "user_123"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request_user_123, mock_execute))
        assert "Excellent" in result.content

        # Test user_456 gets their specific data
        request_user_456 = self._create_request(
            scenario_metadata={
                "mode": "mock",
                "mocks": {
                    "test_tool": {
                        "user_123": {"approval": "Excellent"},
                        "user_456": {"approval": "Poor"},
                        "default": {"approval": "Fair"},
                    }
                },
            },
            agent_context={"user_id": "user_456"},
        )

        result = run_async(wrapper(request_user_456, mock_execute))
        assert "Poor" in result.content

        # Test unknown user gets default data
        request_unknown = self._create_request(
            scenario_metadata={
                "mode": "mock",
                "mocks": {
                    "test_tool": {
                        "user_123": {"approval": "Excellent"},
                        "user_456": {"approval": "Poor"},
                        "default": {"approval": "Fair"},
                    }
                },
            },
            agent_context={"user_id": "unknown_user"},
        )

        result = run_async(wrapper(request_unknown, mock_execute))
        assert "Fair" in result.content

    def test_no_arg_tool_mock_with_config(self):
        """Test that no-arg tool mocks can access config for context."""
        from stuntdouble import (
            MockToolsRegistry,
            create_mockable_tool_wrapper,
            get_configurable_context,
        )

        registry = MockToolsRegistry()

        # No-arg tool mock that uses config for user context
        def no_arg_factory(scenario_metadata, config=None):
            ctx = get_configurable_context(config)
            user_id = ctx.get("agent_context", {}).get("user_id", "anonymous")

            # No-arg callable
            def mock_callable():
                return {"user_id": user_id, "message": f"Hello, {user_id}!"}

            return mock_callable

        registry.register("get_current_user", mock_fn=no_arg_factory)

        wrapper = create_mockable_tool_wrapper(registry)

        request = self._create_request(
            tool_name="get_current_user",
            tool_args={},  # No args
            scenario_metadata={"mode": "mock"},
            agent_context={"user_id": "alice"},
        )

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        result = run_async(wrapper(request, mock_execute))

        assert "alice" in result.content
        assert "Hello" in result.content


class TestSequenceThroughWrapper:
    """{{sequence('X')}} advances across wrapper tool calls (#81)."""

    MD = {"mocks": {"create_invoice": [{"output": {"id": "{{sequence('INV')}}"}}]}}

    def test_sequence_advances_across_resolve_calls(self):
        """Three wrapper invocations yield INV-001, INV-002, INV-003."""
        from langchain_core.messages import ToolMessage

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register_data_driven("create_invoice")
        wrapper = create_mockable_tool_wrapper(registry)

        ids: list[str] = []

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        for _ in range(3):
            request = TestCreateMockableToolWrapper()._create_request(
                tool_name="create_invoice",
                tool_args={"amount": 1},
                scenario_metadata=self.MD,
                thread_id="run-1",
            )
            result = run_async(wrapper(request, mock_execute))
            assert isinstance(result, ToolMessage)
            ids.append(json.loads(result.content)["id"])

        assert ids == ["INV-001", "INV-002", "INV-003"]

    def test_separate_tools_have_independent_counters(self):
        """Different tools registered on the same registry count separately."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        md = {
            "mocks": {
                "tool_a": [{"output": {"id": "{{sequence('X')}}"}}],
                "tool_b": [{"output": {"id": "{{sequence('X')}}"}}],
            }
        }
        registry = MockToolsRegistry()
        registry.register_data_driven("tool_a")
        registry.register_data_driven("tool_b")
        wrapper = create_mockable_tool_wrapper(registry)

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        helper = TestCreateMockableToolWrapper()

        def invoke(tool_name: str) -> str:
            request = helper._create_request(
                tool_name=tool_name,
                tool_args={},
                scenario_metadata=md,
                thread_id="run-1",
            )
            result = run_async(wrapper(request, mock_execute))
            return json.loads(result.content)["id"]

        assert invoke("tool_a") == "X-001"
        assert invoke("tool_b") == "X-001"
        assert invoke("tool_a") == "X-002"

    def test_separate_registries_have_independent_counters(self):
        """Same tool name on different registries does not share sequence state."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        md = {"mocks": {"create_invoice": [{"output": {"id": "{{sequence('INV')}}"}}]}}

        registry_one = MockToolsRegistry()
        registry_one.register_data_driven("create_invoice")
        wrapper_one = create_mockable_tool_wrapper(registry_one)

        registry_two = MockToolsRegistry()
        registry_two.register_data_driven("create_invoice")
        wrapper_two = create_mockable_tool_wrapper(registry_two)

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        helper = TestCreateMockableToolWrapper()

        def invoke(registry_wrapper) -> str:
            request = helper._create_request(
                tool_name="create_invoice",
                tool_args={},
                scenario_metadata=md,
                thread_id="run-1",
            )
            result = run_async(registry_wrapper(request, mock_execute))
            return json.loads(result.content)["id"]

        assert invoke(wrapper_one) == "INV-001"
        assert invoke(wrapper_one) == "INV-002"
        assert invoke(wrapper_two) == "INV-001"

    def test_runs_on_shared_registry_count_independently(self):
        """Interleaved runs (different thread_ids) on one registry each start at 001."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register_data_driven("create_invoice")
        wrapper = create_mockable_tool_wrapper(registry)

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        helper = TestCreateMockableToolWrapper()

        def invoke(thread_id: str) -> str:
            request = helper._create_request(
                tool_name="create_invoice",
                tool_args={"amount": 1},
                scenario_metadata=self.MD,
                thread_id=thread_id,
            )
            return json.loads(run_async(wrapper(request, mock_execute)).content)["id"]

        run_a = [invoke("run-a")]
        run_b = [invoke("run-b")]
        run_a.append(invoke("run-a"))
        run_b.append(invoke("run-b"))

        assert run_a == ["INV-001", "INV-002"]
        assert run_b == ["INV-001", "INV-002"]

    def test_concurrent_runs_on_shared_registry_count_independently(self):
        """Runs executing concurrently on one registry do not share counters."""
        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        registry = MockToolsRegistry()
        registry.register_data_driven("create_invoice")
        wrapper = create_mockable_tool_wrapper(registry)

        async def mock_execute(req):
            raise AssertionError("Execute should not be called")

        helper = TestCreateMockableToolWrapper()

        async def one_call(thread_id: str) -> str:
            request = helper._create_request(
                tool_name="create_invoice",
                tool_args={"amount": 1},
                scenario_metadata=self.MD,
                thread_id=thread_id,
            )
            result = await wrapper(request, mock_execute)
            await asyncio.sleep(0)
            return json.loads(result.content)["id"]

        async def run(thread_id: str) -> list[str]:
            return [await one_call(thread_id) for _ in range(2)]

        async def both():
            return await asyncio.gather(run("run-a"), run("run-b"))

        run_a, run_b = run_async(both())
        assert run_a == ["INV-001", "INV-002"]
        assert run_b == ["INV-001", "INV-002"]


class TestDefaultRegistryAndWrapper:
    """Tests for default_registry and mockable_tool_wrapper."""

    def test_default_registry_exists(self):
        """Test that default_registry is available."""
        from stuntdouble import default_registry

        assert default_registry is not None

    def test_mockable_tool_wrapper_exists(self):
        """Test that mockable_tool_wrapper is available."""
        from stuntdouble import mockable_tool_wrapper

        assert mockable_tool_wrapper is not None
        assert callable(mockable_tool_wrapper)

    def test_mockable_tool_wrapper_uses_default_registry(self):
        """Test that mockable_tool_wrapper uses default_registry."""
        from langchain_core.messages import ToolMessage
        from langgraph.prebuilt.tool_node import ToolCallRequest

        from stuntdouble import default_registry, mockable_tool_wrapper

        # Register a mock on default registry
        default_registry.register(
            "default_registry_tool",
            mock_fn=lambda md: lambda: {"from_default": True},
        )

        try:
            tool_call = {"name": "default_registry_tool", "args": {}, "id": "call-1"}
            tool = MagicMock()
            tool.name = "default_registry_tool"
            runtime = create_mock_tool_runtime({"configurable": {"scenario_metadata": {"mode": "mock"}}})
            request = ToolCallRequest(
                tool_call=tool_call,
                tool=tool,
                state={},
                runtime=runtime,
            )

            async def mock_execute(req):
                return ToolMessage(content="real", name="test", tool_call_id="1")

            result = run_async(mockable_tool_wrapper(request, mock_execute))
            assert "from_default" in result.content
        finally:
            # Clean up
            default_registry.unregister("default_registry_tool")


class TestRecorderIdentity:
    """The wrapper records which thread each call came from (#65)."""

    def _graph(self, recorder):
        """A graph that runs the (mocked) ping tool once, sharing one recorder across invocations."""
        from langchain_core.tools import tool
        from langgraph.graph import END, START, MessagesState, StateGraph
        from langgraph.prebuilt import ToolNode

        from stuntdouble import MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        @tool
        def ping(x: str) -> str:
            """Real tool, must not run."""
            raise AssertionError("Real tool should not be called")

        registry = MockToolsRegistry()
        registry.register("ping", mock_fn=lambda md: lambda **kw: f"pong {kw['x']}")
        wrapper = create_mockable_tool_wrapper(registry, recorder=recorder)

        builder = StateGraph(MessagesState)
        builder.add_node("tools", ToolNode([ping], awrap_tool_call=wrapper))
        builder.add_edge(START, "tools")
        builder.add_edge("tools", END)
        return builder.compile()

    def _invoke(self, graph, x, configurable):
        from langchain_core.messages import AIMessage

        model_call = AIMessage(content="", tool_calls=[{"name": "ping", "args": {"x": x}, "id": f"call-{x}"}])
        return graph.ainvoke({"messages": [model_call]}, config={"configurable": configurable})

    def test_concurrent_invocations_with_different_threads_share_one_recorder(self):
        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        graph = self._graph(recorder)

        async def run_both():
            await asyncio.gather(
                self._invoke(graph, "a", {"thread_id": "t1", "scenario_metadata": {"scenario_id": "s1"}}),
                self._invoke(graph, "b", {"thread_id": "t2", "scenario_metadata": {"scenario_id": "s2"}}),
            )

        run_async(run_both())

        assert recorder.call_count() == 2
        t1, t2 = recorder.for_thread("t1"), recorder.for_thread("t2")
        t1.assert_called_once("ping")
        t1.assert_called_with("ping", x="a")
        t1.assert_not_called("other")
        t2.assert_called_once("ping")
        t2.assert_called_with("ping", x="b")
        assert [c.scenario_id for c in t1.calls] == ["s1"]
        assert [c.thread_id for c in recorder.for_scenario("s2").calls] == ["t2"]

    def test_two_invocations_on_one_thread_with_the_same_scenario_are_both_returned(self):
        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        graph = self._graph(recorder)
        configurable = {"thread_id": "t1", "scenario_metadata": {"scenario_id": "s1"}}

        run_async(self._invoke(graph, "first", configurable))
        run_async(self._invoke(graph, "second", configurable))

        assert [c.args for c in recorder.get_calls(thread_id="t1", scenario_id="s1")] == [
            {"x": "first"},
            {"x": "second"},
        ]

    def test_invocation_id_tells_apart_two_invocations_on_one_thread(self):
        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        graph = self._graph(recorder)
        scenario = {"scenario_id": "s1"}

        run_async(
            self._invoke(graph, "first", {"thread_id": "t1", "invocation_id": "i1", "scenario_metadata": scenario})
        )
        run_async(
            self._invoke(graph, "second", {"thread_id": "t1", "invocation_id": "i2", "scenario_metadata": scenario})
        )

        assert recorder.for_thread("t1").call_count("ping") == 2
        first, second = recorder.for_invocation("i1"), recorder.for_invocation("i2")
        first.assert_called_once("ping")
        first.assert_called_with("ping", x="first")
        second.assert_called_once("ping")
        second.assert_called_with("ping", x="second")
        assert [(c.thread_id, c.invocation_id) for c in recorder.calls] == [("t1", "i1"), ("t1", "i2")]

    def test_invocation_id_that_is_not_a_string_is_recorded_as_one(self):
        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        graph = self._graph(recorder)

        run_async(self._invoke(graph, "a", {"invocation_id": 3, "scenario_metadata": {"scenario_id": "s1"}}))

        assert recorder.calls[0].invocation_id == "3"
        assert recorder.calls[0].thread_id is None

    def test_call_without_a_thread_id_is_still_recorded(self):
        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        graph = self._graph(recorder)

        run_async(self._invoke(graph, "a", {"scenario_metadata": {"scenario_id": "s1"}}))

        (call,) = recorder.calls
        assert call.thread_id is None
        assert call.invocation_id is None
        assert call.scenario_id == "s1"
        assert recorder.get_calls(thread_id="t1") == []

    def test_thread_id_that_is_not_a_string_is_recorded_as_one(self):
        from stuntdouble import CallRecorder

        recorder = CallRecorder()
        graph = self._graph(recorder)

        run_async(self._invoke(graph, "a", {"thread_id": 7, "scenario_metadata": {"scenario_id": "s1"}}))

        assert recorder.calls[0].thread_id == "7"

    def test_real_tool_call_without_scenario_metadata_records_the_thread(self):
        from langchain_core.tools import tool
        from langgraph.graph import END, START, MessagesState, StateGraph
        from langgraph.prebuilt import ToolNode

        from stuntdouble import CallRecorder, MockToolsRegistry
        from stuntdouble.wrapper import create_mockable_tool_wrapper

        @tool
        def ping(x: str) -> str:
            """Real tool."""
            return x

        recorder = CallRecorder()
        wrapper = create_mockable_tool_wrapper(MockToolsRegistry(), recorder=recorder)
        builder = StateGraph(MessagesState)
        builder.add_node("tools", ToolNode([ping], awrap_tool_call=wrapper))
        builder.add_edge(START, "tools")
        builder.add_edge("tools", END)

        run_async(self._invoke(builder.compile(), "a", {"thread_id": "t1"}))

        (call,) = recorder.calls
        assert call.was_mocked is False
        assert call.scenario_id is None
        assert call.thread_id == "t1"
