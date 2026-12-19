# Official LLM Provider Documentation, OpenAI Mapping & Pricing Reference

Consult these official provider documentation links whenever you:
1. **Add or onboard a new model** (verify exact model IDs, regional vs. `global` availability, context window, and `llmOperationGroup` naming).
2. **Map a provider to/from the OpenAI Chat Completions structure** (`/v1/chat/completions`, request/response envelopes, streaming SSE deltas, and `usage` fields).
3. **Update KVM cost rate cards** (`input`, `cachedInput`, `output` USD per 1M tokens, plus thinking/reasoning tokens and cache-write multipliers).

> [!IMPORTANT]
> Never guess model IDs, OpenAI-compatibility quirks, or per-million-token prices from memory. Always verify against the official provider links below before updating a proxy or environment KVM `rate_card.json`.

---

## 1. Official Provider Documentation Links

| Provider | Models & IDs | Native API / Inference | OpenAI-Compatible API | Prompt / Context Caching | Official Pricing (Rate Card) |
|---|---|---|---|---|---|
| **Google Vertex AI (Gemini & Model Garden)** | [Google Models](https://cloud.google.com/vertex-ai/generative-ai/docs/models) · [Partner Models](https://cloud.google.com/vertex-ai/generative-ai/docs/partner-models/use-partner-models) | [Inference API](https://cloud.google.com/vertex-ai/generative-ai/docs/model-reference/inference) | [OpenAI Library on Vertex](https://cloud.google.com/vertex-ai/generative-ai/docs/multimodal/call-vertex-using-openai-library) | [Context Caching](https://cloud.google.com/vertex-ai/generative-ai/docs/context-cache/context-cache-overview) | [Vertex AI / Model Garden Pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing) |
| **Google Gemini Developer API (AI Studio)** | [Gemini Models](https://ai.google.dev/gemini-api/docs/models) | [Gemini Models & API](https://ai.google.dev/gemini-api/docs/models) | [OpenAI Compatibility](https://ai.google.dev/gemini-api/docs/openai) | [Context Caching](https://ai.google.dev/gemini-api/docs/caching) | [Gemini API Pricing](https://ai.google.dev/gemini-api/docs/pricing) |
| **OpenAI** | [OpenAI Models](https://developers.openai.com/api/docs/models) | [Chat Completions](https://developers.openai.com/api/reference/resources/chat) · [Responses API](https://developers.openai.com/api/reference/resources/responses) | *(Native OpenAI contract)* | [Prompt Caching](https://developers.openai.com/api/docs/guides/prompt-caching) | [OpenAI API Pricing](https://developers.openai.com/api/docs/pricing) |
| **Anthropic Claude** | [Claude Models Overview](https://platform.claude.com/docs/en/models/overview) | [Messages API](https://platform.claude.com/docs/en/api/messages) · [Claude on Vertex AI](https://cloud.google.com/vertex-ai/generative-ai/docs/partner-models/claude) · [Google-Managed Claude](https://platform.claude.com/docs/en/build-with-claude/claude-models-on-google-cloud/google-managed) | [Anthropic OpenAI SDK Compatibility](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk) | [Prompt Caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) | [Anthropic Pricing](https://platform.claude.com/docs/en/about-claude/pricing) *(use Vertex pricing when billed via GCP)* |
| **Azure OpenAI / Microsoft Foundry** | [Azure OpenAI Models](https://learn.microsoft.com/en-us/azure/ai-services/openai/concepts/models) | [REST API Reference](https://learn.microsoft.com/en-us/azure/ai-services/openai/reference) | `/openai/deployments/{deployment}/chat/completions` | [Prompt Caching](https://learn.microsoft.com/en-us/azure/ai-services/openai/how-to/prompt-caching) | [Azure OpenAI Pricing](https://azure.microsoft.com/pricing/details/cognitive-services/openai-service/) |
| **AWS Bedrock** | [Supported Foundation Models](https://docs.aws.amazon.com/bedrock/latest/userguide/models-supported.html) | [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html) | [OpenAI-Compatible Responses API](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-responses-api.html) | [Prompt Caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html) | [Amazon Bedrock Pricing](https://aws.amazon.com/bedrock/pricing/) |
| **Mistral AI** | [Mistral Models](https://docs.mistral.ai/models) | [Mistral API Reference](https://docs.mistral.ai/api/) | Native OpenAI-compatible `/v1/chat/completions` | — *(verify per model)* | [Mistral Pricing](https://mistral.ai/pricing/) |
| **Cohere** | [Cohere Models](https://docs.cohere.com/docs/models) | [Cohere API Docs](https://docs.cohere.com/docs/models) | [OpenAI Compatibility API](https://docs.cohere.com/docs/compatibility-api) | — *(verify per model)* | [Cohere Pricing](https://cohere.com/pricing) |
| **DeepSeek** | [DeepSeek API Docs](https://api-docs.deepseek.com/) | [DeepSeek API Docs](https://api-docs.deepseek.com/) | Native OpenAI-compatible `/chat/completions` | Context caching *(automatic)* | [DeepSeek Pricing (Cache Hit vs Miss)](https://api-docs.deepseek.com/quick_start/pricing/) |
| **xAI (Grok)** | [xAI Models](https://docs.grok.com/developers/models) | [REST API Reference](https://docs.grok.com/developers/rest-api-reference/inference/responses) | OpenAI-compatible `/v1/chat/completions` | Automatic prompt caching | [xAI Models & Pricing](https://docs.grok.com/developers/models) |

### Apigee X AI Gateway Documentation (`cloud.google.com/apigee`)
- [`LLMTokenQuota` policy](https://cloud.google.com/apigee/docs/api-platform/reference/policies/llm-token-quota-policy)
- [`PromptTokenLimit` policy](https://cloud.google.com/apigee/docs/api-platform/reference/policies/prompt-token-limit-policy)
- [`SanitizeUserPrompt` (Model Armor) policy](https://cloud.google.com/apigee/docs/api-platform/reference/policies/sanitize-user-prompt-policy)
- [`DecisionCallout` (AI Decision) policy (Preview)](https://docs.cloud.google.com/apigee/docs/api-platform/reference/policies/decision-callout-policy)
- [`SemanticCacheLookup`](https://cloud.google.com/apigee/docs/api-platform/reference/policies/semantic-cache-lookup-policy) & [`SemanticCachePopulate`](https://cloud.google.com/apigee/docs/api-platform/reference/policies/semantic-cache-populate-policy)
- [Server-Sent Events (`<EventFlow>`)](https://cloud.google.com/apigee/docs/api-platform/develop/server-sent-events)
- [API Proxy Configuration Reference](https://cloud.google.com/apigee/docs/api-platform/reference/api-proxy-configuration-reference)

---

## 2. Mapping Providers to the OpenAI Chat Completions Structure

When exposing multiple backends behind one OpenAI-compatible Apigee endpoint (`POST /v1/chat/completions` + `GET /v1/models`), use this mapping matrix to normalize requests, SSE chunks, and token telemetry:

| Concern | OpenAI Canonical Contract | Vertex AI OpenAI Endpoint (Gemini) | Anthropic Claude on Vertex (`:rawPredict` / `:streamRawPredict`) | Azure OpenAI | Mistral / DeepSeek / xAI / Cohere Compat |
|---|---|---|---|---|---|
| **Upstream URL** | `https://api.openai.com/v1/chat/completions` | `https://{host}/v1beta1/projects/{p}/locations/{loc}/endpoints/openapi/chat/completions` | `https://aiplatform.googleapis.com/v1/projects/{p}/locations/global/publishers/anthropic/models/{model}:{rawPredict\|streamRawPredict}` | `https://{res}.openai.azure.com/openai/deployments/{dep}/chat/completions?api-version=...` | Provider `/v1/chat/completions` (or `/compatibility/v1/chat/completions` for Cohere) |
| **Model field** | `"model": "<id>"` | Requires `"google/<model>"` prefix (strip before setting `flow.model` / `flow.quota_model`) | **Remove** `"model"` from JSON body; pass `{model}` in URL (`-YYYYMMDD` → `@YYYYMMDD`), add `"anthropic_version": "vertex-2023-10-16"` | `{deployment}` in URL path (copy into `flow.model` when omitted from body) | Native model ID from provider's Models doc |
| **System / developer prompt** | `messages[]` with `role: "system"` or `"developer"` | Accepted natively in `messages[]` | Extract into top-level `"system"` string; keep alternating `user`/`assistant` in `messages[]` | Accepted natively | Accepted natively (map `"developer"` → `"system"` if rejected) |
| **Max output tokens** | `max_completion_tokens` (or legacy `max_tokens`) | Accepted natively | Map `max_completion_tokens` / `max_tokens` → required `"max_tokens"` | Accepted natively | Map `max_completion_tokens` → `max_tokens` if needed |
| **SSE usage opt-in** | `"stream": true`, `"stream_options": {"include_usage": true}` | **Must inject** `"stream_options": {"include_usage": true}` or final `usage` chunk is omitted | Set `"stream": true`; emits `message_start` (input/cache) + `message_delta` (output) | Inject `"stream_options": {"include_usage": true}` | Inject `"stream_options": {"include_usage": true}` |
| **Buffered response text** | `choices[0].message.content` | Native OpenAI shape | Map `content[].text` → `choices[0].message.content`, `tool_use` → `tool_calls`, `stop_reason` → `finish_reason` | Native OpenAI shape | Native OpenAI shape |
| **SSE delta chunk** | `choices[0].delta.content` + final `usage` + `data: [DONE]` | Native OpenAI SSE | Map `content_block_delta.text` → `chat.completion.chunk`; emit final `usage` chunk on `message_delta`, then `data: [DONE]` | Native OpenAI SSE | Native OpenAI SSE |

---

## 3. Token Usage Mapping for Cost Calculation (Input, Output & Cached)

Every provider reports input, cached-input, output, and thinking/reasoning tokens slightly differently. Normalize them into Apigee `flow.*` variables before running `CalculateCost.js` (or inline SSE costing):

| Provider | Uncached + Cached Total Prompt (`flow.promptTokenCount`) | Context-Cached Input (`flow.cachedTokenCount`) | Output + Thinking (`flow.candidatesTokenCount` + `flow.thoughtsTokenCount`) | Important Quirk |
|---|---|---|---|---|
| **Gemini** (`usageMetadata`) | `promptTokenCount` *(already includes cached)* | `cachedContentTokenCount` | `candidatesTokenCount` + `thoughtsTokenCount` | Thinking tokens (`thoughtsTokenCount`) are billed at the **output** rate. |
| **Anthropic Claude** (`usage`) | `input_tokens + cache_read_input_tokens + cache_creation_input_tokens` | `cache_read_input_tokens` | `output_tokens` | `input_tokens` is **uncached only** — you must add `cache_read_input_tokens` and `cache_creation_input_tokens` to get total prompt tokens. Check Anthropic/Vertex pricing for cache-write multipliers (`1.25x` 5m / `2x` 1h TTL) if billing cache creation separately. |
| **OpenAI / Azure OpenAI** (`usage`) | `prompt_tokens` *(already includes cached)* | `prompt_tokens_details.cached_tokens` | `completion_tokens` *(already includes `completion_tokens_details.reasoning_tokens`)* | Requires `stream_options.include_usage: true` on SSE calls. |
| **DeepSeek** (`usage`) | `prompt_tokens` *(equals hit + miss)* | `prompt_cache_hit_tokens` | `completion_tokens` | Also reports `prompt_cache_miss_tokens`. |
| **AWS Bedrock** (Converse `usage`) | `inputTokens + cacheReadInputTokens + cacheWriteInputTokens` | `cacheReadInputTokens` | `outputTokens` | Same additive rule as Anthropic (`inputTokens` excludes cached tokens). |
| **xAI / Mistral / Cohere** | `prompt_tokens` | `prompt_tokens_details.cached_tokens` *(if present, else `0`)* | `completion_tokens` | Verify whether cached input discounts apply on the provider's pricing page. |

## 4. Official Provider Billing Headers, Telemetry & Multi-Parameter Rules

Verify these official provider billing mechanics when configuring `rate_card.json` and gateway policies:

| Provider | Request Headers / Body Knobs | Authoritative Response Telemetry | Special Pricing Rules |
|---|---|---|---|
| **Google Cloud Vertex AI (Gemini)** | Preserve upstream `X-Vertex-AI-LLM-Request-Type` (`dedicated` = PTU, `shared` = PayGo) and `X-Vertex-AI-LLM-Shared-Request-Type` (`priority` `1.8x`, `flex` `0.5x`); strip gateway-internal `x-gateway-region` / `x-vertex-region`. | `usageMetadata.trafficType` (`PROVISIONED_THROUGHPUT`, `ON_DEMAND`, `ON_DEMAND_PRIORITY`, `ON_DEMAND_FLEX`) is **authoritative** — reconciles PTU spillover and Priority PayGo downgrades back to actual billed tier; `promptTokensDetails` / `candidatesTokensDetails` carry `AUDIO` & `IMAGE` token counts; `candidates[0].groundingMetadata.webSearchQueries` counts Google Search grounding queries. | Implicit context caching has `0.1x` read and **no cache-write surcharge (`1.0x`)**; single-region endpoints carry a **`1.1x` uplift** over `global`; long-context cliffs trigger strictly at **`> 200,000` (`gtTokens`)**. |
| **Anthropic Claude (Vertex & 1P)** | `cache_control: {"type": "ephemeral", "ttl": "1h"}` or `anthropic-beta: extended-cache-ttl-2025-04-11` (keep in Vertex beta allowlist!) enables `1h` cache writes. | `usage.cache_creation.ephemeral_5m_input_tokens` (`1.25x`) & `ephemeral_1h_input_tokens` (`2.0x`), `cache_read_input_tokens` (`0.1x`), `server_tool_use.web_search_requests`, `usage.service_tier`. When flat `cache_creation_input_tokens` is returned without breakdown, route via requested cache TTL (`1h` vs `5m`). | `> 200k` long-context triggers when **total input** (`input_tokens + cache_read + cache_creation`) exceeds `200,000`. Vertex single-region endpoints carry `1.1x` uplift over `global`. |
| **OpenAI** | SDKs default `service_tier: "auto"` (normalize to `"standard"` on request); `prompt_cache_retention: "24h"` has no cache-write fee. | Response `$.service_tier` (`default` `1.0x`, `priority`/`fast` `2.0x`, `flex` `0.5x`), `prompt_tokens_details.{cached_tokens,audio_tokens,image_tokens}`, `completion_tokens_details.{reasoning_tokens,audio_tokens,image_tokens}`, Responses API `output[].type === "web_search_call"`. | `completion_tokens` on OpenAI 1P is **inclusive** of `reasoning_tokens` (auto-detect additive vs. inclusive via `total_tokens >= prompt + completion + reasoning`). Strip `-YYYY-MM-DD` dated snapshots when looking up `model__*` shards. |
| **Azure OpenAI** | Regional deployment endpoint (`{resource}.openai.azure.com`). | Response header `x-ms-region` (e.g. `"West Europe"` → normalized `"westeurope"`) reports the actual serving datacenter. | Apply per-model `regions[region]` overrides or cross-cloud `provider__azure` regional multipliers (`eastus`/`global` `1.0x`, `westeurope`/`swedencentral` `1.1x`). |
| **AWS Bedrock** | Cross-region inference profile prefixes (`global.`, `us.`, `eu.`, `apac.`, `au.`) and `serviceTier: {"type": "reserved"}` (maps to PTU `$0` marginal). | Converse `usage` (`inputTokens` excludes cached tokens, same additive rule as Anthropic). | `global.` profiles carry ~`10%` savings (`0.9x`) vs. `us.`/`us-east-1` (`1.0x`), while `eu.`/`apac.`/`au.` carry `1.1x`. Detect cross-cloud serving (`billingProvider !== model.provider`) so Claude on Bedrock uses Bedrock's `us = 1.0x` baseline instead of Vertex's `1.1x`. |
| **xAI (Grok)** | OpenAI-compatible `/v1/chat/completions` & `/v1/responses`. | Standard OpenAI `usage`. | Long-context bracket triggers at **`>= 200,000` (`gteTokens`, inclusive)**; `us` regional endpoint `1.1x`, `priority` `2.0x`, `batch` `0.8x`. |
| **DeepSeek, Mistral & Cohere** | OpenAI-compatible `/v1/chat/completions`. | DeepSeek `usage.prompt_cache_hit_tokens`; Cohere v2 `usage.billed_units` (`input_tokens`, `output_tokens`, `search_units`). | DeepSeek peak (`1.0x`) is strictly `01:00–04:00` & `06:00–10:00 UTC` **Mon–Fri** (all other weekday hours & weekends `0.5x`). Normalize Mistral dated aliases (`mistral-large-2411`, `codestral-2508`) → `*-latest`. |

### Workflow: Onboarding a New Model into Apigee AI Gateway
1. **Check the provider's Models & Pricing links above** for the exact model ID, supported regions (`global` vs. regional), context brackets, service tiers, and USD / 1M token rates.
2. **Update the API Product** (`apigee_ctl.py product-get` → add a new single-entity `llmOperationGroup.operationConfigs[]` entry for the model, plus `routing.model.*` / `routing.tier.*` attributes if auto/tiered routing; keep total custom attributes `<= 18` by storing FinOps knobs in `finops.policy` → `apigee_ctl.py product-apply`).
3. **Update `rate_card.json` & hot-sync sharded KVM entries** (`python3 skills/apigee-ai-gateway/scripts/compile_rate_card.py --input rate_card.json --sync --org $ORG --env $ENV --kvm ai-gateway-config --prune`) — zero proxy redeployment needed, every shard stays under `2 KB` (vs Apigee X's `10 KB` KVM entry limit).
4. **Only edit the proxy bundle** when adding a **new wire protocol / provider target** (create dedicated buffered + `-stream-target` `TargetEndpoint`s and one conditional `<Flow>` per new custom route, then run `validate_bundle.py --strict`).
