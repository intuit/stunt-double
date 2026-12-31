"""
Mockable tool wrappers for conditional mocking based on scenario_metadata.

Provides create_mockable_tool_wrapper for native ToolNode.awrap_tool_call
(async runs) and create_sync_mockable_tool_wrapper for native ToolNode.wrap_tool_call
(sync runs). Both support sync and async mock factories, as well as sync and
async resolved mock callables.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.tools.base import _format_output
from langgraph.prebuilt.tool_node import (
    AsyncToolCallWrapper,
    ToolCallRequest,
    ToolCallWrapper,
    msg_content_output,
)
from langgraph.types import Command

from stuntdouble.config import get_configurable_context, get_scenario_metadata
from stuntdouble.exceptions import (
    InputNotMatchedError,
    MissingMockError,
    MockFactoryError,
    SignatureMismatchError,
    is_configured_error,
)
from stuntdouble.mock_registry import MockToolsRegistry

if TYPE_CHECKING:
    from stuntdouble.recorder import CallRecorder

logger = logging.getLogger(__name__)


def create_mockable_tool_wrapper(
    registry: MockToolsRegistry,
    *,
    require_mock_when_scenario: bool = True,
    strict_mock_errors: bool = False,
    tools: list[BaseTool] | None = None,
    validate_signatures: bool = True,
    recorder: CallRecorder | None = None,
) -> AsyncToolCallWrapper:
    """
    Create a tool wrapper for conditional mocking based on scenario_metadata.

    The wrapper checks for scenario_metadata in config.configurable and
    conditionally routes tool calls to registered mocks.

    Flow:
    1. Check if scenario_metadata exists in runtime.config.configurable
    2. If no scenario_metadata → execute real tool via execute(request)
    3. If scenario_metadata present:
       a. Try to resolve mock from registry
       b. If tools provided and validate_signatures=True → validate mock signature
       c. If mock exists and valid → await async factory results if needed,
          execute mock, and return ToolMessage
       d. If no mock → raise MissingMockError or fallback to real tool

    Args:
        registry: MockToolsRegistry with registered mock factories. Factories
            may be sync or async, and may return sync or async mock callables.
        require_mock_when_scenario: If True (default), raise MissingMockError
            when scenario_metadata is present but no mock exists for a tool.
            If False, fall back to executing the real tool.
        strict_mock_errors: If True, re-raise exceptions from mock resolution
            (a failing factory, as MockFactoryError) and from mock execution
            instead of catching them and returning ToolMessage(status="error").
            Useful in unit tests where you want fast failure on broken mocks.
            An error the mock is configured to raise (a data-driven "error" case or
            MockBuilder.raises()) is re-raised too; when caught, its ToolMessage
            content is the error message without the "Mock error: " prefix.
            If False (default), both are caught and returned as error
            ToolMessages, which is suitable for evaluation batch runs.
        tools: Optional list of BaseTool instances. If provided with
            validate_signatures=True, the wrapper validates that mock function
            signatures match the original tool signatures at runtime.
        validate_signatures: If True (default) and tools are provided, validates
            mock signatures at runtime. On validation failure, logs an error
            and raises SignatureMismatchError.
        recorder: Optional CallRecorder for recording tool calls. When provided,
            all tool calls (mocked and real) will be recorded for later
            verification in tests.

    Returns:
        Async wrapper function suitable for native ToolNode.awrap_tool_call.
        ToolNode ignores awrap_tool_call on sync runs (graph.invoke() and
        graph.stream()) and executes real tools directly. For sync runs, pass
        create_sync_mockable_tool_wrapper(...) as wrap_tool_call.

    Example:
        >>> from langgraph.prebuilt import ToolNode
        >>> from stuntdouble import (
        ...     MockToolsRegistry,
        ...     create_mockable_tool_wrapper,
        ...     CallRecorder,
        ... )
        >>>
        >>> registry = MockToolsRegistry()
        >>> registry.register(
        ...     "get_weather",
        ...     mock_fn=lambda md: lambda city: {"temp": 72, "city": city}
        ... )
        >>>
        >>> # With recording
        >>> recorder = CallRecorder()
        >>> wrapper = create_mockable_tool_wrapper(registry, recorder=recorder)
        >>> node = ToolNode(tools, awrap_tool_call=wrapper)
        >>>
        >>> # When invoked with scenario_metadata in config, mocks are used
        >>> config = {"configurable": {"scenario_metadata": {"mode": "mock"}}}
        >>> result = await graph.ainvoke(state, config=config)
        >>>
        >>> # Verify calls
        >>> recorder.assert_called("get_weather")

    Strict Mode (require_mock_when_scenario=True):
        In evaluation scenarios, you typically want all tool calls to be mocked.
        Strict mode catches configuration errors by raising MissingMockError
        when a tool is called but no mock is registered.

        >>> wrapper = create_mockable_tool_wrapper(registry, require_mock_when_scenario=True)
        >>> # If "unknown_tool" is called with scenario_metadata -> MissingMockError

    Lenient Mode (require_mock_when_scenario=False):
        Useful during development or hybrid testing where some tools should
        use real implementations even when scenario_metadata is present.

        >>> wrapper = create_mockable_tool_wrapper(registry, require_mock_when_scenario=False)
        >>> # If "unknown_tool" is called with scenario_metadata -> real tool executes

    Signature Validation:
        When tools are provided with validate_signatures=True, the wrapper
        validates mock signatures at runtime to catch configuration errors.

        >>> wrapper = create_mockable_tool_wrapper(
        ...     registry,
        ...     tools=all_tools,
        ...     validate_signatures=True,
        ... )
        >>> # If mock signature doesn't match tool -> logs error, raises SignatureMismatchError
    """
    # Build tools lookup map for runtime signature validation
    tools_by_name: dict[str, BaseTool] = {}
    if tools is not None:
        tools_by_name = {t.name: t for t in tools}

    async def mockable_tool_wrapper(
        request: ToolCallRequest,
        execute: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        """
        Wrapper that conditionally mocks tools based on scenario_metadata in config.

        Args:
            request: Native ToolCallRequest with tool call context
            execute: Callback to execute the real tool

        Returns:
            ToolMessage or Command from mock or real tool execution

        Raises:
            MissingMockError: If require_mock_when_scenario=True and no mock found
        """
        # Extract fields from native ToolCallRequest
        tool_call = request.tool_call
        tool_name = tool_call["name"]
        tool_args = tool_call.get("args", {})
        tool_call_id = tool_call["id"]
        scenario_metadata = get_scenario_metadata(request)
        scenario_id = scenario_metadata.get("scenario_id", "unknown") if scenario_metadata else None
        thread_id = _get_configurable_id(request, "thread_id")
        invocation_id = _get_configurable_id(request, "invocation_id")

        # Helper to record calls - wrapped in try-except to never mask original errors
        def _record_call(
            result: Any = None,
            error: Exception | None = None,
            was_mocked: bool = False,
            start_time: float | None = None,
        ) -> None:
            if recorder is not None:
                try:
                    duration_ms = (time.time() - start_time) * 1000 if start_time is not None else 0.0
                    recorder.record(
                        tool_name=tool_name,
                        args=tool_args,
                        result=result,
                        error=error,
                        duration_ms=duration_ms,
                        was_mocked=was_mocked,
                        scenario_id=scenario_id,
                        thread_id=thread_id,
                        invocation_id=invocation_id,
                    )
                except Exception as recording_error:
                    # Log but don't raise - recording should never interfere
                    # with actual tool execution or error propagation
                    logger.warning(f"Failed to record call for '{tool_name}': {recording_error}")

        # No scenario_metadata → use real tool
        if not scenario_metadata:
            logger.debug(f"No scenario_metadata, executing real tool '{tool_name}'")
            start_time = time.time()
            try:
                result = await execute(request)
                _record_call(result=result, was_mocked=False, start_time=start_time)
                return result
            except Exception as e:
                _record_call(error=e, was_mocked=False, start_time=start_time)
                raise

        # Extract config for passing to mock factories (enables context-aware mocks)
        # Cast RunnableConfig (TypedDict) to plain dict for registry API compatibility
        config: dict[str, Any] | None = cast(dict[str, Any], request.runtime.config) if request.runtime else None

        # Try to resolve mock from registry. A factory that raises is a broken
        # mock, not a missing one: handle it like a mock that failed to run.
        try:
            mock_callable = registry.resolve(tool_name, scenario_metadata, config)
            if inspect.isawaitable(mock_callable):
                try:
                    mock_callable = await cast(Awaitable[Callable[..., Any]], mock_callable)
                except SignatureMismatchError:
                    # From the check of an async factory registered with tool=
                    raise
                except Exception as e:
                    raise MockFactoryError(tool_name, e) from e
        except MockFactoryError as e:
            _record_call(error=e, was_mocked=True, start_time=time.time())
            if strict_mock_errors:
                raise
            logger.exception(f"Mock factory for tool '{tool_name}' failed (scenario: {scenario_id}): {e}")
            return ToolMessage(
                content=f"Mock error: {str(e)}",
                name=tool_name,
                tool_call_id=tool_call_id,
                status="error",
            )
        no_match_reason: str | None = None

        if mock_callable is not None:
            # Runtime signature validation if tools are provided. Check the mock resolved above
            # rather than calling the factory again: an async factory's mock is only known once awaited.
            if validate_signatures and tool_name in tools_by_name:
                from stuntdouble.validation import validate_mock_callable

                is_valid, error_msg = validate_mock_callable(tools_by_name[tool_name], mock_callable)
                if not is_valid:
                    logger.error(f"Mock signature mismatch for '{tool_name}': {error_msg}")
                    raise SignatureMismatchError(
                        tool_name=tool_name,
                        expected=f"tool '{tool_name}' parameters",
                        actual=error_msg or "unknown mismatch",
                    )

            logger.info(f"Using mock for tool '{tool_name}' (scenario: {scenario_id})")

            start_time = time.time()
            try:
                mock_result = mock_callable(**tool_args)

                if inspect.isawaitable(mock_result):
                    mock_result = await mock_result

                tool_response = _build_tool_response(mock_result, tool_name, tool_call_id, request.tool)

                _record_call(result=mock_result, was_mocked=True, start_time=start_time)
                return tool_response

            except InputNotMatchedError as e:
                no_match_reason = str(e)
                logger.info(f"Mock conditions not met for '{tool_name}' (scenario: {scenario_id}): {e}")
                _record_call(error=e, was_mocked=True, start_time=start_time)
                # Fall through to "no mock" handling below

            except Exception as e:
                if strict_mock_errors:
                    _record_call(error=e, was_mocked=True, start_time=start_time)
                    raise
                _record_call(error=e, was_mocked=True, start_time=start_time)
                if is_configured_error(e):
                    # The mock simulates the tool failing: show the agent the tool's message.
                    logger.info(f"Mock for tool '{tool_name}' raised its configured {type(e).__name__}: {e}")
                    return ToolMessage(
                        content=str(e),
                        name=tool_name,
                        tool_call_id=tool_call_id,
                        status="error",
                    )
                logger.exception(f"Error in mock for tool '{tool_name}' (scenario: {scenario_id}): {e}")
                return ToolMessage(
                    content=f"Mock error: {str(e)}",
                    name=tool_name,
                    tool_call_id=tool_call_id,
                    status="error",
                )

        # No mock registered for this tool, or mock conditions not met
        if require_mock_when_scenario:
            if no_match_reason:
                logger.error(f"Mock for tool '{tool_name}' registered but conditions not met (scenario: {scenario_id})")
                raise MissingMockError(
                    tool_name,
                    message=(
                        f"Mock for tool '{tool_name}' is registered but its input conditions "
                        f"were not met: {no_match_reason}. Add a catch-all case or adjust "
                        f"your mock conditions."
                    ),
                )
            logger.error(
                f"No mock registered for tool '{tool_name}' but scenario_metadata present (scenario: {scenario_id})"
            )
            raise MissingMockError(tool_name)
        else:
            logger.warning(
                f"No mock for '{tool_name}' with scenario_metadata present "
                f"(scenario: {scenario_id}), falling back to real tool"
            )
            start_time = time.time()
            try:
                result = await execute(request)
                _record_call(result=result, was_mocked=False, start_time=start_time)
                return result
            except Exception as e:
                _record_call(error=e, was_mocked=False, start_time=start_time)
                raise

    return mockable_tool_wrapper


def create_sync_mockable_tool_wrapper(
    registry: MockToolsRegistry,
    *,
    require_mock_when_scenario: bool = True,
    strict_mock_errors: bool = False,
    tools: list[BaseTool] | None = None,
    validate_signatures: bool = True,
    recorder: CallRecorder | None = None,
) -> ToolCallWrapper:
    """
    Create a synchronous tool wrapper for conditional mocking based on scenario_metadata.

    Use this wrapper as ToolNode's wrap_tool_call parameter so graph.invoke() and
    graph.stream() route tool calls to registered mocks. ToolNode only consults
    awrap_tool_call on async runs, so a ToolNode built with only awrap_tool_call
    executes the real tools on sync runs. To support both sync and async runs,
    pass both wrappers::

        async_wrapper = create_mockable_tool_wrapper(registry)
        sync_wrapper = create_sync_mockable_tool_wrapper(registry)
        node = ToolNode(tools, wrap_tool_call=sync_wrapper, awrap_tool_call=async_wrapper)

    Accepts the same arguments as create_mockable_tool_wrapper and has the same
    behavior, including sync and async mock factories and sync and async mocks.

    Args:
        registry: MockToolsRegistry with registered mock factories. Factories
            may be sync or async, and may return sync or async mock callables.
        require_mock_when_scenario: If True (default), raise MissingMockError
            when scenario_metadata is present but no mock exists for a tool.
            If False, fall back to executing the real tool.
        strict_mock_errors: If True, re-raise exceptions from mock resolution
            and mock execution instead of returning error ToolMessages.
        tools: Optional list of BaseTool instances used for runtime signature
            validation when validate_signatures=True.
        validate_signatures: If True (default) and tools are provided, validate
            mock signatures at runtime.
        recorder: Optional CallRecorder for recording tool calls.

    Returns:
        Sync wrapper function suitable for native ToolNode.wrap_tool_call
    """
    async_wrapper = create_mockable_tool_wrapper(
        registry,
        require_mock_when_scenario=require_mock_when_scenario,
        strict_mock_errors=strict_mock_errors,
        tools=tools,
        validate_signatures=validate_signatures,
        recorder=recorder,
    )

    def sync_mockable_tool_wrapper(
        request: ToolCallRequest,
        execute: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        """Run the mockable wrapper to completion for a sync tool call."""

        async def aexecute(req: ToolCallRequest) -> ToolMessage | Command:
            return execute(req)

        async def call_async() -> ToolMessage | Command:
            return await async_wrapper(request, aexecute)

        return _run_coroutine_sync(call_async())

    return sync_mockable_tool_wrapper


def _run_coroutine_sync(coro: Coroutine[Any, Any, ToolMessage | Command]) -> ToolMessage | Command:
    """Run a coroutine from sync code, including when the current thread has a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    context = copy_context()

    def run_in_thread() -> ToolMessage | Command:
        return context.run(asyncio.run, coro)

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(run_in_thread).result()


def _get_configurable_id(request: ToolCallRequest, key: str) -> str | None:
    """Return configurable[key] from the run config as a string, or None if it was not set.

    Used for "thread_id" (set by LangGraph callers that use a checkpointer) and
    "invocation_id" (set by callers who need to tell invocations on one thread apart).
    """
    config = request.runtime.config if request.runtime else None
    value = get_configurable_context(cast("dict[str, Any] | None", config)).get(key)
    return None if value is None else str(value)


def _build_tool_response(result: Any, tool_name: str, tool_call_id: str | None, tool: Any) -> ToolMessage | Command:
    """
    Convert a mock's return value into what the real tool path would return.

    ToolMessage and Command results pass through. A (content, artifact) tuple becomes a
    ToolMessage with an artifact when the tool declares response_format="content_and_artifact";
    its content is kept as is when it is a list of content blocks, as the real tool keeps it.
    Anything else is formatted as the content of a successful ToolMessage.

    Args:
        result: Raw result from mock function
        tool_name: Name of the tool being mocked
        tool_call_id: ID of the current tool call
        tool: The tool being mocked, if known

    Returns:
        ToolMessage or Command to return from the wrapper
    """
    if isinstance(result, Command):
        return _fill_command_messages(result, tool_name, tool_call_id)
    if isinstance(result, ToolMessage):
        return _fill_tool_message(result, tool_name, tool_call_id)

    artifact = None
    content: str | list[Any]
    is_pair = isinstance(result, tuple) and len(result) == 2
    if is_pair and getattr(tool, "response_format", None) == "content_and_artifact":
        result, artifact = result
        # A real tool's content goes through LangChain's output formatting and then ToolNode's
        # normalization; ToolNode does neither for a wrapper's result. The formatting differs by
        # langchain-core version (newer ones turn a tuple of content blocks into a list), so use
        # the installed one rather than a copy of it.
        formatted = _format_output(result, artifact, tool_call_id or "", tool_name, "success")
        if isinstance(formatted, ToolMessage):
            result = formatted.content
        content = cast("str | list[Any]", msg_content_output(result))
    else:
        content = _format_mock_result(result)

    return ToolMessage(
        content=content,
        name=tool_name,
        tool_call_id=tool_call_id,
        artifact=artifact,
        status="success",
    )


def _fill_tool_message(message: ToolMessage, tool_name: str, tool_call_id: str | None) -> ToolMessage:
    """Return a copy of message with a missing name or tool_call_id filled in.

    A copy, because a mock may hand back the same message on every call.
    """
    update: dict[str, str | None] = {}
    if not message.name:
        update["name"] = tool_name
    if not message.tool_call_id and tool_call_id:
        update["tool_call_id"] = tool_call_id
    return message.model_copy(update=update)


def _fill_command_messages(command: Command, tool_name: str, tool_call_id: str | None) -> Command:
    """Fill in missing fields on the ToolMessages inside a Command's update.

    Mocks only receive the tool's arguments, so they can't know the tool_call_id that a real
    tool gets through InjectedToolCallId. ToolNode doesn't validate a wrapper's result, so an
    unmatched ToolMessage would otherwise go unnoticed until the next model call.
    """

    def fill(messages: Any) -> Any:
        if isinstance(messages, ToolMessage):
            return _fill_tool_message(messages, tool_name, tool_call_id)
        if isinstance(messages, list):
            return [
                _fill_tool_message(m, tool_name, tool_call_id) if isinstance(m, ToolMessage) else m for m in messages
            ]
        return messages

    update = command.update
    if isinstance(update, dict) and "messages" in update:
        return replace(command, update={**update, "messages": fill(update["messages"])})
    if isinstance(update, list):
        return replace(command, update=fill(update))
    return command


def _format_mock_result(result: Any) -> str:
    """
    Format mock result as ToolMessage content.

    Args:
        result: Raw result from mock function

    Returns:
        String content suitable for ToolMessage
    """
    if isinstance(result, str):
        return result
    elif isinstance(result, dict) or isinstance(result, list):
        try:
            return json.dumps(result, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(result)
    else:
        return str(result)


# ============================================================================
# DEFAULT REGISTRY AND PRE-CONFIGURED WRAPPER
# ============================================================================

# Default registry for simple use cases where a single global registry is sufficient
default_registry = MockToolsRegistry()

# Pre-configured wrapper using the default registry.
# Users can import and use this directly without creating their own registry.
mockable_tool_wrapper = create_mockable_tool_wrapper(default_registry)

# Pre-configured synchronous wrapper using the default registry.
sync_mockable_tool_wrapper = create_sync_mockable_tool_wrapper(default_registry)


__all__ = [
    "create_mockable_tool_wrapper",
    "create_sync_mockable_tool_wrapper",
    "default_registry",
    "mockable_tool_wrapper",
    "sync_mockable_tool_wrapper",
]
