---
name: apigee-mcp-gateway
description: >-
  Design, scaffold, update and operate Apigee X as an enterprise MCP / Tools Gateway for AI agents: MCP
  (Model Context Protocol) servers and the REST tool APIs behind them. Use for per-tool authorization with
  API products (payloadOperationGroup + ParsePayload), per-tool quota, persona-based tool sets, business-rule
  limits on tool arguments returned as MCP tool errors, keyless MCP handshake, JSON-RPC protocol hygiene,
  credential stripping, Cloud Run backends with Google ID tokens, Apigee API hub generated MCP servers, and
  tool-call audit logging. Recommends agent tool guardrails in plain English for users unfamiliar with Apigee terminology.
  Standalone: includes a scaffold that generates the proxy and per-persona API products.
---

# Apigee MCP / Tools Gateway

Agents (ADK, Gemini CLI, Claude, any MCP client) should never hold backend credentials or reach tools
directly. Apigee sits in between and decides, **per tool call**, who may call what, how often, and
with which argument values. Shares the validator/deploy scripts, plain-English policy advisor
([`recommend_policies.py`](../apigee-proxy-builder/scripts/recommend_policies.py)), and the full policy XML reference
([`policies_mcp_tools.md`](../apigee-proxy-builder/references/policies_mcp_tools.md)) with
[`apigee-proxy-builder`](../apigee-proxy-builder/SKILL.md).

```text
Agent ── MCP JSON-RPC (x-apikey) ──▶ Apigee /<domain>/mcp ──▶ MCP server (Cloud Run, GoogleIDToken)
                                         │                         └─▶ REST APIs (optionally via Apigee again)
  ParsePayload → method allowlist → VerifyAPIKey (per-tool product) → Quota (per tool) → arg limits → strip creds
```

## When to use
- "Govern my MCP server", "what protections should I put in front of our AI agent tools?", "only Support agents may call issueRefund", "limit refunds over $50", "per-tool quota"
- Exposing REST APIs as agent tools (MCP over REST) with the same governance
- Debugging MCP clients that hang or reject gateway errors (id type, handshake, method allowlist)

## Step 0: Gather Needs & Recommend Agent Guardrails in Plain English
Most users **do not know Apigee MCP policy names** (`ParsePayload`, `payloadOperationGroup`, `GoogleIDToken`). Ask plain-English questions and present your recommended protections in simple English before scaffolding (`python3 $SK/apigee-proxy-builder/scripts/recommend_policies.py --kind mcp`):

| Plain-English Question / Guardrail | What It Solves for the User | Apigee Behind the Scenes (`scaffold_mcp_proxy.py`) |
|---|---|---|
| **Where does your MCP server run?** (Cloud Run vs HTTPS) | Keeps Cloud Run private — Apigee signs in automatically and strips agent keys so agents can never bypass the gateway | `GoogleIDToken` + `AssignMessage` (`--target`, `--no-id-token` if non-GCP) |
| **Which agent roles need which tools?** | Prevents a read-only/analytics agent from calling write or admin tools | `ParsePayload` + `VerifyAPIKey` + Persona API Products (`--tools ... --persona "Role:t1,t2"`) |
| **Do any tools take dollar/quantity inputs that need a hard cap?** | Blocks risky actions (e.g., refunds above \$50) and returns a structured reason so the agent asks a human for approval | `ExtractVariables` + conditional `RaiseFault` (`--limit "tool:arg:max:Role:CODE:msg"`) |
| **How many calls per minute should an agent be allowed per tool?** | Stops a looping or hallucinating agent from hammering backend systems | Per-tool `Quota` (`--quota 20`) |
| **Smooth MCP client connection** *(included automatically)* | Allows standard MCP startup handshakes (`initialize`, `ping`) while blocking unsupported JSON-RPC methods | Method allowlist + conditional `VerifyAPIKey` on `tools/*` |

Full plain-English guide & glossary: [`plain_english_policy_guide.md`](../apigee-proxy-builder/references/plain_english_policy_guide.md).

## Quick start

```bash
SK=<path-to>/skills
python3 $SK/apigee-mcp-gateway/scripts/scaffold_mcp_proxy.py --out ./orders-mcp \
  --name orders-mcp --basepath /orders/mcp --target https://orders-mcp-xyz.a.run.app/mcp \
  --tools searchOrders,getOrder,issueRefund \
  --persona "Support:searchOrders,getOrder,issueRefund" --persona "Insights:searchOrders" \
  --limit 'issueRefund:amount:50:Support:REFUND_LIMIT:Refunds over $50 need supervisor approval.'
python3 $SK/apigee-proxy-builder/scripts/validate_bundle.py ./orders-mcp --strict
bash    $SK/apigee-proxy-builder/scripts/deploy_bundle.sh ./orders-mcp --org $ORG --env $ENV --sa $RUNTIME_SA
for f in ./orders-mcp/products/*.json; do
  python3 $SK/apigee-proxy-lifecycle/scripts/apigee_ctl.py product-apply "$f" --env $ENV
done
# one app per persona; each app's key carries only that persona's tool product
C="python3 $SK/apigee-proxy-lifecycle/scripts/apigee_ctl.py"
$C app-create support-agent@example.com support-agent --product "Orders Tools MCP - Support" --create-developer
$C app-create insights-agent@example.com insights-agent --product "Orders Tools MCP - Insights" --create-developer
```

Demo calls:
```bash
U=https://$HOST/orders/mcp; H=(-H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream')
curl -s $U "${H[@]}" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"demo","version":"1"}}}'   # keyless handshake OK
curl -s $U "${H[@]}" -H "x-apikey: $INSIGHTS_KEY" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"issueRefund","arguments":{"orderId":"O-1","amount":10}}}'  # 401: tool not in product
curl -s $U "${H[@]}" -H "x-apikey: $SUPPORT_KEY"  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"issueRefund","arguments":{"orderId":"O-1","amount":80}}}'  # 403 isError REFUND_LIMIT
curl -s $U "${H[@]}" -d '{"jsonrpc":"2.0","id":4,"method":"resources/list"}'   # 400 -32601 method not allowed
```

Point an agent at it, for example in Gemini CLI `settings.json`:
`"mcpServers": {"orders": {"httpUrl": "https://HOST/orders/mcp", "headers": {"x-apikey": "$SUPPORT_KEY"}}}`.

## 1. Native MCP proxy mode & per-tool authorization
- Declare **`<ProxyOperationMode>MCP</ProxyOperationMode>`** on `<APIProxy>` (`1-18-0-apigee-8+`, emitted by `scaffold_mcp_proxy.py`): Apigee recognizes the proxy as an MCP proxy regardless of its basepath and formats gateway responses as JSON-RPC 2.0 envelopes. As of `1-18-0-apigee-13` (Dec 2026), Apigee X supports **multiple MCP servers on a single hostname**, each at its own custom basepath via a dedicated `<ProxyOperationMode>MCP</ProxyOperationMode>` proxy (Apigee hybrid remains single-server at `/mcp`).
- `ParsePayload` (`<PayloadType>JSON-RPC-2.0</PayloadType><Protocol>MCP</Protocol>`) sets
  `parsepayload.PP-MCP.operation` = `tools/call/<tool>` or `tools/list`, plus `json-rpc.request.method/id/params.*`. As of `1-18-0-apigee-11`, `ParsePayload` also accepts `server/discover` and `notifications/roots/list_changed`.
- API products use **`payloadOperationGroup`** with operations `tools/list` and `tools/call/<tool>`, each with its own quota.
  VerifyAPIKey then rejects any tool that is not in the caller's product. **Persona = product = tool set**.
- `Quota` with `<UseQuotaConfigInAPIProduct stepName="VA-VerifyAPIKey">` applies the per-tool quota from the product.
- Adding a tool to a persona is a **product change**, not a proxy change: `product-get` → edit → `product-apply`.

## 2. Protocol hygiene
- **Allowlist methods** (`tools/list`, `tools/call`, `initialize`, `ping`, `server/discover`, `notifications/*`). Reject everything else
  with JSON-RPC `-32601` before the backend. Add `resources/*` / `prompts/*` only if the server implements them and
  products cover them.
- **Keep the handshake keyless**: run VerifyAPIKey and Quota only on `tools/*`. Products define only tool operations,
  so verifying `initialize` would break every MCP client.
- Strip `Authorization`, `x-apikey`, `X-Serverless-Authorization` and `X-Goog-IAP-JWT-Assertion` before the target.
  The backend trusts Apigee's **GoogleIDToken** (Cloud Run audience = service URL; grant the runtime SA `roles/run.invoker`).
- MCP clients match responses by `id` **including its JSON type**. Any gateway-generated response must echo
  a numeric id as a number and a string id as a string (two RaiseFault variants, see the scaffold).
- Streamable HTTP may answer with `text/event-stream`; do not add response-body policies that parse JSON on the MCP
  proxy unless you enable streaming handling ([websockets_and_streaming.md](../apigee-proxy-builder/references/websockets_and_streaming.md)).

## 3. Business-rule limits on tool arguments
Extract the arguments with ExtractVariables (`type="double"`), then use a RaiseFault conditioned on
tool + argument + **product name**. Return HTTP 403 with
`{"jsonrpc":"2.0","id":…,"result":{"isError":true,"content":[{"type":"text","text":"{…REFUND_LIMIT…}"}]}}`.
The agent reads the reason and can take the approved path (for example create an approval ticket). It should not
retry or claim success. Mark the refusal with a custom header (`x-gateway-limit`), because Apigee strips `x-apigee-*`.

For limits in a **REST** proxy behind an MCP server that forwards the caller's key, use `AccessEntity`
(app by `consumerkey`) to read the key's products, and keep thresholds in a KVM. Fail closed if the key is unknown.

For **semantic risk & prompt-injection guardrails** on free-text MCP tool arguments (in addition to deterministic numeric/schema limits), Apigee X `1-18-0-apigee-12+` (Preview) offers **`DecisionCallout`** (`<DecisionInputSource name="tool_args">` with `noul` + `score` questions; keep `continueOnError="false"` and `<IgnoreUnresolvedVariables>false</IgnoreUnresolvedVariables>`, see [`policies_ai_gateway.md`](../apigee-proxy-builder/references/policies_ai_gateway.md#9-decisioncallout-ai-decision--preview-1-18-0-apigee-12)).

## 4. Generated & Multiple MCP servers per hostname (Apigee X)
Apigee X can expose OpenAPI-described proxies as MCP servers (tools generated from operations) and, as of `1-18-0-apigee-13` (Dec 2026), supports **multiple MCP servers on a single hostname** at unique custom basepaths (Apigee hybrid remains single-server at `/mcp`). Protect generated servers with the same per-tool `payloadOperationGroup` API products listing `tools/call/<operationId>`. Build the REST proxy itself with [`apigee-proxy-builder`](../apigee-proxy-builder/SKILL.md).

- **3-part declaration (Apigee-managed MCP data plane):** `<ProxyOperationMode>MCP</ProxyOperationMode>` on `<APIProxy>`, unique normalized `<BasePath>` (starts with `/`, no `?`/`#`, no trailing `/`), and `<TargetEndpoint>` URL **`https://{ORG}.mcp.apigee.internal{BASEPATH}`** (exact normalized path match with NO trailing slash).
- **OpenAPI 3.0.0–3.0.3 ONLY:** OpenAPI 3.1 and Swagger 2.0 are **not** supported for MCP tool generation. `servers.url` host must match an environment group hostname, and **`operationId` (tool names) must be unique across ALL MCP servers sharing the same hostname** (conflicts fail asynchronously during MCP provisioning).
- **OAuth discovery:** MCP clients fetch `https://{HOSTNAME}/.well-known/oauth-protected-resource{BASEPATH}` via `oauth-prm-endpoint` (Apigee merges OAuth 2.0 / OIDC schemes across all MCP servers on the hostname); upcoming Auth Manager `AuthMediation` (`<ProtectedResourceMetadata enabled="true">`) also serves OAuth discovery metadata.
- **CRITICAL deployment gotcha (`READY` ≠ provisioned):** For custom basepaths (other than `/mcp`), Apigee reports **`READY` before MCP provisioning completes** — calls return **HTTP 404 for 1–2 minutes after `READY`**. Poll `tools/list` until HTTP 200 before sending traffic or running tests.
- **Tool argument placement (Apigee X):** OpenAPI `in: header` parameters are sent as request headers, `in: cookie` parameters are sent in the `Cookie` header, and `in: query`/`in: path` remain in query/path (all still appear uniformly in the tool's `inputSchema`, percent-encoded per RFC 3986). **Cookie caveat:** supplying any `in: cookie` argument replaces the outgoing `Cookie` header with *only* declared cookie parameters — declare every cookie your backend requires. Redeploy existing MCP proxies to adopt this routing.
- **Expanded tool capacity (Apigee X):** The previous fixed 1,000-tool per-org limit is removed; capacity is now size-bounded by OpenAPI spec file size, MCP proxy bundle size, and `tools/list` response size per hostname.

## 5. Observability
`MessageLogging` in PostClientFlow with `parsepayload.PP-MCP.operation`, app, product, status and fault. Optional
`DataCapture` with `dc_tool_name` for per-tool analytics.

## 6. Updating a deployed MCP proxy
New limit or method: `apigee_ctl.py export orders-mcp --env $ENV --out ./m` → add the policy with
`bundle_edit.py add-policy` / `attach --after VA-VerifyAPIKey` → `validate_bundle.py` → `apigee_ctl.py diff` → `update`.
Re-run the test matrix in [references/mcp_rest_bridge.md](references/mcp_rest_bridge.md) after every deploy.

## Troubleshooting
| Symptom | Likely cause |
|---|---|
| Client hangs after a gateway error | Error `id` type differs from the request (string vs number) |
| Every client fails on connect | VerifyAPIKey runs on `initialize` (must be `tools/*` only) |
| `tools/list` shows tools the persona cannot call | Expected: the MCP server lists all tools; calls are enforced. Filter the list in the server if needed |
| 401 for an allowed tool | Product operation name differs from `tools/call/<exact tool name>` (case-sensitive), or product not in this env |
| 401/403 from Cloud Run | Missing `--sa`, SA lacks `run.invoker`, or audience is not `scheme://host` |
| 404 right after deploy reports `READY` (custom basepath) | Apigee X reports `READY` before custom-basepath MCP provisioning finishes (takes 1–2 min) — poll `tools/list` until 200; also verify target URL matches `https://{ORG}.mcp.apigee.internal{BASEPATH}` with no trailing slash and unique `operationId`s across the hostname |
| Limit never triggers | Argument not numeric in the request (`type="double"` extraction fails) or product name in the condition differs |
