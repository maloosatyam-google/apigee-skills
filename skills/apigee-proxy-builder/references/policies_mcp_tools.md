# MCP / Tools Gateway Policies (ParsePayload and friends)

How to put Apigee in front of **MCP servers** (Model Context Protocol, JSON-RPC 2.0 over
streamable HTTP) so that agents get per-tool authorization, per-tool quota, business-rule
limits and audit logging. The pattern comes from production MCP proxies.

## 0. Root `<APIProxy>` Manifest & Multiple MCP Servers per Hostname

Declare `<ProxyOperationMode>MCP</ProxyOperationMode>` on `<APIProxy>` (`1-18-0-apigee-8+`, Nov 2026): Apigee automatically recognizes the proxy as an MCP proxy regardless of its basepath and formats gateway responses as JSON-RPC 2.0 envelopes.

### Multiple MCP Servers per Hostname (`1-18-0-apigee-13`, Dec 2026 — Apigee X Only)
Apigee X supports **multiple MCP servers on a single hostname** at distinct custom basepaths via dedicated `<ProxyOperationMode>MCP</ProxyOperationMode>` proxies (Apigee hybrid remains single-server at fixed `/mcp`).

For **Apigee-managed MCP data-plane proxies** (OpenAPI-backed MCP servers), the server is declared in **3 parts**:
1. **Manifest (`apiproxy/<name>.xml`):** `<ProxyOperationMode>MCP</ProxyOperationMode>` on `<APIProxy>`.
2. **ProxyEndpoint (`proxies/default.xml`):** unique normalized `<BasePath>` (e.g. `/payments/mcp`) — must start with `/`, cannot contain `?` or `#`, and Apigee normalizes trailing `/` and leading `//`.
3. **TargetEndpoint (`targets/default.xml`):** points to the Apigee MCP data plane using **`https://{ORG}.mcp.apigee.internal{BASEPATH}`** (exact normalized path match with **NO trailing slash**, port omitted or `443`; `mcp.apigee.internal` is accepted but the `{ORG}.` prefix is preferred for trace attribution).

```xml
<!-- apiproxy/payments-mcp.xml -->
<APIProxy revision="1" name="payments-mcp">
  <ProxyOperationMode>MCP</ProxyOperationMode>
  <DisplayName>payments-mcp</DisplayName>
  <BasePaths>/payments/mcp</BasePaths>
  ...
</APIProxy>

<!-- apiproxy/targets/default.xml (Apigee-managed MCP data plane) -->
<TargetEndpoint name="default">
  <HTTPTargetConnection>
    <URL>https://{ORG}.mcp.apigee.internal/payments/mcp</URL>
  </HTTPTargetConnection>
</TargetEndpoint>
```

**Rules, OAuth Discovery & Critical Gotchas for Multi-MCP Hostnames:**
- **OpenAPI requirements:** Specs in `apiproxy/resources/oas/` MUST be **OpenAPI 3.0.0–3.0.3 ONLY** (OpenAPI 3.1 and Swagger 2.0 are NOT supported for MCP tool generation). The host in `servers.url` must exactly match an environment group hostname on which the proxy is deployed.
- **Unique tool names per hostname:** Every `operationId` (MCP tool name) must be **unique across ALL MCP servers sharing the same hostname** — cross-proxy collisions fail asynchronously during MCP provisioning.
- **Unique basepath per hostname:** Exactly 1 MCP `<BasePath>` per MCP proxy (+ optional `oauth-prm-endpoint`). Same-environment duplicate basepaths fail at deployment; cross-environment MCP duplicates fail asynchronously during provisioning; MCP vs non-MCP cross-env collisions resolve first-claim-wins.
- **OAuth discovery (`oauth-prm-endpoint`):** MCP clients fetch `https://{HOSTNAME}/.well-known/oauth-protected-resource{BASEPATH}` via the `oauth-prm-endpoint` Proxy/Target endpoints (Apigee merges OAuth 2.0 / OIDC security schemes across every MCP server on the hostname). With upcoming **Auth Manager** (`AuthMediation` `<ProtectedResourceMetadata enabled="true">`), Apigee serves discovery metadata at `{BASEPATH}/.well-known/oauth-protected-resource`.
- **CRITICAL deployment timing gotcha (1–2 min 404 after `READY`):** For custom basepaths (anything other than `/mcp`), Apigee deployment reports **`READY` BEFORE MCP provisioning completes** — requests return **HTTP 404 for 1–2 minutes after `READY`**. Always poll `tools/list` until HTTP 200 before routing traffic or running automated tests.

## 1. ParsePayload (`PP-`)

```xml
<ParsePayload async="false" continueOnError="false" enabled="true" name="PP-MCP">
  <DisplayName>PP-MCP</DisplayName>
  <Source>request</Source>
  <PayloadType>JSON-RPC-2.0</PayloadType>
  <Protocol>MCP</Protocol>
</ParsePayload>
```

Variables it sets (prefix `parsepayload.{policyName}.`):

| Variable | Example |
|---|---|
| `operation` | `tools/call/get_weather`, `tools/list` |
| `json-rpc.request.method` | `tools/call`, `tools/list`, `initialize`, `ping`, `server/discover`, `notifications/initialized`, `notifications/roots/list_changed` |
| `json-rpc.request.id` | `req_001` |
| `json-rpc.request.params.name` | `get_weather` |
| `json-rpc.request.params.arguments.{arg}` | `San Francisco, CA` |

`operation` is what **API product `payloadOperationGroup`** matches on. This means
VerifyAPIKey (and Quota with `UseQuotaConfigInAPIProduct`) authorizes **per tool**, not per path.
As of `1-18-0-apigee-11` (Dec 2026), `ParsePayload` with `Protocol=MCP` accepts `server/discover` and `notifications/roots/list_changed` in PreFlow without rejecting them.
ParsePayload is an Extensible policy. Avoid combining it with request streaming.

## 2. API product: per-tool entitlement and quota

```json
{
  "name": "Banking Tools MCP - Support and Sales",
  "approvalType": "auto",
  "environments": ["prod"],
  "attributes": [{ "name": "access", "value": "private" }],
  "payloadOperationGroup": {
    "operationConfigs": [
      { "apiSource": "banking-mcp",
        "operations": [ { "operation": "tools/list" } ],
        "quota": { "limit": "30", "interval": "1", "timeUnit": "minute" } },
      { "apiSource": "banking-mcp",
        "operations": [ { "operation": "tools/call/searchCustomers" } ],
        "quota": { "limit": "20", "interval": "1", "timeUnit": "minute" } },
      { "apiSource": "banking-mcp",
        "operations": [ { "operation": "tools/call/reverseFee" } ],
        "quota": { "limit": "5", "interval": "1", "timeUnit": "minute" } }
    ]
  }
}
```

A tool that is **not listed** is rejected by VerifyAPIKey for keys on that product. Persona
products (support, operations, admin, insights) are therefore just different lists of tools.

```xml
<Quota continueOnError="false" enabled="true" name="Q-Limit">
  <UseQuotaConfigInAPIProduct stepName="VA-VerifyAPIKey">
    <DefaultConfig><Allow>10</Allow><Interval>1</Interval><TimeUnit>minute</TimeUnit></DefaultConfig>
  </UseQuotaConfigInAPIProduct>
  <Distributed>true</Distributed>
  <Synchronous>true</Synchronous>
</Quota>
```

- **Combining MCP with REST / LLM on one API Product (`1-18-0-apigee-4`+, Aug 2026):** A single API Product can combine `payloadOperationGroup` (MCP JSON-RPC operations) with a REST `operationGroup` or `llmOperationGroup` without rejecting REST/LLM traffic with `401`.
- **API hub MCP observability & governance (`2026`):** API hub's **Tool performance** dashboard reports MCP tool traffic, throughput, payload sizes, and latency by MCP server, deployment, and tool name; register MCP proxies in API hub with the `service_type` system attribute (`Code`, `Model`, `Agent`, or `Skill`).
- **OpenAPI tool argument placement (Apigee X, Oct 2026):** `in: header` parameters are sent as request headers (exact parameter name), `in: cookie` parameters are sent in the `Cookie` header (`name=value; ...`), and `in: query`/`in: path` remain in query/path. All parameters stay in the tool's `inputSchema` and values are RFC 3986 percent-encoded. **Cookie caveat:** supplying any `in: cookie` argument replaces the entire backend `Cookie` header with only the declared cookies (declare all required cookies as `in: cookie`). Redeploy existing MCP proxies to adopt this routing.
- **Expanded MCP tool capacity (Apigee X, Dec 2026):** The previous fixed 1,000-tool per-org limit is removed; capacity is size-bounded by OpenAPI spec file size, MCP proxy bundle size, and `tools/list` response size per hostname.

## 3. Reference ProxyEndpoint

```xml
<ProxyEndpoint name="default">
  <HTTPProxyConnection><BasePath>/banking/mcp</BasePath></HTTPProxyConnection>
  <PreFlow name="PreFlow">
    <Request>
      <Step><Name>CORS-Allow</Name></Step>
      <Step><Name>PP-MCP</Name><Condition>request.verb != "OPTIONS"</Condition></Step>
      <!-- 1. Method allowlist: anything else never reaches the backend -->
      <Step>
        <Name>RF-MethodNotAllowed</Name>
        <Condition>request.verb != "OPTIONS" and not (parsepayload.PP-MCP.json-rpc.request.method = "tools/list"
          or parsepayload.PP-MCP.json-rpc.request.method = "tools/call"
          or parsepayload.PP-MCP.json-rpc.request.method = "initialize"
          or parsepayload.PP-MCP.json-rpc.request.method = "ping"
          or parsepayload.PP-MCP.json-rpc.request.method = "server/discover"
          or parsepayload.PP-MCP.json-rpc.request.method StartsWith "notifications/")</Condition>
      </Step>
      <!-- 2. Key + quota only on tools/*: the MCP handshake stays keyless, otherwise clients break -->
      <Step><Name>VA-VerifyAPIKey</Name>
        <Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/list" or parsepayload.PP-MCP.json-rpc.request.method = "tools/call"</Condition></Step>
      <Step><Name>Q-Limit</Name>
        <Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/list" or parsepayload.PP-MCP.json-rpc.request.method = "tools/call"</Condition></Step>
      <!-- 3. Business-rule limit on tool arguments -->
      <Step><Name>EV-ToolCall</Name><Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/call"</Condition></Step>
      <Step><Name>EV-RpcIdNumber</Name><Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/call"</Condition></Step>
      <Step>
        <Name>RF-LimitNumericId</Name>
        <Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/call" and mcp.tool = "reverseFee"
          and mcp.amount GreaterThan 50
          and verifyapikey.VA-VerifyAPIKey.apiproduct.name = "Banking Tools MCP - Support and Sales"
          and (mcpn.id != null and not (mcp.rpcId JavaRegex "^-?[0-9]+$"))</Condition>
      </Step>
      <Step>
        <Name>RF-LimitStringId</Name>
        <Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/call" and mcp.tool = "reverseFee"
          and mcp.amount GreaterThan 50
          and verifyapikey.VA-VerifyAPIKey.apiproduct.name = "Banking Tools MCP - Support and Sales"
          and not (mcpn.id != null and not (mcp.rpcId JavaRegex "^-?[0-9]+$"))</Condition>
      </Step>
      <!-- 4. Never forward client credentials -->
      <Step><Name>AM-RemoveAuthorization</Name>
        <Condition>parsepayload.PP-MCP.json-rpc.request.method = "tools/list" or parsepayload.PP-MCP.json-rpc.request.method = "tools/call"</Condition></Step>
    </Request>
    <Response/>
  </PreFlow>
  <PostClientFlow><Response><Step><Name>ML-CloudLogging</Name></Step></Response></PostClientFlow>
  <RouteRule name="default"><TargetEndpoint>default</TargetEndpoint></RouteRule>
</ProxyEndpoint>
```

Target (Cloud Run MCP server, authenticated with the Apigee service account):
```xml
<TargetEndpoint name="default">
  <HTTPTargetConnection>
    <URL>https://{SERVICE}-{HASH}.{REGION}.run.app/banking/mcp</URL>
    <Authentication><GoogleIDToken><Audience>https://{SERVICE}-{HASH}.{REGION}.run.app</Audience></GoogleIDToken></Authentication>
  </HTTPTargetConnection>
</TargetEndpoint>
```

## 4. Supporting policies

```xml
<!-- Read tool name, typed argument and the JSON-RPC id -->
<ExtractVariables continueOnError="false" enabled="true" name="EV-ToolCall">
  <Source clearPayload="false">request</Source>
  <VariablePrefix>mcp</VariablePrefix>
  <JSONPayload>
    <Variable name="tool"><JSONPath>$.params.name</JSONPath></Variable>
    <Variable name="amount" type="double"><JSONPath>$.params.arguments.amount</JSONPath></Variable>
    <Variable name="amountText"><JSONPath>$.params.arguments.amount</JSONPath></Variable>
    <Variable name="rpcId"><JSONPath>$.id</JSONPath></Variable>
  </JSONPayload>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</ExtractVariables>

<!-- Resolves only when id is numeric: lets the fault echo the id with its original JSON type -->
<ExtractVariables continueOnError="true" enabled="true" name="EV-RpcIdNumber">
  <Source clearPayload="false">request</Source>
  <VariablePrefix>mcpn</VariablePrefix>
  <JSONPayload><Variable name="id" type="long"><JSONPath>$.id</JSONPath></Variable></JSONPayload>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</ExtractVariables>
```

**Business-limit refusal as an MCP tool error.** The agent sees the reason and can escalate,
for example by opening an approval ticket. Use `variablePrefix="@"`/`variableSuffix="#"` so JSON
braces do not need escaping. Use two variants: one echoes a **numeric** id unquoted, the other
echoes a **string** id quoted. MCP clients match responses by id **including its type**.
```xml
<RaiseFault continueOnError="false" enabled="true" name="RF-LimitNumericId">
  <FaultResponse>
    <Set>
      <Headers><Header name="x-gateway-limit">FEE_REVERSAL_LIMIT</Header></Headers>
      <StatusCode>403</StatusCode>
      <ReasonPhrase>Forbidden</ReasonPhrase>
      <Payload contentType="application/json" variablePrefix="@" variableSuffix="#">{"jsonrpc":"2.0","id":@mcp.rpcId#,"result":{"isError":true,"content":[{"type":"text","text":"{\"status\": 403, \"error\": \"FEE_REVERSAL_LIMIT\", \"message\": \"Fee reversals over $50 need supervisor approval. Requested $@mcp.amountText#.\", \"limit\": 50, \"requested\": @mcp.amountText#, \"enforcedBy\": \"Apigee\"}"}]}}</Payload>
    </Set>
  </FaultResponse>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</RaiseFault>
<!-- RF-LimitStringId: identical except  "id":"@mcp.rpcId#"  -->

<RaiseFault continueOnError="false" enabled="true" name="RF-MethodNotAllowed">
  <FaultResponse><Set>
    <StatusCode>400</StatusCode><ReasonPhrase>Bad Request</ReasonPhrase>
    <Payload contentType="application/json">{"jsonrpc":"2.0","id":null,"error":{"code":-32601,"message":"Method not allowed by gateway"}}</Payload>
  </Set></FaultResponse>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</RaiseFault>
```

> [!NOTE]
> Apigee strips `x-apigee-*` response headers. Use your own prefix (for example `x-gateway-limit`) for
> markers that tests and traces depend on.

**Limit that depends on the caller's products (REST backend behind an MCP server).** When an
Apigee-hosted MCP server forwards the caller's `x-apikey` to a REST proxy, `AccessEntity` can
look up which products that key holds. A KVM-configured rule then applies only to governed
products, and fails closed if the key cannot be resolved:
```xml
<AccessEntity continueOnError="true" enabled="true" name="AE-CallerKey">
  <EntityType value="app"/>
  <EntityIdentifier ref="request.header.x-apikey" type="consumerkey"/>
</AccessEntity>
```
The app XML is available in `AccessEntity.AE-CallerKey`. Inspect only the `<Credential>` block whose
`<ConsumerKey>` matches the presented key, so that other keys on the same app do not count.

## 5. Checklist

- [ ] `ParsePayload` before anything that reads `parsepayload.*`
- [ ] Method allowlist (`tools/list`, `tools/call`, `initialize`, `ping`, `notifications/*`)
- [ ] VerifyAPIKey + Quota on `tools/*` only (handshake keyless)
- [ ] Product `payloadOperationGroup` lists `tools/list` + each `tools/call/{name}`
- [ ] Business limits return JSON-RPC `result.isError=true` with the id echoed in its original type
- [ ] Strip `Authorization`, `x-apikey`, `X-Serverless-Authorization`, IAP headers before the target
- [ ] `GoogleIDToken` auth to Cloud Run. MessageLogging in PostClientFlow

See also: [apigee-mcp-gateway skill](../../apigee-mcp-gateway/SKILL.md) | [policies_ai_gateway.md](policies_ai_gateway.md)
