# Enterprise AI Gateway Patterns on Apigee X

Production patterns for building a full-featured, multi-provider AI Gateway on Apigee X — covering every capability teams evaluate against standalone LLM gateways (**LiteLLM**, **Portkey**, **Bifrost**, **OpenRouter**) alongside Apigee's native enterprise perimeter, governance, and MCP controls.

---

## 1. Capability Map: Apigee X AI Gateway vs. Standalone LLM Gateways

| Capability | Apigee X Implementation | Scaffold Flag (`scaffold_ai_gateway.py`) |
|---|---|---|
| **Unified OpenAI `/v1/chat/completions`, `/v1/responses`, `/v1/embeddings` & `/v1/models`** | Dedicated per-route `<Flow>`s + JS wire mediation (`NormalizeOpenAIRequest`, `PrepResponses`/`FormatResponses`, `PrepEmbeddings`/`FormatEmbeddings`) | `--openai --responses --embeddings` |
| **Full OpenAI `tools` / `tool_calls` ↔ Anthropic `tools` / `tool_use` mediation** | Bidirectional buffered & SSE translation in `ClaudeRequestPrep.js`, `FormatClaudeResponse.js`, `FormatClaudeStream.js` | `--claude --openai` |
| **Direct multi-provider upstreams (OpenAI, Anthropic 1P, Mistral, DeepSeek, Azure)** | Separate buffered + `-stream-target` `TargetEndpoint`s authenticated from encrypted environment KVM (`private.*`) | `--external-providers openai,anthropic-1p,mistral,deepseek,azure` |
| **Automatic `429` / `5xx` fallback & multi-region circuit breaking** | TargetEndpoint `<FaultRules>` → `JS-PrepFallback` → `SC-FallbackModel` → `AM-ApplyFallbackResponse` + `<LoadBalancer><MaxFailures>` | `--fallback-model <model>` |
| **Dynamic auto-routing (`/models/auto` & OpenAI `"model": "auto"`)** | Classifier `ServiceCallout` with dynamic categories (`routing.categories` + `routing.category_descriptions` on API product) | `--auto-route [--router-categories ...]` |
| **Weighted canary / A-B model rollouts** | Sticky hash-based splitting driven by product attribute `routing.canary.rules` (zero proxy redeploy) | `--canary` |
| **10-parameter multi-provider costing & regional routing** | Pre-flattened **sharded KVM** (`compile_rate_card.py` → `model__*`, `provider__*`, `rate__defaults` `<2 KB`/shard, `O(1)` lookup in `PostFlow/Request`) + shared `jsc://CostEngine.js` (buffered & SSE, PTU ROI, CUD discounts, regional multipliers, service tiers, context cliffs, off-peak UTC, grounding) | `--cost` |
| **Virtual keys with hard/soft dollar spend caps** | Developer Apps + API Products (`developer.budget.*`) + `QC-EnforceBudgetLimit` / `RF-BudgetExceeded` / `QC-DeductBudget` + `JS-BudgetStatus` | `--budget` |
| **Token quotas & prompt surge protection** | Native `LLMTokenQuota` (EnforceOnly + buffered/SSE CountOnly) + `PromptTokenLimit` | `--token-quota --prompt-token-limit 5000pm` |
| **Prompt & live-stream safety guardrails** | Model Armor `SanitizeUserPrompt` + `SanitizeModelResponse` (`<ContinuousScan>true</ContinuousScan>` over SSE) | `--armor-region <region>` |
| **Semantic caching** | Native `SemanticCacheLookup` / `SemanticCachePopulate` on Vertex AI Vector Search (bypassed automatically on SSE) | `--cache-region <region> ...` |
| **Observability & distributed tracing** | Structured JSON `MessageLogging` (TTFT/target/total timestamps, cost, cached tokens, fallback, canary) + `TraceCapture` + 8-collector `DataCapture` | `--analytics --trace-capture` |
| **Enterprise perimeter, private egress & MCP governance** | Cloud Armor WAAP, Private Service Connect (no public egress), API Hub, zero-downtime rollback, and native MCP `ParsePayload` (`apigee-mcp-gateway`) | `apigee-x-provisioning` + `apigee-mcp-gateway` |

---

## 2. Automatic Cross-Provider Fallback & Multi-Region Circuit Breaking

### 2.1 Automatic `429` / `5xx` Model Fallback (`--fallback-model`)
Attach a `<FaultRule>` to buffered `TargetEndpoint`s so HTTP `429` (rate limited) or `5xx` (upstream outage) automatically retries against a fallback model (configurable per persona via API product attribute `routing.fallback_model`, without redeploying):

```xml
<FaultRules>
  <FaultRule name="FallbackOn429Or5xx">
    <Condition>(response.status.code = 429) or (response.status.code &gt;= 500)</Condition>
    <Step><Name>JS-PrepFallback</Name></Step>
    <Step><Name>SC-FallbackModel</Name></Step>
    <Step>
      <Name>AM-ApplyFallbackResponse</Name>
      <Condition>fallbackResponse.status.code = 200</Condition>
    </Step>
  </FaultRule>
</FaultRules>
```

- Always expose `x-gateway-fallback: true`, `x-gateway-fallback-reason: upstream_429`, and updated `x-gateway-model` headers and log `"fallback":"true"` in `PostClientFlow`.
- Keep the `ServiceCallout` `<URL>` protocol literal (`https://...`), never a variable.

### 2.2 Multi-Region Active/Passive Circuit Breaking (`TargetServer` + `<LoadBalancer>`)
For regional endpoints (Vertex regional, Azure OpenAI deployments across regions, or self-hosted vLLM clusters), configure multiple `TargetServer`s with `<MaxFailures>`, `<RetryEnabled>true</RetryEnabled>`, and `<HealthMonitor>` so Apigee automatically ejects unhealthy regions:

```xml
<HTTPTargetConnection>
  <LoadBalancer>
    <Algorithm>RoundRobin</Algorithm>
    <Server name="vertex-us-central1"/>
    <Server name="vertex-us-east4"/>
    <MaxFailures>3</MaxFailures>
    <RetryEnabled>true</RetryEnabled>
  </LoadBalancer>
  <HealthMonitor>
    <IsEnabled>true</IsEnabled>
    <IntervalInSec>10</IntervalInSec>
    <TCPMonitor><ConnectTimeoutInSec>3</ConnectTimeoutInSec><Port>443</Port></TCPMonitor>
  </HealthMonitor>
</HTTPTargetConnection>
```

---

## 3. Direct Non-Vertex Upstream Providers (`--external-providers`)

To route requests directly to **OpenAI** (`api.openai.com`), **Anthropic 1P** (`api.anthropic.com`), **Mistral** (`api.mistral.ai`), **DeepSeek** (`api.deepseek.com`), or **Azure OpenAI** alongside Vertex AI behind one gateway key:

1. **Seed provider API keys into an encrypted environment KVM** (never commit keys or use `<InitialEntries>`):
   ```bash
   C=python3\ skills/apigee-proxy-lifecycle/scripts/apigee_ctl.py
   printf '%s' "$OPENAI_API_KEY"    | $C kvm-put ai-gateway-provider-keys openai-api-key - --env $ENV
   printf '%s' "$ANTHROPIC_API_KEY" | $C kvm-put ai-gateway-provider-keys anthropic-api-key - --env $ENV
   printf '%s' "$MISTRAL_API_KEY"   | $C kvm-put ai-gateway-provider-keys mistral-api-key - --env $ENV
   printf '%s' "$DEEPSEEK_API_KEY"  | $C kvm-put ai-gateway-provider-keys deepseek-api-key - --env $ENV
   printf '%s' "$AZURE_API_KEY"     | $C kvm-put ai-gateway-provider-keys azure-api-key - --env $ENV
   printf '%s' "$AZURE_HOST"        | $C kvm-put ai-gateway-provider-keys azure-endpoint-host - --env $ENV
   ```
2. **Read keys strictly into `private.*` variables** (`KVM-GetExternalProviderKeys` → `private.provider_*_key`) so Apigee masks them automatically in Debug/Trace sessions.
3. **Model prefix conventions (OpenRouter / LiteLLM style):**
   - `openai/gpt-5.4` (or bare `gpt-*`, `o1*`, `o3*`, `o4*`) → `external-openai[-stream]-target`
   - `anthropic-1p/claude-sonnet-5-5` → `external-anthropic[-stream]-target`
   - `mistral/mistral-large-latest` (or bare `mistral-*`, `codestral*`) → `external-mistral[-stream]-target`
   - `deepseek/deepseek-chat` (or bare `deepseek-*`) → `external-deepseek[-stream]-target`
   - `azure/<deployment>` → `external-azure[-stream]-target`
4. **Separate buffered & SSE targets** for every external provider (never mix streaming and buffered traffic in one `TargetEndpoint`).

---

## 4. Virtual Keys & Dollar Spend Caps (`--budget`)

Apigee's equivalent to LiteLLM / Portkey virtual keys is **Developer App + API Product attributes + micro-dollar `Quota` pair**:
- **Create an expiring virtual key** via `apigee_ctl.py app-create team@example.com proj-bot --product "<product>" --key-expires-in-ms 2592000000 --create-developer`.
- **Configure hard & soft caps + FinOps policy per product** (no proxy redeploy; keep total product attributes **`<= 18`** — Apigee X's hard limit!):
  - `finops.policy` (single consolidated JSON attribute): `{"billingMode":"payg"|"ptu","discountMultiplier":0.85,"region":"global","allowRegionOverride":true}` — supports PTU `$0` marginal billing while preserving `flow.list_cost_usd` for PTU ROI tracking, and enterprise CUD discounts or chargeback markups.
  - `developer.budget.limit`: micro-dollars (`"100000000"` = `$100.00`)
  - `developer.budget.interval` / `developer.budget.timeunit`: `"1"` / `"month"` (or `"day"`)
  - `developer.budget.warn_pct`: `"80"` (triggers `x-gateway-budget-warning: true` header at 80% spend)
- **Runtime pipeline:** `QC-EnforceBudgetLimit` (`EnforceOnly=true`, `continueOnError="true"`) + `RF-BudgetExceeded` (HTTP 429) in `PreFlow` → `JS-PrepRateLookup` + `KVM-GetModelRates` (sharded `O(1)` lookup) in **`PostFlow/Request`** → [optional fallback shard refresh in `PostFlow/Response` when `flow.fallback_used = "true"`] → `JS-CalculateCost` (`<IncludeURL>jsc://CostEngine.js</IncludeURL>`) → `QC-DeductBudget` (`<Weight ref="flow.tx_cost_micros"/>`, skipped on semantic-cache hits & PTU) → `JS-BudgetStatus` in `PostFlow/Response`.
- **Sharded KVM hot-sync (`compile_rate_card.py`):**
  - Why shard? Apigee X caps individual KVM entries at **10 KB** (a 90-model multi-provider catalog exceeds 13 KB). Pre-flattening provider rules into self-contained ~250 B `model__<m>` shards lets `CostEngine.js` execute **one tiny `JSON.parse()`** on the 99% home-provider hit path (~5× faster than monolithic parsing), lazily parsing `provider__<p>` only on cross-cloud serving (e.g., `gpt-4o` on Azure or Claude on Bedrock) and `rate__defaults` only on uncataloged models.
  - Sync updated rates with zero proxy redeployment: `python3 skills/apigee-ai-gateway/scripts/compile_rate_card.py --input rate_card.json --sync --org $ORG --env $ENV --kvm ai-gateway-config --prune`.

---

## 5. Embeddings (`/v1/embeddings`), Responses API (`/v1/responses`) & OpenAI Tool Calling

- **Embeddings (`--embeddings`):** dedicated `EmbeddingsFlow` (`^(/v1)?/embeddings$`) routes to `embeddings-vertex-target`. `PrepEmbeddings.js` maps OpenAI `{model, input, dimensions}` → Vertex `{instances: [{content}], parameters: {outputDimensionality}}` (auto-mapping `text-embedding-3-*` to `--embedding-model`, default `text-embedding-005`), and `FormatEmbeddings.js` returns standard OpenAI `{object: "list", data: [{object: "embedding", index, embedding}], usage}`.
- **Responses API (`--responses`):** dedicated `ResponsesFlow` (`^(/v1)?/responses$`) translates `{model, instructions, input, max_output_tokens, tools}` → Chat Completions (`JS-PrepResponses`) so it reuses all targets, auto-routing (`"model": "auto"`), token quotas, Model Armor, and costing, then wraps buffered responses back to OpenAI `object: "response"` (`JS-FormatResponses`) **after** `EV-OpenAIResponse` and `JS-CalculateCost` run in `PostFlow`.
- **OpenAI `tools` / `tool_calls` ↔ Anthropic `tools` / `tool_use`:** `ClaudeRequestPrep.js` translates `tools[]`, `tool_choice`, assistant `tool_calls[]`, and `role: "tool"` messages into Anthropic `tools`, `tool_use`, and `tool_result` blocks (merging consecutive same-role messages), while `FormatClaudeResponse.js` and `FormatClaudeStream.js` translate `tool_use` / `input_json_delta` back into OpenAI `tool_calls` (buffered and SSE).

---

## 6. Weighted Canary / A-B Model Splitting (`--canary`)

Roll out a new model safely without touching client code or redeploying the proxy by adding `routing.canary.rules` JSON to an API product:

```json
{
  "name": "routing.canary.rules",
  "value": "{\"gemini-3.6-flash\":[{\"model\":\"gemini-3.6-flash\",\"weight\":90},{\"model\":\"gemini-3.8-flash\",\"weight\":10}]}"
}
```

- `JS-CanarySplit` hashes `x-canary-key` (falling back to `flow.userEmail` → `messageid`) for sticky per-user bucketing, rewrites `flow.model` without changing `flow.quota_model`, and sets `x-gateway-canary-bucket` (`control` or `canary:<model>`).

---

## 7. Observability: Cloud Logging, `TraceCapture` (OTel) & BigQuery Analytics

- **Structured `PostClientFlow` logging (`ML-CloudLogging`):** emits `model`, `provider`, `clientFormat`, `streaming`, `cached`, `promptTokens`, `cachedTokens`, `completionTokens`, `totalTokens`, `costUsd`, `routerCategory`, `canaryBucket`, `fallback`, `fallbackReason`, plus Apigee timestamps (`clientReceivedStart`, `targetSentStart`, `targetReceivedStart`, `targetReceivedEnd`, `clientSentEnd`).
  - **TTFT (Time-to-First-Token / upstream header latency):** `targetReceivedStart - targetSentStart`
  - **Total gateway round-trip latency:** `clientSentEnd - clientReceivedStart`
- **Distributed tracing (`--trace-capture`):** `TC-AIGatewayTrace` attaches `ai.model`, `ai.provider`, `ai.cost_usd`, `ai.cached_tokens`, `ai.total_tokens`, `ai.router_category`, `ai.canary_bucket`, and `ai.fallback_used` attributes to Cloud Trace / OpenTelemetry spans.
- **BigQuery Log Sink recipe (replaces external observability DBs):**
  ```bash
  gcloud logging sinks create apigee-ai-gateway-bq \
    bigquery.googleapis.com/projects/$PROJECT/datasets/apigee_ai_telemetry \
    --log-filter='logName="projects/'"$PROJECT"'/logs/apigee" AND jsonPayload.model!=""'
  ```
  Query spend, cached-token savings, p95 TTFT, and fallback rate directly in BigQuery or Looker Studio from `jsonPayload.costUsd`, `jsonPayload.cachedTokens`, `jsonPayload.fallback`, and `CAST(jsonPayload.targetReceivedStart AS INT64) - CAST(jsonPayload.targetSentStart AS INT64)`.

See also: [provider_docs_and_pricing.md](provider_docs_and_pricing.md) | [model_routing_playbook.md](model_routing_playbook.md) | [ide_and_coding_agent_gateways.md](ide_and_coding_agent_gateways.md)
