---
trigger: glob
globs: "**/apiproxy/**,**/sharedflowbundle/**,**/api_product*.json,**/products/*.json"
paths:
  - "**/apiproxy/**"
  - "**/sharedflowbundle/**"
  - "**/api_product*.json"
  - "**/products/*.json"
applyTo: "**/apiproxy/**,**/sharedflowbundle/**,**/api_product*.json,**/products/*.json"
description: "Conventions for creating and modifying Apigee X proxy bundles, shared flows and API products (API, AI Gateway, MCP)."
---

# Apigee X Proxy Development Standards

## 1. Workflow (always)
0. **Plain-English guidance first**: assume users do not know Apigee jargon (`SpikeArrest`, `OASValidation`, `LLMTokenQuota`, `Model Armor`, `ParsePayload`, `TargetServer`, `KVM`). Ask clarifying questions in everyday business language and proactively recommend a plain-English protection plan (**Included Baseline** + **Optional Add-Ons**, with Apigee policy names in parentheses; see `skills/apigee-proxy-builder/references/plain_english_policy_guide.md` and `recommend_policies.py`) before scaffolding or editing.
1. **New proxy**: start from a scaffold (`apigee-proxy-builder`, `apigee-ai-gateway`, `apigee-mcp-gateway` skills), then customise.
2. **Existing proxy**: export the revision deployed in the target environment (`apigee_ctl.py export NAME --env ENV`);
   never edit a stale local copy or assume the latest revision is the deployed one.
3. Run `validate_bundle.py <dir> --strict` after every change; never deploy a failing bundle.
4. Show `apigee_ctl.py diff` before updating a shared or production environment; note the rollback revision.

## 2. Bundle structure
```text
apiproxy/                         sharedflowbundle/
├── <name>.xml   (manifest)       ├── <name>.xml
├── proxies/default.xml           ├── sharedflows/default.xml
├── targets/default.xml           ├── policies/*.xml
├── policies/*.xml                └── resources/<type>/*
└── resources/<jsc|oas|py|xsl|properties>/*
```
Every file in `policies/` is listed in the manifest `<Policies>` and attached by at least one `<Step>`; every
`jsc://`/`oas://`/... resource exists and is listed in `<Resources>`. `bundle_edit.py` keeps these in sync.

## 3. Policy naming: `<PREFIX>-<Purpose>`, file name == `name` attribute
`VA` VerifyAPIKey · `OA` OAuthV2 · `AMED` AuthMediation · `JWT` VerifyJWT/GenerateJWT · `DJWT` DecodeJWT · `SA` SpikeArrest · `Q`/`QC` Quota ·
`AM` AssignMessage · `EV` ExtractVariables · `JS` JavaScript · `PY` PythonScript · `KVM` KeyValueMapOperations ·
`SC` ServiceCallout · `FC` FlowCallout · `RF` RaiseFault · `RC` ResponseCache · `LC`/`PC`/`IC` cache ·
`ML` MessageLogging · `DC` DataCapture · `CORS` · `JTP`/`XTP` threat protection · `OAS` OASValidation ·
`AE` AccessEntity · `AC` AccessControl · `LTQ` LLMTokenQuota · `PTL` PromptTokenLimit ·
`SUP`/`SMR` Model Armor · `DEC` DecisionCallout (AI Decision) · `SCL`/`SCP` semantic cache · `MLC` MonetizationLimitsCheck · `PP` ParsePayload · `TC` TraceCapture

## 4. Flow design
- Security first in the PreFlow (auth → spike arrest → quota → threat protection/validation), then mediation.
- Only the first matching conditional flow runs: specific before generic, catch-all last.
- **One conditional `<Flow>` per distinct route/endpoint**: when exposing multiple paths (for example `/low`, `/medium`, `/high`, or separate REST operations), define a separate `<Flow>` for each route — never collapse multiple routes into one `<Flow>` using `or` / `JavaRegex` alternation (like `^/(low|medium|high)$`) or path-branching `<Step>` conditions inside a single flow. Give each flow its own per-flow steps (such as `LTQ-TokenEnforce`) and order it before generic/catch-all flows.
- Parenthesize composite conditions: `(a) and (b)`. **Never put backslash-escaped quotes `\"` inside `<Condition>` string or `JavaRegex` literals** (Apigee X fails deployment with `expressions.parser.RegexRequired`).
- Set both `target.copy.pathsuffix=false` and `target.copy.queryparams=false` whenever `target.url` is assigned dynamically (prevents client `?api-key=` / `?beta=true` params from leaking upstream).
- MessageLogging in PostClientFlow; one DefaultFaultRule producing `{"error":{"code","status","message","requestId"}}`.

## 5. AI & IDE Gateway conventions
- **Native LLM proxy mode (`1-18-0-apigee-11+` GA)**: declare `<ProxyOperationMode defaultFormat="...">LLM</ProxyOperationMode>` on `<APIProxy>` (`defaultFormat`: `OPENAI_CHAT_COMPLETIONS`, `GEMINI_GENERATE_CONTENT`, `GEMINI_CHAT_COMPLETIONS`, or `ANTHROPIC_MESSAGES`). This activates automatic provider-native formatting for gateway faults/errors, automatic token usage analytics, and `AssignMessage <LLMResponse>` (never inline inside `RaiseFault`; emits `X-Apigee-LLM-Intercept-Reason` and sets `llmresponse.source`/`llmresponse.content`). Always set `defaultFormat` when targeting custom/dynamic URLs or formatting request-path faults (VerifyAPIKey, Quota, SpikeArrest).
- `LLMTokenQuota` as an EnforceOnly (request, cache-miss path, skipping `:countTokens`) / CountOnly (response) pair with identical `Identifier`, `LLMModelSource`, `SharedName`; limits from the product `llmOperationGroup` (Apigee `1-18-0-apigee-8+` also auto-excludes `SemanticCacheLookup` hits from `LLMTokenQuota` and `ai_llm_response_token_count`). `PromptTokenLimit` for surges.
- **API Product rules**: (1) **never use catch-all `/**` in API product resources** (`operationGroup` or `llmOperationGroup`) — always list explicit named paths (e.g. `/v1/chat/completions`, `/v1/models`, `/models/<m>:generateContent`, `/low`, `/medium`, `/high`, `/orders`) and use single-segment `/*` **only** when a path segment is a dynamic ID that changes per request (e.g. `/orders/*`, `/openai/deployments/*/chat/completions`); (2) **`llmOperationGroup` does NOT need a companion `operationGroup`** (nor `/**`) for LLM inference routes — `VerifyAPIKey` authorizes LLM routes directly against `llmOperationGroup`; only add `operationGroup` when the proxy also exposes authenticated non-LLM routes (such as `GET /v1/models` or `POST /v1/messages/count_tokens`), scoped strictly to those named paths with the exact same `apiSource` proxy set (mismatched `apiSource` sets cause HTTP 500 `InvalidAPICallAsNoApiProductMatchFound`); (3) each `llmOperationGroup.operationConfigs[]` entry must contain **exactly 1** item in `llmOperations` (Apigee X rejects multi-entity `llmOperations` with HTTP 400); (4) **respect Apigee X's 18-attribute hard limit per API Product** — consolidate FinOps/regional knobs into a single JSON attribute (`finops.policy`) rather than proliferating flat attributes.
- **Multi-header API key + JWT coexistence**: in `EV-ExtractAPIKey`, extract `Authorization: Bearer {apiKey}` **first**, followed by `api-key`, `x-api-key`, `x-apikey`, and `x-goog-api-key` so explicit key headers override `Authorization` and callers can simultaneously pass a GCP identity JWT in `Authorization` for `DecodeJWT` user attribution. Strip all 5 headers before `<GoogleAccessToken>`.
- **Claude on Vertex**: filter `request.header.anthropic-beta` to Vertex-supported flags (1P-only flags from Claude Code cause Vertex HTTP 400 retry storms), map `-YYYYMMDD` → `@YYYYMMDD` on `flow.target_model` without mutating `flow.quota_model`, and short-circuit unauthenticated `HEAD/GET /api/hello` probes before `VA-VerifyAPIKey`.
- Model Armor via `SanitizeUserPrompt` (after VerifyAPIKey) / `SanitizeModelResponse` (both forward `MA-Client-Correlation-Id` in `1-18-0-apigee-9+`); **`DecisionCallout`** (`1-18-0-apigee-12+`, Preview, Intermediate/Comprehensive Apigee X only, not `<EventFlow>` or hybrid) for calibrated `noul`/`choice`/`score` intent routing, prompt/tool-call guardrails, and quality scoring (always specify `locations/global/models/gemini-decision-2`, keep `continueOnError="false"` & `<IgnoreUnresolvedVariables>false</IgnoreUnresolvedVariables>` on guardrails); semantic cache via `SemanticCacheLookup`/`Populate` (not ResponseCache; `1-18-0-apigee-11+` adds configurable composite `CacheKey` to partition across tenants/users/models and treats missing caches as misses).
- Auto-routing categories and target models (`routing.categories`, `routing.category_descriptions`, `routing.fallback_category`, `routing.model.*`) live in API product attributes, never hardcoded literals in the proxy; support both `/models/auto:*` and OpenAI-style `"model": "auto"` (`/v1/chat/completions`, `/openai/deployments/auto/chat/completions`) via separate conditional `<Flow>`s per route.
- **SSE streaming**: always use separate `-stream-target` `TargetEndpoint`s (`response.streaming.enabled=true`, 300s timeouts; never mix SSE and non-SSE in one `TargetEndpoint`). Force `?alt=sse` on Vertex Gemini `:streamGenerateContent`, `"stream": true` on Claude `:streamRawPredict`, and `"stream_options": {"include_usage": true}` on Vertex OpenAI `/endpoints/openapi/chat/completions`. In `<EventFlow content-type="text/event-stream">` (`<= 4` policies in `<Response>`, only `DataCapture`/`Javascript`/`LLMTokenQuota`/`MessageLogging`/`PublishMessage`/`RaiseFault`/`SanitizeModelResponse`; optional `<KeepAlive interval="N">` and `<ErrorEvent>` in `<Response>` on `1-18-0-apigee-11+`), reset `flow.stream_done = "false"` on line 1 of `<EventFlow>` JS (prevents duplicate firing on `data: [DONE]`), key Gemini completion on `candidates[0].finishReason` (not `candidatesTokenCount`), put `SanitizeModelResponse` (`<ContinuousScan>true</ContinuousScan>`) before `LLMTokenQuota`/`DataCapture`, guard buffered `PostFlow` payload policies + `SemanticCacheLookup` with `flow.is_streaming != "true"`, and log `response.event.stream.state` (`COMPLETE`/`UPSTREAM_ABORT`/`DOWNSTREAM_ABORT`/`TIMEOUT`), `response.event.stream.content.length`, `response.event.processed.count`, and `response.event.stream.keepalive.count` in `PostClientFlow` `MessageLogging`.
- **Sharded KVM 10-parameter cost calculation & regional routing**: never store a large multi-provider catalog in a single KVM entry (Apigee X enforces a **10 KB per-entry KVM limit**). Compile canonical `rate_card.json` via `compile_rate_card.py` into pre-flattened `<2 KB` shards (`rate__defaults`, `provider__<p>`, `model__<m>`) so the 99% hit path runs **one ~250 B `JSON.parse()`** via shared `<IncludeURL>jsc://CostEngine.js</IncludeURL>` (loaded ONLY on response/SSE JS policies, never on request-phase `JS-PrepRateLookup`). Attach `JS-PrepRateLookup` + `KVM-GetModelRates` in **`ProxyEndpoint <PostFlow><Request>`** (after `/auto`, canary, and `/v1/embeddings` resolve the final model & region, yet before `<TargetEndpoint>` so SSE `<EventFlow>` reads the shards without spending a policy slot), and re-run them in `<PostFlow><Response>` when `flow.fallback_used = "true"`. Eliminate full-body `JSON.parse(response.content)` on buffered calls by extracting scalar usage/tier fields (`usageMetadata.trafficType`, `$.service_tier`, `prompt_cache_hit_tokens`, `audio_tokens`, `image_tokens`) in `EV-*` and gating JS body parsing behind fast substring checks (`"AUDIO"`, `"IMAGE"`, `"webSearchQueries"`, `"web_search_call"`, `"billed_units"`). Preserve upstream `X-Vertex-AI-LLM-Request-Type` / `X-Vertex-AI-LLM-Shared-Request-Type` headers and reconcile authoritative response telemetry (`usageMetadata.trafficType`, `$.service_tier`, Azure `x-ms-region`, Anthropic `5m`/`1h` cache writes, Bedrock `global.` `0.9x`, xAI `>=200k`, DeepSeek weekday/weekend UTC windows). Semantic-cache hits and `finops.policy.billingMode = "ptu"` cost exact `$0` (`0` micros; PTU preserves `flow.list_cost_usd` for ROI); missing shards leave cost unset (`unavailable: ...`).
- **External non-Vertex providers & resilience**: store direct provider API keys (OpenAI, Anthropic 1P, Mistral, DeepSeek, Azure) exclusively in an encrypted environment KVM read into `private.*` variables, use separate buffered + `-stream-target` `TargetEndpoint`s per provider, implement automatic `429`/`5xx` failover via TargetEndpoint `<FaultRules>` + `ServiceCallout` (literal `https://` protocol), and keep `/v1/embeddings` and `/v1/responses` in dedicated per-route conditional `<Flow>`s.
- Telemetry headers `x-gateway-*` (Apigee strips `x-apigee-*`).

## 6. MCP / Tools Gateway conventions
- Declare `<ProxyOperationMode>MCP</ProxyOperationMode>` on `<APIProxy>` (`1-18-0-apigee-8+`: recognized as an MCP proxy regardless of basepath and formats responses as JSON-RPC 2.0 envelopes; `1-18-0-apigee-13+` supports **multiple MCP servers per hostname** on Apigee X at unique normalized `<BasePath>`s with Apigee-managed target URL `https://{ORG}.mcp.apigee.internal{BASEPATH}` (no trailing slash), OpenAPI **3.0.0–3.0.3 only**, unique `operationId` across all MCP servers on the hostname, OAuth discovery at `/.well-known/oauth-protected-resource{BASEPATH}`, and a **1–2 min HTTP 404 window after `READY`** while custom-basepath MCP provisioning finishes — poll `tools/list` until 200).
- `ParsePayload` first (`Protocol=MCP` accepts `server/discover` and `notifications/roots/list_changed` in `1-18-0-apigee-11+`), a JSON-RPC method allowlist (`-32601` otherwise), VerifyAPIKey + product Quota on `tools/*` only.
- Per-tool entitlement from product `payloadOperationGroup` operations `tools/call/<tool>`.
- Gateway-generated JSON-RPC responses echo the request `id` with its original JSON type; business limits return
  `result.isError=true` (HTTP 403) with a machine-readable code.
- OpenAPI-generated MCP tools honor `in: header` and `in: cookie` placement on backend requests (declaring a cookie argument replaces the outgoing `Cookie` header with only declared cookies); Apigee X MCP tool capacity is size-bounded (fixed 1,000-tool limit removed).

## 7. Official best practices (summary)
Full list: `skills/apigee-proxy-builder/references/best_practices_checklist.md`.
- Never call the Apigee management API from a proxy; prefer built-in policies over code (JavaScript > Java > Python).
- One conditional `<Flow>` per route/endpoint (with one condition each) rather than combining routes into a single flow or many conditional steps; exactly one default RouteRule, last.
- TargetServers for environment-specific hosts; bundles under 15 MB; remove unused policies/resources.
- Fault responses built with AssignMessage in FaultRules/DefaultFaultRule; human-readable messages.
- ResponseCache: lookup early (request PreFlow), populate late (response PostFlow), skip non-200/non-GET,
  no client_id in the key unless responses differ per client; never cache CORS responses.
- Scripts: try/catch, null checks, no HTTP calls (use ServiceCallout); ServiceCallout URL protocol is literal.
- Threat protection on every production proxy; IP-restrict test environments.

## 8. Change the right layer
Plans/paths/tools/models → API product. Per-env hosts → TargetServer. Secrets/tunables → encrypted KVM.
Org-wide policies → shared flow + flow hook. Only behaviour changes need a new proxy revision.
