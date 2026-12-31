# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Per-release notes for tagged versions are auto-generated and published on the
[GitHub Releases page](https://github.com/intuit/StuntDouble/releases). This
file records notable unreleased changes and release summaries.

## [Unreleased]

### Added

- **Per-scenario, per-thread and per-invocation call filtering**: `CallRecord`
  records the LangGraph `thread_id` and `configurable["invocation_id"]`,
  `get_calls()` and `call_count()` take `scenario_id`, `thread_id` and
  `invocation_id` filters, and `CallRecorder.for_scenario()` / `for_thread()` /
  `for_invocation()` return a recorder with only those calls, so one recorder
  shared by concurrent runs can be asserted on per run. `CallRecord.to_dict()`
  and `CallRecorder.to_dicts()` export calls as JSON-serializable dicts.

### Fixed

- **Sync graphs now use mocks**: `create_sync_mockable_tool_wrapper(...)` and the
  pre-configured `sync_mockable_tool_wrapper` return a `ToolNode.wrap_tool_call`
  wrapper for `graph.invoke()` and `graph.stream()`, with the same arguments and
  mock support as the async wrapper. Previously `graph.invoke()` ran the real
  tools even when `scenario_metadata` was set and mocks were registered, because
  `ToolNode` only consults `awrap_tool_call` on async runs.

## [2.2.0]

This release brings together the changes since 2.1.2: remote MCP discovery and
local agent mocks, native LangGraph tool responses, configured mock errors,
reproducible outputs, and fixes to factories, matching, and placeholders.

### Upgrade guidance

- Python 3.12 or later remains required; Python 3.14 is now covered by CI.
- Install `stuntdouble[mcp]` for MCP mirroring, including the new Streamable HTTP
  transport and registry catalog importer. Existing stdio and HTTP+SSE defaults
  are unchanged; select `transport="streamable-http"` explicitly for that protocol.
- Broken mock factories now raise `MockFactoryError` instead of being treated as
  missing mocks. The wrapper reports an error ToolMessage, or re-raises in strict
  mode; lenient mode no longer falls through to the real backend for these errors.
- Nested input patterns now use partial matching and interpret operators at every
  depth. Review scenarios that previously relied on literal nested-dictionary
  equality or swallowed factory exceptions.
- Catalog visibility and local mock execution do not establish permission to call
  real gateway tools. Test gateway authorization separately; see the
  [integration scope guide](docs/guides/mcp-gateway-integration-scope.md).

### Added

- **Streamable HTTP mirroring**: select `transport="streamable-http"` with an exact
  MCP endpoint URL and authentication headers. The optional MCP SDK handles JSON/SSE
  responses and sessions; discovery follows pagination. Existing transports retain
  their defaults.
- **Registry catalog discovery**: `ToolMirror.mirror(registry_url=...)` imports stored,
  caller-filtered tool definitions without contacting backend servers. Explicit
  `tool_name_map` mappings resolve multi-server naming collisions. Catalog entries
  with empty input schemas are rejected before registration, with guidance to use
  direct MCP discovery or a registry release that preserves stored schemas.
- **Mocks that raise**: a data-driven case can set `"error"` instead of `"output"`, either a
  message (raised as the new `MockToolError`) or `{"type", "message"}` naming a supported
  built-in exception. `MockBuilder.raises()` is the fluent equivalent. The wrapper returns
  these as `ToolMessage(status="error")` with the plain message (no `Mock error: ` prefix),
  or re-raises them with `strict_mock_errors=True`. Errors from bugs in mock code keep the
  prefix. A case with both `output` and `error` is rejected.
- **Nested placeholder paths**: `{{input.a.b.c}}` and `{{config.a.b.c}}` read nested
  values, with integer segments indexing lists (`{{input.items.0.sku}}`). A missing
  segment falls back to `| default(...)` or the `<a.b.c>` marker, like a missing field.
- **Reproducible outputs**: `scenario_metadata["stuntdouble"]` accepts a `base_time` to
  freeze timestamp placeholders and a `seed` for `{{uuid}}` and the `random_*`
  placeholders. Seeded streams are private per tool and run (`thread_id`, optionally
  narrowed by `invocation_id`), and `reset_run_state()` replays them. Also adds
  `{{now_utc}}`, and `base_time=` and `rng=` on `resolve_output`.

- **`ToolMessage` and `Command` from mocks**: mocks can return a `ToolMessage` or
  `Command` directly instead of having it stringified. A returned `ToolMessage`, or one
  in a returned `Command`'s update, gets a missing `tool_call_id` or `name` filled in. A
  `(content, artifact)` tuple builds a `ToolMessage` with an
  artifact for tools declared with `response_format="content_and_artifact"`, keeping a
  list of content blocks as the content.

### Fixed

- **Version reporting**: `stuntdouble.__version__` and the documentation version
  are derived from installed package metadata instead of stale hardcoded values.
- **Structured LLM responses**: MCP mock generation joins text content blocks
  before parsing JSON, supporting LangChain responses with structured content.
- **Failed Streamable HTTP imports** roll back the batch's registrations in both
  the local and LangGraph registries, allowing a clean retry without removing
  unrelated mocks. Catalog imports use the same rollback path.
- **Legacy mirror persistence paths** are retained when loading metadata, so
  updates, unregister, and server-scoped clear operate on the original files.
  Removed tools no longer reappear after reloading names containing spaces or `%`.
- **Streamable HTTP request failures**: HTTP errors after initialization now reach
  the caller promptly with a sanitized status, instead of waiting for a request
  timeout and reporting the actual error only during session cleanup.
- Mirrored tool definitions retain descriptions, raw input schemas and source metadata
  through persistence and `to_langchain_tools()`. The latter advertises the original
  JSON Schema instead of reconstructing empty arguments; raw schemas do not add
  runtime argument validation.
- **Signature validation of async mock factories**: `register(..., tool=)` and
  `create_mockable_tool_wrapper(tools=...)` no longer reject a valid async factory or
  leave its coroutine unawaited. The wrapper checks the mock it resolved instead of
  calling the factory again, and an async factory registered with `tool=` is checked
  when `resolve()` is awaited. `validate_mock_callable()` checks an awaited mock directly.
- **Oversized list indices in placeholders**: a numeric path segment longer than
  Python's integer-string conversion limit now falls back to `| default(...)` or the
  `<a.b.c>` marker instead of raising `ValueError`.
- **Multiple placeholders in one string** now interpolate independently, so
  values such as `{{input.a}}-{{input.b}}` resolve correctly instead of being
  treated as one unknown placeholder expression.
- **Operators inside nested patterns**: `InputMatcher` now recurses into nested dict
  patterns, so operators (`$regex`, `$gt`, `$in`, `$exists`, ...) work at any depth,
  e.g. `{"filter": {"amount": {"$gt": 100}}}`. Previously a nested operator dict was
  compared as a literal value and never matched. Nested matching is partial, like the
  top level: extra keys in the actual value are ignored.
- **Signature validation and `**kwargs` mocks**: mocks that take `**kwargs` (what
  `register_data_driven` and `MockBuilder.returns()/returns_fn()` build) no longer
  fail `validate_signatures=True` with "Missing parameters"; extra required
  parameters on such a mock are still reported.
- **`{{input.x}}` / `{{config.x}}` resolving to `None`**: a reference whose value
  is `None`, and `| default(null)` / `| default(none)`, now resolve to `None` instead
  of being left as the literal placeholder with an "Unknown placeholder" warning.
- **Mock factory errors** are no longer swallowed: `MockToolsRegistry.resolve()` raises
  the new `MockFactoryError` (chained from the original exception) instead of returning
  `None`, which made a broken mock surface as `MissingMockError: No mock registered`.
  The wrapper returns `ToolMessage(status="error")` for it, or re-raises with
  `strict_mock_errors=True`, and records the error on the `CallRecorder`. In
  lenient mode a broken factory therefore no longer falls back to the real tool.
- **Async mock factories and `MockFactoryError`**: awaiting an async mock factory in the
  tool wrapper now catches exceptions and wraps them in `MockFactoryError`, matching sync
  factories (#79).
- **Arity detection in mock factories**: `MockToolsRegistry.resolve()` and
  `validate_mock_signature` now evaluate `sig.bind()` before invoking the factory.
  Internal `TypeError` exceptions raised inside 2-argument factory functions are
  preserved rather than triggering a fallback to 1-argument invocation (#79).
- **`{{sequence('X')}}` in data-driven mocks**: counters now persist across calls of
  the same resolved data-driven mock callable (e.g. when calling the factory's result
  directly), instead of restarting at `001` on every call. Through the tool wrapper
  each call still resolves a fresh callable, so the ids restart there (see #56).
- **stdio transport hangs**: the MCP client now drains the subprocess `stderr`
  pipe on a background thread, so a server that logs verbosely can no longer
  deadlock the client by filling the OS pipe buffer.
- **stdio read timeout**: JSON-RPC responses are now read with a configurable
  `read_timeout` (default 30s) via `MCPServerConfig`, so an unresponsive server
  no longer blocks `list_tools`/`call_tool` indefinitely.
- **`MockBuilder.returns_fn()`** now honors `.when(**conditions)` input matching
  (raising `InputNotMatchedError` on a non-matching call) and `.echoes_input(...)`,
  matching `.returns()`. Previously both were silently ignored.
- **Documentation**: corrected the module-structure map and dependency "used by"
  paths (there is no `stuntdouble/langgraph/` or top-level `mcp/` package — the
  layout is flat with MCP under `mirroring/`), fixed overstated Python-version
  support (3.12–3.13), replaced a fabricated dev-dependency block, and fixed a
  `NameError` in a context-aware-mocks example.

### Changed

- Python 3.14 is now tested in CI (unit and e2e matrices) and listed in the
  package classifiers.
- CI now enforces `mypy` type checking and `ruff format --check` in addition to
  `ruff check`; the source tree is fully type-clean under mypy.
- Refreshed `uv.lock` to match the declared `requires-python = ">=3.12"` (it had
  drifted to `>=3.11` and lagged the project version). CI and release now run
  `uv sync --frozen` so the lockfile can no longer silently drift from
  `pyproject.toml`.
- Docs are now built from the `docs` dependency group (`uv sync --group docs`)
  instead of a separate `docs/requirements.txt`, which had drifted to older
  Sphinx/MyST major versions; the redundant `docs/requirements.txt` is removed.

## 0.1.0

Initial public release.

### Features

- Per-invocation tool mocking via `MockToolsRegistry`
- Fluent mock builder API (`registry.mock("tool").returns(...)`)
- Data-driven mock factory with JSON scenario files
- Input matching with operator-based predicates
- Dynamic value resolution with placeholders
- Call recording for test assertions
- Mock signature validation against real tool schemas
- MCP tool mirroring (auto-discover and mock MCP server tools)
- LangGraph ToolNode integration via `create_mockable_tool_wrapper`
