# StuntDouble integration scope

The StuntDouble change supports discovering remote MCP tools and running their
mocks locally. It contains the client transport, catalog importer, schema
preservation, documentation, and tests in this repository.

| Capability | StuntDouble behavior | Gateway prerequisite |
| --- | --- | --- |
| Streamable HTTP discovery | Connect to the exact endpoint with caller-supplied headers, negotiate a session, and read every tool page | A standard Streamable HTTP MCP endpoint; no gateway modification |
| Offline catalog import | Read the existing `GET /api/tool-catalog` endpoint and retain returned input schemas | The endpoint must include complete stored schemas |
| Local mock execution | Customize mirrored tools and run them through the existing LangGraph mock wrapper | No gateway or backend connection during mock execution |

SD uses the gateway's public HTTP interfaces. It does not import gateway modules,
provision gateway services, alter gateway permissions, or implement OAuth login.
Authentication headers remain the caller's responsibility.

## Catalog visibility and invocation permissions

The catalog describes tools the caller may **see**. Importing those definitions or
running their mocks locally does not establish that the caller may invoke the real
tools. Registry 1.39.0 gives read-only admins with `view_all` access to definitions
even when they have no gateway invocation grants. Ordinary callers remain subject
to the registry's server and tool visibility filters.

For a production-like mock inventory, use a dedicated test identity with the
intended server/tool grants and without admin or `view_all` permissions. Use a
fresh `ToolMirror` for each identity. Test permission denials separately through
the gateway, against a synthetic backend whose calls can be counted:

1. Confirm that an allowed identity discovers and calls the synthetic tool.
2. Remove the relevant invocation grant from a separate test identity.
3. Assert a refusal from the gateway and no increase in backend calls. Do not use
   successful local mock execution as the authorization assertion.

The refusal may occur during initialization, discovery, or invocation, depending
on the missing grant. Current gateway authentication refusals use HTTP 403 with
JSON-RPC error `-32003`; virtual-server scope checks can also return a JSON-RPC
`-32603` error. SD reports HTTP failures by status code without exposing response
bodies. Assert the status at the SD boundary, and inspect the gateway's JSON-RPC
response separately when testing a particular gateway permission path.

## Gateway compatibility and ownership

The SD transport uses MCP SDK 1.x. Registry 1.37.0 added SDK 2.x and MCP
2026-07-28 support while retaining the earlier `initialize`/session protocol used
by this client. This does not establish support for a direct backend that accepts
only the newer protocol. See the registry's
[protocol upgrade guide](https://github.com/agentic-community/mcp-gateway-registry/blob/1.39.0/docs/faq/upgrading-to-mcp-2026-07-28.md).

Registry 1.39.0 routes virtual backend connections through its auth-server proxy.
Private synthetic backends must be allowed by that deployment's egress settings
on both the registry and auth server. Configure this in the isolated gateway test
stack; it does not require a change to the SD client.

### Upstream follow-ups

Evaluation against MCP Gateway Registry base revision
`f979d573d2679361972729da2fb8e86a94b02c83` identified the following follow-ups.
The status and ownership of those findings are recorded below. Any gateway
contribution belongs in a separate PR to that repository.

1. **Stored input schemas — fixed upstream.** The registry previously wrote a
   discovered schema under `schema` while catalog readers expected `inputSchema`.
   Upstream commit
   [`55f1423`](https://github.com/agentic-community/mcp-gateway-registry/commit/55f142325ec3fab0e3c62364900cdea9bc034fad)
   fixed the mismatch on November 6, 2026, and the fix is included in 1.39.0.
   Older deployments or incomplete records can still return `input_schema: {}`.
   SD retains its actionable error before registering any mocks; it cannot
   reconstruct absent schema information.
2. **Tool discovery permissions.** The initial evaluation found virtual discovery
   advertising tools whose invocation was denied. Discovery filtering and grant
   enforcement belong to the gateway. Validate those paths for the deployed
   version; the catalog visibility distinction above also applies by design.
3. **Hosted mock backend and deployment.** The optional FastMCP mock backend,
   gateway registration examples, and registry Compose profile are separate
   integration work. They are not dependencies of SD's client transport or local
   mock execution.

The tool discovery permission fix is independent of the stored-schema fix. A
gateway mock-backend proposal should also be reviewed independently from these
gateway bug fixes.

## Validation boundaries

The SD tests exercise real HTTP exchanges and official MCP SDK sessions against a
local protocol fixture. They cover authentication errors, redirects, pagination,
session cleanup, catalog validation, exact input schemas, and local mocked tool
execution. They run without a registry checkout or a gateway patch.

Successful tests against a gateway with local patches demonstrate the combined
system only. They do not establish that every gateway deployment already provides
complete catalog schemas or correct discovery authorization. SD's standalone
validation and the separate upstream changes must be reported independently.
