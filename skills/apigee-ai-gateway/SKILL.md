---
name: apigee-ai-gateway
description: >-
  Design, scaffold, update and operate an Apigee X AI Gateway (LLM & IDE coding-agent proxy) in front of Vertex AI
  Gemini, Anthropic Claude, OpenAI, Azure OpenAI, Mistral, and DeepSeek endpoints, supporting buffered calls and
  Server-Sent Events (SSE) streaming (:streamGenerateContent / :streamRawPredict / <EventFlow content-type="text/event-stream">),
  OpenAI /v1/chat/completions (incl. full tools/tool_calls <-> Claude mediation), /v1/responses, and /v1/embeddings.
  Use for IDE and Copilot gateways (Google Antigravity, Claude Code & Desktop, GitHub Copilot BYOK, Microsoft Copilot / Azure
  OpenAI), model routing (direct, tiered /low /medium /high, multi-provider mediation, dynamic-category /auto & OpenAI
  "model":"auto" routing, weighted canary/A-B splits, and automatic 429/5xx fallback), Model Armor guardrails
  (SanitizeUserPrompt / SanitizeModelResponse incl. SSE ContinuousScan), LLM token quotas, semantic caching,
  cost and budget governance (KVM input/cachedInput/output rate card, --budget micro-dollar spend caps with soft warnings,
  MonetizationLimitsCheck, TraceCapture + 8-collector DataCapture), and multi-header API key + JWT user attribution.
  Recommends AI protections and guardrails in plain English for users unfamiliar with Apigee terminology.
  Standalone: includes a scaffold that generates a deployable bundle and matching operationGroup + llmOperationGroup API product.
---

# Apigee AI Gateway

Build a **model-agnostic AI & IDE Gateway** on Apigee X. Clients and coding assistants call one endpoint with one API key; Apigee authenticates, screens, rate-limits, caches, routes, prices, and logs every LLM call. Shares validation/deploy scripts, plain-English advisor ([`recommend_policies.py`](../apigee-proxy-builder/scripts/recommend_policies.py)), and policy XML references with [`apigee-proxy-builder`](../apigee-proxy-builder/SKILL.md); live updates go through [`apigee-proxy-lifecycle`](../apigee-proxy-lifecycle/SKILL.md).

## Reference Index (read when needed)
- **Model routing, tiered `/low`/`/medium`/`/high`, `/auto`, & SSE `<EventFlow>`:** [references/model_routing_playbook.md](references/model_routing_playbook.md)
- **IDE & Copilot gateways** (Antigravity, Claude Code, GitHub/Microsoft Copilot, 8-collector `DataCapture`): [references/ide_and_coding_agent_gateways.md](references/ide_and_coding_agent_gateways.md)
- **Enterprise AI patterns** (fallback, external providers, OpenAI `tools`↔Claude, `--budget`, `/v1/embeddings`, `/v1/responses`, `--canary`, `TraceCapture`/BigQuery): [references/enterprise_ai_gateway_patterns.md](references/enterprise_ai_gateway_patterns.md)
- **Official provider docs, OpenAI mapping & live pricing** (Gemini, OpenAI, Anthropic, Azure, Bedrock, Mistral, Cohere, DeepSeek, xAI): [references/provider_docs_and_pricing.md](references/provider_docs_and_pricing.md)
- **AI policy XML & plain-English guide:** [`policies_ai_gateway.md`](../apigee-proxy-builder/references/policies_ai_gateway.md) · [`plain_english_policy_guide.md`](../apigee-proxy-builder/references/plain_english_policy_guide.md)

## Step 0: Recommend AI Protections in Plain English (Start Here)
Most users do not know Apigee AI policy names. Ask 3–4 everyday questions (*Which models or IDEs will connect? Cap tokens/dollar spend? Screen prompts/streams for jailbreaks & PII? Auto-route, fallback, or cache?*) and present plain-English recommendations (or run `python3 $SK/apigee-proxy-builder/scripts/recommend_policies.py --kind ai ...`):

| Plain-English Protection | Apigee Implementation (`scaffold_ai_gateway.py`) |
|---|---|
| **One revocable key for apps & IDEs** *(always)* | Multi-header `VerifyAPIKey` + `GoogleAccessToken` (default) |
| **Live token streaming without 30s drops** *(always)* | Dedicated `*-stream-target` + `<EventFlow>` (`--sse`, default) |
| **Multi-provider & OpenAI/IDE compatibility** | `--claude`, `--openai`, `--external-providers openai,anthropic-1p,mistral,deepseek,azure` |
| **Cap tokens & stop mega-prompt surges** *(recommended)* | `LLMTokenQuota` + `PromptTokenLimit` (`--token-quota --prompt-token-limit 5000pm`) |
| **Screen prompts & live streams for jailbreaks/PII** *(recommended)* | Model Armor `SanitizeUserPrompt` + `SanitizeModelResponse` (`--armor-region R`) |
| **Track usage, USD cost (input/cached/output) & spend caps** | `--analytics`, `--cost`, `--budget`, `--trace-capture` |
| **Smart routing, failover, canary, RAG & smart cache** | `--auto-route [--router-categories ...]`, `--fallback-model M`, `--canary`, `--embeddings`, `--responses`, `--cache-region R ...` |

## Quick Start

Prerequisites: Vertex AI API enabled; runtime SA with `roles/aiplatform.user` (+ `roles/modelarmor.user` for Model Armor, `roles/logging.logWriter` for Cloud Logging); Claude enabled in Model Garden; Model Armor templates created; Vector Search streaming index on public endpoint for semantic cache.

```bash
SK=<path-to>/skills
# 1. Scaffold bundle + matching API product (+ rate_card.json with --cost/--budget)
python3 $SK/apigee-ai-gateway/scripts/scaffold_ai_gateway.py --out ./ai-gateway-v1 \
  --project $PROJECT --token-quota --prompt-token-limit 5000pm \
  --claude --openai --analytics --cost --auto-route \
  --armor-region $REGION                       # optional: Model Armor (create templates first)

# 2. Validate + deploy
python3 $SK/apigee-proxy-builder/scripts/validate_bundle.py ./ai-gateway-v1 --strict
bash    $SK/apigee-proxy-builder/scripts/deploy_bundle.sh ./ai-gateway-v1 --org $ORG --env $ENV --sa $RUNTIME_SA

# 3. Seed rate card (if --cost/--budget), apply product & app, then test buffered + SSE
python3 $SK/apigee-proxy-lifecycle/scripts/apigee_ctl.py kvm-put ai-gateway-config rate-card - --env $ENV < ./ai-gateway-v1/rate_card.json
python3 $SK/apigee-proxy-lifecycle/scripts/apigee_ctl.py product-apply ./ai-gateway-v1/api_product.json --env $ENV
python3 $SK/apigee-proxy-lifecycle/scripts/apigee_ctl.py app-create dev@example.com ai-tester \
  --product "ai-gateway-v1 - Standard" --create-developer
```

### Scaffold Options (`scaffold_ai_gateway.py`)
| Flag | Adds |
|---|---|
| *(default)* `--sse` / `--no-sse` | Separate `*-stream-target` (`response.streaming.enabled=true`, 300s timeouts) + `<EventFlow>`, `/api/hello` probe, multi-header key extraction (`Authorization`, `api-key`, `x-api-key`, `x-apikey`, `x-goog-api-key`), `<ProxyOperationMode defaultFormat="...">LLM</ProxyOperationMode>`, and `PostClientFlow` SSE lifecycle logging (`response.event.stream.state`/`.content.length`/`.keepalive.count`, `response.event.processed.count`, `llmresponse.source`). `--no-sse` returns HTTP 501 |
| `--default-format FMT` / `--no-proxy-operation-mode` | Set `<ProxyOperationMode defaultFormat="...">LLM</ProxyOperationMode>` (`OPENAI_CHAT_COMPLETIONS`, `GEMINI_GENERATE_CONTENT`, `GEMINI_CHAT_COMPLETIONS`, `ANTHROPIC_MESSAGES`, `auto`, or `none`); `--no-proxy-operation-mode` omits it for pre-`1-18-0-apigee-11` hybrid runtimes |
| `--sse-keepalive N` / `--sse-error-event` | Add `<KeepAlive interval="N">: keepalive</KeepAlive>` and/or `<ErrorEvent>` inside `<EventFlow><Response>` (`1-18-0-apigee-11+`) |
| `--token-quota` / `--prompt-token-limit R` | `LTQ-TokenEnforce` + `LTQ-TokenCount` + `LTQ-TokenCountSSE` (product `llmTokenQuota`) and `PromptTokenLimit` |
| `--armor-region R` | `SanitizeUserPrompt` + buffered `SanitizeModelResponse` + SSE `ContinuousScan` |
| `--cache-region R ...` | Opt-in semantic cache (`x-use-cache: true`, bypassed on SSE) with HIT/MISS tracking |
| `--claude [--claude-model M]` | Vertex Anthropic buffered/SSE targets, Gemini/OpenAI (incl. `tools`/`tool_calls`) ↔ Claude mediation, native `/v1/messages`, `-YYYYMMDD` → `@YYYYMMDD`, 1P `anthropic-beta` filter |
| `--openai` | Vertex OpenAI `/v1/chat/completions`, `/openai/deployments/{m}/chat/completions`, `GET /v1/models`, `google/` prefix, `stream_options.include_usage` |
| `--external-providers LIST` | Direct buffered + SSE targets for `openai,anthropic-1p,mistral,deepseek,azure` authenticated from encrypted KVM (`--provider-keys-kvm`, into `private.*`) |
| `--embeddings` / `--responses` | Dedicated `EmbeddingsFlow` (`/v1/embeddings` → Vertex `text-embedding-005`) and `ResponsesFlow` (`/v1/responses` → Chat Completions, supports `"model":"auto"`) |
| `--auto-route [--router-model M] [--router-categories SPEC]` | Separate flows for Gemini `/models/auto:*` and OpenAI `"model":"auto"` (`/v1/chat/completions`, `/openai/deployments/auto/chat/completions`); dynamic categories via product `routing.categories` + `routing.category_descriptions` → `routing.model.<cat>` |
| `--fallback-model M` / `--canary` | TargetEndpoint `<FaultRules>` 429/5xx failover (`routing.fallback_model`) and sticky weighted A/B splitting (`routing.canary.rules`) |
| `--cost` / `--budget` | KVM rate card (`KVM-GetModelRates` in PreFlow) + `JS-CalculateCost` (uncached input, cached input, output + thinking) + SSE inline costing + `rate_card.json`; `--budget` adds `QC-EnforceBudgetLimit` + `RF-BudgetExceeded` (429) + `QC-DeductBudget` + 80% warning headers |
| `--analytics` / `--trace-capture` | 8-collector `DC-ModelAnalytics` + `DC-FaultAnalytics` (`DefaultFaultRule`) and `TC-AIGatewayTrace` (Cloud Trace / OTel) |

## Architecture (Request Lifecycle)

```text
Client ─▶ ProxyEndpoint /ai/v1
  PreFlow   CORS → EV key/path → JS extract prompt/model/client_format/is_streaming → VerifyAPIKey
            → refusals (--no-sse 501) → SUP → PTL → QC-EnforceBudgetLimit + RF-BudgetExceeded → strip auth
            → KVM-GetModelRates / KVM-GetExternalProviderKeys → JS-CanarySplit → provider prep → SCL (non-SSE)
  Flows     (miss only, FIRST match wins — ONE <Flow> per route):
            HealthProbe | ListModels | EmbeddingsFlow | ResponsesFlow | AutoRoutingFlow
            | OpenAIAutoRoutingFlow | AzureOpenAIAutoRoutingFlow | LLMTokenQuotaFlow
  Target    Separate buffered vs *-stream-target TargetEndpoints (+ FaultRules 429/5xx fallback on buffered):
            ├─ Buffered PostFlow: EV usage (incl. cached & thoughts) → JS-CalculateCost → QC-DeductBudget
            │                     → JS-BudgetStatus → LTQ CountOnly → SCP → SMR → DC → JS-FormatResponses → TC → AM headers
            └─ SSE EventFlow (<= 4 policies, Response only):
                 JS-StreamMetrics / JS-FormatClaudeStream (incl. inline cost) → SMR ContinuousScan → LTQ SSE → DC
  PostClientFlow  ML-CloudLogging (tokens, cachedTokens, costUsd, streamState/Bytes/Events/Keepalives, llmResponseSource, fallback, canary, latency timestamps)
  DefaultFaultRule (AlwaysEnforce)  DC-FaultAnalytics
```

## Core Rules (Enforced by `validate_bundle.py --strict`)

1. **Native LLM Proxy Type (`<ProxyOperationMode>LLM</ProxyOperationMode>`, `1-18-0-apigee-11+` GA):**
   - Declare `<ProxyOperationMode defaultFormat="...">LLM</ProxyOperationMode>` on `<APIProxy>` (`defaultFormat`: `OPENAI_CHAT_COMPLETIONS`, `GEMINI_GENERATE_CONTENT`, `GEMINI_CHAT_COMPLETIONS`, or `ANTHROPIC_MESSAGES`) to enable automatic provider-native formatting of gateway faults/errors, automatic token usage reporting to Apigee Analytics (`ai_llm_prompt_token_count`, `ai_llm_response_token_count`, `ai_llm_model_name`, `ai_llm_model_provider`), and `AssignMessage <LLMResponse>` (emits `X-Apigee-LLM-Intercept-Reason`, sets `llmresponse.source` & `llmresponse.content`; never inline `<LLMResponse>` in `RaiseFault`).
   - Always set `defaultFormat` on multi-provider/dynamic-target proxies or when formatting request-path faults (`VerifyAPIKey`, `Quota`, `SpikeArrest`), otherwise request-path faults return generic errors and unknown static target URLs fail deployment.
2. **One conditional `<Flow>` per distinct route/endpoint:** When adding custom or tiered routes (e.g. `/low`, `/medium`, `/high`), always create **separate `<Flow>` blocks** (`RouteLow`, `RouteMedium`, `RouteHigh`), never one combined `<Flow>` with `or` / `JavaRegex` alternation or path-branching `<Step>` conditions. Order specific flows before `LLMTokenQuotaFlow` and include `LTQ-TokenEnforce` in each flow when token quotas are enabled.
3. **Dynamic auto-routing & OpenAI calls:** Never hardcode routing categories or model maps in the proxy — read `routing.categories`, `routing.category_descriptions`, `routing.fallback_category`, and `routing.model.<cat>` from API product attributes. Preserve `flow.quota_model = "auto"` and keep OpenAI→Gemini on `target_provider="openai"` (switching OpenAI→Claude to `anthropic` with `convert_claude_to_openai_resp="true"`).
4. **Model Armor, Semantic Cache & Token Quotas:** Place `SanitizeUserPrompt` after `VerifyAPIKey` using provider-agnostic `flow.userPrompt` (Model Armor policies forward `MA-Client-Correlation-Id` in `1-18-0-apigee-9+`). Keep identical `Identifier`, `LLMModelSource` (`flow.quota_model`), and `SharedName` across `LTQ-TokenEnforce`, `LTQ-TokenCount`, and `LTQ-TokenCountSSE`; `1-18-0-apigee-8+` auto-excludes `SemanticCacheLookup` hits from `LLMTokenQuota` and `ai_llm_response_token_count` (keep `flow.cached != "true"` guard too). `SemanticCacheLookup`/`Populate` support a configurable composite `CacheKey` (`1-18-0-apigee-11+`) to partition across tenants, users, and models, and missing caches now fall through as cache misses.
5. **Cost Calculation (Input, Cached Input & Output + Thinking):**
   - Single rate card in an environment KVM (`{"<model>":{"input":0.50,"cachedInput":0.05,"output":3.00},"default":{...}}` USD / 1M tokens — verify live IDs/prices via [provider_docs_and_pricing.md](references/provider_docs_and_pricing.md)). Never hardcode rates or duplicate in a `PropertySet`; missing/malformed KVM sets `flow.cost_source="unavailable: ..."` and leaves cost unset.
   - Clamp `cached = min(max(0, cached), prompt)`, fold thinking tokens into output (`out = candidates + thoughts`), and bill `((prompt - cached) * input + cached * cachedInput + out * output) / 1_000_000`.
   - **Provider normalization:** Gemini `promptTokenCount` includes `cachedContentTokenCount`; OpenAI `prompt_tokens` includes `prompt_tokens_details.cached_tokens`; **Anthropic `input_tokens` is uncached only**, so set `prompt = input_tokens + cache_read_input_tokens + cache_creation_input_tokens` and `cached = cache_read_input_tokens`.
   - Semantic-cache hits cost exact `0.000000` USD / `0` micros; real non-zero calls floor at `1` micro-dollar. Load `KVM-GetModelRates` in `PreFlow` so SSE `<EventFlow>` JS can price streams without exceeding the 4-policy limit.
6. **SSE Streaming (`<EventFlow content-type="text/event-stream">`):**
   - Always separate buffered vs. `-stream-target` `TargetEndpoint`s (`response.streaming.enabled=true`, `300000` ms timeouts, Cloud LB `timeout_sec >= 300`). Force `?alt=sse` on Vertex Gemini, `"stream": true` on Claude `:streamRawPredict`, and `"stream_options": {"include_usage": true}` on OpenAI SSE.
   - Max **4 policies** in `<EventFlow><Response>` (only `DataCapture`, `Javascript`, `LLMTokenQuota`, `MessageLogging`, `PublishMessage`, `RaiseFault`, `SanitizeModelResponse`), plus optional `<KeepAlive interval="N">` and `<ErrorEvent>` (`1-18-0-apigee-11+`). Read `response.event.current.data` (`response.content` is empty). Log `response.event.stream.state` (`COMPLETE`/`UPSTREAM_ABORT`/`DOWNSTREAM_ABORT`/`TIMEOUT`), `response.event.stream.content.length`, `response.event.processed.count`, and `response.event.stream.keepalive.count` in `PostClientFlow` `MessageLogging`.
   - Reset `flow.stream_done = "false"` on line 1 of `<EventFlow>` JS; set `"true"` only on Gemini `candidates[0].finishReason`, Claude `message_delta`, or OpenAI `usage`. Never put `\"` inside `<Condition>` literals. Guard buffered `PostFlow` payload policies and `SemanticCacheLookup` with `flow.is_streaming != "true"`.
7. **Telemetry & Headers:** Use `x-gateway-*` headers (Apigee strips `x-apigee-*`). Never use `default="{var}"` in `DataCapture` (recorded literally).
8. **Live Updates:** Export the deployed revision (`apigee_ctl.py export NAME --env ENV`), edit with `bundle_edit.py`, validate (`--strict`), `diff`, then `update --sa $RUNTIME_SA`. Model/quota/category/canary changes belong in the API product (`product-apply`); rate cards and external provider keys belong in encrypted KVMs (`kvm-put`).

## Troubleshooting
| Symptom | Fix |
|---|---|
| `expressions.parser.RegexRequired` on deploy | Escaped `\"` in `<Condition>` — parse JSON in JS and test `flow.stream_done = "true"` |
| SSE quota/analytics fires twice | Reset `flow.stream_done = "false"` on line 1 of `<EventFlow>` JS; key Gemini on `candidates[0].finishReason` |
| SSE drops at ~30s or buffers whole body | Set Cloud LB `timeout_sec >= 300`, target `io/keepalive.timeout.millis=300000`, `response.streaming.enabled=true`, and guard `PostFlow` payload steps on `flow.is_streaming != "true"` |
| `<EventFlow>` never runs on Gemini / OpenAI misses usage | Add `?alt=sse` to `:streamGenerateContent`; inject `stream_options.include_usage: true` on OpenAI SSE |
| Empty `response.content` on buffered call | Split buffered and `-stream-target` into separate `TargetEndpoint`s |
| HTTP 400 `Operations must contain exactly one entity` | Split `llmOperationGroup.operationConfigs[]` to 1 item per `llmOperations[]` |
| HTTP 500 `InvalidAPICallAsNoApiProductMatchFound` | Match `operationGroup` and `llmOperationGroup` `apiSource` sets; strip `@YYYYMMDD` on `flow.quota_model` |
| IDE `401` on `GET /v1/models` or Claude 400 storms | `llmOperationGroup` handles LLM routes on its own (no `operationGroup` with `/**` needed); add `operationGroup` ONLY for authenticated non-LLM routes (`GET /v1/models`, `POST /v1/messages/count_tokens`); filter 1P `anthropic-beta` flags and set `target.copy.queryparams=false` |
| Token/budget quota never trips | Check `SharedName`/`Identifier`/`LLMModelSource` match; pair `continueOnError="true"` enforcers with `RaiseFault` checking `ratelimit.*.failed` |
| LLM proxy rejects deploy or request faults aren't provider-formatted | Set `defaultFormat` on `<ProxyOperationMode defaultFormat="OPENAI_CHAT_COMPLETIONS">LLM</ProxyOperationMode>`; never inline `<LLMResponse>` inside `RaiseFault` |
