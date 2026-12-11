#!/usr/bin/env python3
"""Scaffold a deployable Apigee X AI Gateway proxy bundle (stdlib only, no repo dependencies).

  python3 scaffold_ai_gateway.py --out ./ai-gateway-v1 --project my-proj [options]

Options:
  --name ai-gateway-v1          proxy name (also API product apiSource)
  --basepath /ai/v1
  --project PROJECT             GCP project hosting Vertex AI / Model Armor
  --model-location global       Vertex location for model calls
  --default-model gemini-3.6-flash
  --armor-region REGION         enable Model Armor (SUP + buffered SMR + SSE ContinuousScan SMR)
  --prompt-template NAME        Model Armor template for prompts   (default apigee-sanitize-user-prompt)
  --response-template NAME      Model Armor template for responses (default apigee-sanitize-model-response)
  --cache-region REGION         enable semantic cache (opt-in header x-use-cache: true; bypassed on SSE)
  --index-endpoint-host HOST    e.g. 123.asia-southeast1-456.vdb.vertexai.goog
  --index-endpoint-id ID  --deployed-index-id ID  --index-id ID
  --token-quota                 add LLMTokenQuota enforce + buffered/SSE count policies (product llmOperationGroup)
  --prompt-token-limit RATE     add PromptTokenLimit, e.g. 5000pm
  --claude                      add Anthropic-on-Vertex buffered + SSE targets (/models/claude-* and /v1/messages)
                                with Gemini<->Claude conversion, native Anthropic pass-through, and beta-header filtering
  --claude-model NAME           Claude model id put in the API product (default claude-haiku-5-5)
  --openai                      add OpenAI / Chat Completions buffered + SSE targets (/v1/chat/completions,
                                /openai/deployments/{model}/chat/completions, and GET /v1/models discovery)
  --analytics                   add 8-collector DataCapture policies (DC-ModelAnalytics + DC-FaultAnalytics)
  --cost                        add pre-flattened sharded KVM pricing (JS-PrepRateLookup + KVM-GetModelRates in
                                PostFlow/Request + shared jsc://CostEngine.js across buffered & SSE + dynamic regional
                                Vertex routing + rate_card.json & compiled rate_shards.json)
  --rate-card-kvm MAP           environment KVM map for sharded --cost (default ai-gateway-config; MAP:KEY also accepted)
  --budget                      add per-developer/app dollar spend caps (QC-EnforceBudgetLimit + RF-BudgetExceeded
                                + QC-DeductBudget + JS-BudgetStatus soft-warning headers; implies --cost)
  --fallback-model NAME         add automatic 429/5xx TargetEndpoint FaultRule fallback via ServiceCallout
                                (overridable per product via routing.fallback_model)
  --external-providers LIST     comma-separated direct non-Vertex providers: openai,anthropic-1p,mistral,deepseek,azure
                                (keys loaded from encrypted KVM into private.*; separate buffered + SSE targets)
  --provider-keys-kvm MAP       encrypted environment KVM map for --external-providers (default ai-gateway-provider-keys)
  --embeddings                  add POST {basepath}/v1/embeddings (OpenAI-compatible -> Vertex text-embedding-005)
  --embedding-model NAME        Vertex embedding model for --embeddings (default text-embedding-005)
  --responses                   add POST {basepath}/v1/responses (OpenAI Responses API mediation; implies --openai)
  --canary                      add product-driven weighted canary / A-B model splitting (routing.canary.rules)
  --trace-capture               add TraceCapture policy (TC-AIGatewayTrace) exporting AI telemetry to Cloud Trace / OTel
  --auto-route                  add auto-routing for Gemini (/models/auto:{generateContent|streamGenerateContent})
                                and (with --openai) OpenAI (/v1/chat/completions with "model":"auto" &
                                /openai/deployments/auto/chat/completions): classifier ServiceCallout picks
                                routing.model.<category> from API product (categories configurable per product)
  --router-model NAME           classifier model (default gemini-3.5-flash-lite)
  --router-categories SPEC      comma-separated routing categories (name or name:description; default
                                coding,deep_reasoning,simple,general; e.g. low,medium,high). Overridable at
                                runtime via API product attributes routing.categories / routing.category_descriptions
  --sse / --no-sse              enable (default) or disable Server-Sent Events streaming (:streamGenerateContent);
                                --no-sse rejects streaming requests explicitly with HTTP 501
  --default-format FMT          <ProxyOperationMode defaultFormat="...">LLM</ProxyOperationMode> envelope:
                                auto (default: OPENAI_CHAT_COMPLETIONS if --openai else GEMINI_GENERATE_CONTENT),
                                OPENAI_CHAT_COMPLETIONS, GEMINI_GENERATE_CONTENT, GEMINI_CHAT_COMPLETIONS,
                                ANTHROPIC_MESSAGES, or none (omit defaultFormat)
  --no-proxy-operation-mode     omit <ProxyOperationMode>LLM</ProxyOperationMode> (for pre-1-18-0-apigee-11 runtimes)
  --sse-keepalive SECONDS       add <KeepAlive interval="N">: keepalive</KeepAlive> inside <EventFlow><Response>
  --sse-error-event             add <ErrorEvent> inside <EventFlow><Response> for mid-stream failures/timeouts

Generated paths:
  POST {basepath}/models/{model}:generateContent         (buffered JSON; also /v1beta/models/... & /v1/models/...)
  POST {basepath}/models/{model}:streamGenerateContent   (SSE text/event-stream; ?alt=sse enforced upstream)
  POST {basepath}/v1/messages                            (with --claude: Anthropic Messages & SSE :streamRawPredict)
  POST {basepath}/v1/chat/completions                    (with --openai: OpenAI Chat Completions & SSE, incl. tools)
  POST {basepath}/v1/responses                           (with --responses: OpenAI Responses API mediation)
  POST {basepath}/v1/embeddings                          (with --embeddings: OpenAI-compatible embeddings on Vertex)
  GET  {basepath}/v1/models                              (with --openai: OpenAI/IDE model discovery)
  HEAD|GET {basepath}/api/hello                          (unauthenticated health probe for IDE/CLI clients)
Every response carries x-gateway-model / -provider / -streaming / -prompt-tokens / -cached-tokens /
-completion-tokens / -total-tokens / -cached (plus -cost-usd, -budget-*, -fallback*, -canary-bucket when enabled).
Also writes api_product.json with matching operationGroup + llmOperationGroup (and starter rate_card.json with --cost).
"""
import argparse
import json
import os
import sys
import textwrap

H = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--out", required=True)
    a.add_argument("--name", default="ai-gateway-v1")
    a.add_argument("--basepath", default="/ai/v1")
    a.add_argument("--project", required=True)
    a.add_argument("--model-location", default="global")
    a.add_argument("--default-model", default="gemini-3.6-flash")
    a.add_argument("--armor-region")
    a.add_argument("--prompt-template", default="apigee-sanitize-user-prompt")
    a.add_argument("--response-template", default="apigee-sanitize-model-response")
    a.add_argument("--cache-region")
    a.add_argument("--index-endpoint-host")
    a.add_argument("--index-endpoint-id")
    a.add_argument("--deployed-index-id", default="semantic_cache")
    a.add_argument("--index-id")
    a.add_argument("--token-quota", action="store_true")
    a.add_argument("--prompt-token-limit")
    a.add_argument("--claude", action="store_true")
    a.add_argument("--claude-model", default="claude-haiku-5-5")
    a.add_argument("--openai", action="store_true")
    a.add_argument("--analytics", action="store_true")
    a.add_argument("--cost", action="store_true")
    a.add_argument("--rate-card-kvm", default="ai-gateway-config")
    a.add_argument("--budget", action="store_true")
    a.add_argument("--fallback-model")
    a.add_argument("--external-providers", default="",
                   help="comma-separated subset of openai,anthropic-1p,mistral,deepseek,azure")
    a.add_argument("--provider-keys-kvm", default="ai-gateway-provider-keys")
    a.add_argument("--embeddings", action="store_true")
    a.add_argument("--embedding-model", default="text-embedding-005")
    a.add_argument("--responses", action="store_true")
    a.add_argument("--canary", action="store_true")
    a.add_argument("--trace-capture", action="store_true")
    a.add_argument("--auto-route", action="store_true")
    a.add_argument("--router-model", default="gemini-3.5-flash-lite")
    a.add_argument("--router-categories",
                   help="comma-separated categories (name or name:description), e.g. low,medium,high")
    sse_group = a.add_mutually_exclusive_group()
    sse_group.add_argument("--sse", action="store_true", help="enable SSE streaming (default)")
    sse_group.add_argument("--no-sse", action="store_true", help="disable SSE streaming (return HTTP 501)")
    a.add_argument("--default-format", default="auto",
                   choices=["auto", "OPENAI_CHAT_COMPLETIONS", "GEMINI_GENERATE_CONTENT",
                            "GEMINI_CHAT_COMPLETIONS", "ANTHROPIC_MESSAGES", "none"])
    a.add_argument("--no-proxy-operation-mode", action="store_true")
    a.add_argument("--sse-keepalive", type=int, default=0,
                   help="SSE <KeepAlive interval='N'> seconds inside <EventFlow><Response> (1-18-0-apigee-11+)")
    a.add_argument("--sse-error-event", action="store_true",
                   help="add <ErrorEvent> inside <EventFlow><Response> (1-18-0-apigee-11+)")
    o = a.parse_args()
    if o.sse_keepalive < 0:
        a.error("--sse-keepalive must be a positive integer")
    if o.cache_region and not (o.index_endpoint_host and o.index_endpoint_id and o.index_id):
        a.error("--cache-region needs --index-endpoint-host, --index-endpoint-id and --index-id")
    if o.budget:
        o.cost = True
    if o.responses:
        o.openai = True
    kvm_map = o.rate_card_kvm.split(":", 1)[0]
    valid_ext = ("openai", "anthropic-1p", "mistral", "deepseek", "azure")
    ext_providers = [p.strip().lower() for p in (o.external_providers or "").split(",") if p.strip()]
    bad_ext = [p for p in ext_providers if p not in valid_ext]
    if bad_ext:
        a.error(f"unknown --external-providers {bad_ext}; choose from {', '.join(valid_ext)}")
    if ext_providers:
        o.openai = True
    default_cat_descs = {
        "coding": "writing, reviewing, or debugging code",
        "deep_reasoning": "multi-step analysis, math, architecture, or planning",
        "simple": "short factual Q&A, formatting, or chit-chat",
        "general": "everything else",
    }
    if o.router_categories:
        router_cats, router_descs = [], {}
        for item in o.router_categories.split(","):
            item = item.strip()
            if not item:
                continue
            if ":" in item:
                cname, cdesc = item.split(":", 1)
                cname, cdesc = cname.strip(), cdesc.strip()
            else:
                cname, cdesc = item, ""
            if cname and cname not in router_cats:
                router_cats.append(cname)
                if cdesc:
                    router_descs[cname] = cdesc
        if not router_cats:
            a.error("--router-categories must contain at least one category name")
        fallback_cat = "general" if "general" in router_cats else router_cats[-1]
    else:
        router_cats = ["coding", "deep_reasoning", "simple", "general"]
        router_descs = dict(default_cat_descs)
        fallback_cat = "general"
    sse = not o.no_sse
    vertex_host = "aiplatform.googleapis.com" if o.model_location == "global" else f"{o.model_location}-aiplatform.googleapis.com"

    P = {}  # policy name -> xml
    pre, flows_extra, post, tgt_pre = [], [], [], []
    NOT_OPT = 'request.verb != "OPTIONS"'
    IS_HELLO = '(proxy.pathsuffix = "/api/hello") and (request.verb = "HEAD" or request.verb = "GET")'
    NOT_PUBLIC = f'({NOT_OPT}) and !({IS_HELLO})'
    NOT_STREAM = 'flow.is_streaming != "true"'
    CACHE_ON = '(request.header.x-use-cache = "true")'
    CACHE_ELIGIBLE = f'{CACHE_ON} and ({NOT_STREAM})' if sse else CACHE_ON
    DONE_SSE_EVENT = 'flow.stream_done = "true"'

    P["CORS-Headers"] = """<CORS continueOnError="false" enabled="true" name="CORS-Headers">
  <AllowOrigins>{request.header.origin}</AllowOrigins>
  <AllowMethods>GET, POST, HEAD, OPTIONS</AllowMethods>
  <AllowHeaders>origin, accept, content-type, authorization, api-key, x-api-key, x-apikey, x-goog-api-key, anthropic-version, anthropic-beta, x-use-cache</AllowHeaders>
  <ExposeHeaders>*</ExposeHeaders>
  <MaxAge>3628800</MaxAge>
  <GeneratePreflightResponse>true</GeneratePreflightResponse>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</CORS>"""
    P["AM-HealthOk"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-HealthOk">
  <Set>
    <Payload contentType="application/json">{"status":"ok"}</Payload>
    <StatusCode>200</StatusCode>
  </Set>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <AssignTo createNew="false" transport="http" type="response"/>
</AssignMessage>"""
    P["EV-ExtractAPIKey"] = """<ExtractVariables continueOnError="true" enabled="true" name="EV-ExtractAPIKey">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <!-- Evaluated top-to-bottom: explicit API key headers override Authorization so callers can pass
       Authorization: Bearer <GCP identity JWT> alongside x-apikey / x-api-key / x-goog-api-key -->
  <Header name="Authorization">
    <Pattern ignoreCase="true">Bearer {apiKey}</Pattern>
  </Header>
  <Header name="api-key">
    <Pattern>{apiKey}</Pattern>
  </Header>
  <Header name="x-api-key">
    <Pattern>{apiKey}</Pattern>
  </Header>
  <Header name="x-apikey">
    <Pattern>{apiKey}</Pattern>
  </Header>
  <Header name="x-goog-api-key">
    <Pattern>{apiKey}</Pattern>
  </Header>
  <QueryParam name="api-key">
    <Pattern>{apiKey}</Pattern>
  </QueryParam>
  <Source clearPayload="false">request</Source>
  <VariablePrefix>flow</VariablePrefix>
</ExtractVariables>"""
    P["EV-RequestDetails"] = """<ExtractVariables continueOnError="true" enabled="true" name="EV-RequestDetails">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <URIPath>
    <Pattern ignoreCase="true">/v1beta/models/{model}:streamGenerateContent</Pattern>
    <Pattern ignoreCase="true">/v1beta/models/{model}:generateContent</Pattern>
    <Pattern ignoreCase="true">/v1/models/{model}:streamGenerateContent</Pattern>
    <Pattern ignoreCase="true">/v1/models/{model}:generateContent</Pattern>
    <Pattern ignoreCase="true">/models/{model}:streamGenerateContent</Pattern>
    <Pattern ignoreCase="true">/models/{model}:generateContent</Pattern>
    <Pattern ignoreCase="true">/v1/models/{model}:streamRawPredict</Pattern>
    <Pattern ignoreCase="true">/v1/models/{model}:rawPredict</Pattern>
    <Pattern ignoreCase="true">/models/{model}:streamRawPredict</Pattern>
    <Pattern ignoreCase="true">/models/{model}:rawPredict</Pattern>
    <Pattern ignoreCase="true">/openai/deployments/{model}/chat/completions</Pattern>
  </URIPath>
  <Source clearPayload="false">request</Source>
  <VariablePrefix>flow</VariablePrefix>
</ExtractVariables>"""
    P["JS-ExtractPrompt"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-ExtractPrompt">
  <ResourceURL>jsc://ExtractPrompt.js</ResourceURL>
</Javascript>"""
    P["VA-VerifyAPIKey"] = """<VerifyAPIKey continueOnError="false" enabled="true" name="VA-VerifyAPIKey">
  <APIKey ref="flow.apiKey"/>
</VerifyAPIKey>"""
    P["AM-RemoveAuthorization"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-RemoveAuthorization">
  <!-- Strip client auth & gateway-internal routing headers; preserve upstream provider headers
       (e.g. X-Vertex-AI-LLM-Request-Type, X-Vertex-AI-LLM-Shared-Request-Type, anthropic-beta). -->
  <Remove>
    <Headers>
      <Header name="Authorization"/>
      <Header name="api-key"/>
      <Header name="x-api-key"/>
      <Header name="x-apikey"/>
      <Header name="x-goog-api-key"/>
      <Header name="x-gateway-region"/>
      <Header name="x-vertex-region"/>
      <Header name="x-gateway-service-tier"/>
    </Headers>
  </Remove>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <AssignTo createNew="false" transport="http" type="request"/>
</AssignMessage>"""
    P["AM-InitCacheStatus"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-InitCacheStatus">
  <AssignVariable><Name>flow.cached</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>flow.cacheStatus</Name><Value>DISABLED</Value></AssignVariable>
  <AssignVariable><Name>flow.target_provider</Name><Value>google</Value></AssignVariable>
  <AssignVariable><Name>flow.vertex_location</Name><Value>{o.model_location}</Value></AssignVariable>
  <AssignVariable><Name>flow.vertex_host</Name><Value>{vertex_host}</Value></AssignVariable>
  <AssignVariable>
    <Name>flow.userEmail</Name>
    <Ref>verifyapikey.VA-VerifyAPIKey.developer.email</Ref>
    <Value>anonymous</Value>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
    pre += [("CORS-Headers", NOT_OPT), ("EV-ExtractAPIKey", NOT_PUBLIC), ("EV-RequestDetails", NOT_PUBLIC),
            ("JS-ExtractPrompt", NOT_PUBLIC), ("VA-VerifyAPIKey", NOT_PUBLIC)]

    if not sse:
        P["RF-StreamingNotSupported"] = """<RaiseFault continueOnError="false" enabled="true" name="RF-StreamingNotSupported">
  <FaultResponse>
    <Set>
      <Payload contentType="application/json">{"error":{"code":501,"status":"UNIMPLEMENTED","message":"SSE streaming is disabled on this gateway. Call :generateContent instead."}}</Payload>
      <StatusCode>501</StatusCode>
      <ReasonPhrase>Not Implemented</ReasonPhrase>
    </Set>
  </FaultResponse>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</RaiseFault>"""
        pre.append(("RF-StreamingNotSupported", f'{NOT_PUBLIC} and flow.is_streaming = "true"'))

    if o.armor_region:
        P["SUP-UserPrompt"] = f"""<SanitizeUserPrompt async="false" continueOnError="false" enabled="true" name="SUP-UserPrompt">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <ModelArmor>
    <TemplateName>projects/{o.project}/locations/{o.armor_region}/templates/{o.prompt_template}</TemplateName>
  </ModelArmor>
  <UserPromptSource>{{flow.userPrompt}}</UserPromptSource>
</SanitizeUserPrompt>"""
        pre.append(("SUP-UserPrompt", f'{NOT_PUBLIC} and flow.userPrompt != null and flow.userPrompt != ""'))
    if o.prompt_token_limit:
        P["PTL-PromptTokenLimit"] = f"""<PromptTokenLimit continueOnError="false" enabled="true" name="PTL-PromptTokenLimit">
  <Properties/>
  <UserPromptSource>{{flow.userPrompt}}</UserPromptSource>
  <Identifier ref="verifyapikey.VA-VerifyAPIKey.client_id"/>
  <Rate>{o.prompt_token_limit}</Rate>
  <UseEffectiveCount>true</UseEffectiveCount>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</PromptTokenLimit>"""
        pre.append(("PTL-PromptTokenLimit", f'{NOT_PUBLIC} and flow.userPrompt != null and flow.userPrompt != ""'))
    pre += [("AM-RemoveAuthorization", NOT_PUBLIC), ("AM-InitCacheStatus", NOT_PUBLIC)]
    if o.budget:
        budget_common = """  <Identifier ref="verifyapikey.VA-VerifyAPIKey.developer.id"/>
  <Allow count="100000000" countRef="verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.limit"/>
  <Interval ref="verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.interval">1</Interval>
  <TimeUnit ref="verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.timeunit">month</TimeUnit>
  <StartTime>2025-01-01 00:00:00</StartTime>
  <Distributed>true</Distributed>
  <Synchronous>true</Synchronous>
  <SharedName>developer-budget-counter</SharedName>"""
        P["QC-EnforceBudgetLimit"] = f"""<Quota continueOnError="true" enabled="true" name="QC-EnforceBudgetLimit" type="calendar">
  <!-- Dollar spend cap in micro-dollars (1 USD = 1,000,000 micros). Paired with RF-BudgetExceeded + QC-DeductBudget. -->
{budget_common}
  <EnforceOnly>true</EnforceOnly>
</Quota>"""
        P["RF-BudgetExceeded"] = """<RaiseFault continueOnError="false" enabled="true" name="RF-BudgetExceeded">
  <FaultResponse>
    <Set>
      <StatusCode>429</StatusCode>
      <ReasonPhrase>Too Many Requests</ReasonPhrase>
      <Payload contentType="application/json" variablePrefix="@" variableSuffix="#">{"error":{"code":"budget.exceeded","status":429,"message":"Developer/team AI dollar budget exceeded for the current billing window.","requestId":"@messageid#"}}</Payload>
    </Set>
  </FaultResponse>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</RaiseFault>"""
        P["QC-DeductBudget"] = f"""<Quota continueOnError="true" enabled="true" name="QC-DeductBudget" type="calendar">
{budget_common}
  <Weight ref="flow.tx_cost_micros"/>
</Quota>"""
        P["JS-BudgetStatus"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-BudgetStatus">
  <ResourceURL>jsc://BudgetStatus.js</ResourceURL>
</Javascript>"""
        pre.append(("QC-EnforceBudgetLimit", NOT_PUBLIC))
        pre.append(("RF-BudgetExceeded",
                    f"{NOT_PUBLIC} and ratelimit.QC-EnforceBudgetLimit.failed = true and ratelimit.QC-EnforceBudgetLimit.exceed.count > 0"))
    post_req = []
    if o.cost:
        P["JS-PrepRateLookup"] = f"""<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-PrepRateLookup">
  <Properties>
    <Property name="defaultRegion">{o.model_location}</Property>
  </Properties>
  <ResourceURL>jsc://PrepRateLookup.js</ResourceURL>
</Javascript>"""
        P["KVM-GetModelRates"] = f"""<KeyValueMapOperations continueOnError="true" enabled="true" name="KVM-GetModelRates" mapIdentifier="{kvm_map}">
  <!-- Pre-flattened O(1) sharded KVM pricing lookup (L1-cached in memory for 300s).
       Runs in ProxyEndpoint PostFlow Request (after /auto, canary, & embeddings resolve final model/region)
       so both buffered PostFlow and SSE <EventFlow> have shards in memory without using an EventFlow slot. -->
  <Scope>environment</Scope>
  <ExpiryTimeInSecs>300</ExpiryTimeInSecs>
  <Get assignTo="flow.rate_shard_model">
    <Key>
      <Parameter ref="flow.kvm_key_model"/>
    </Key>
  </Get>
  <Get assignTo="flow.rate_shard_provider">
    <Key>
      <Parameter ref="flow.kvm_key_provider"/>
    </Key>
  </Get>
  <Get assignTo="flow.rate_shard_defaults">
    <Key>
      <Parameter>rate__defaults</Parameter>
    </Key>
  </Get>
</KeyValueMapOperations>"""
        rate_cond = 'request.verb = "POST" and !(proxy.pathsuffix JavaRegex "^.*(:countTokens|/count_tokens)$")'
        post_req += [("JS-PrepRateLookup", rate_cond), ("KVM-GetModelRates", rate_cond)]

    if ext_providers:
        ext_gets = []
        ext_key_map = {
            "openai": [("private.provider_openai_key", "openai-api-key")],
            "anthropic-1p": [("private.provider_anthropic_key", "anthropic-api-key")],
            "mistral": [("private.provider_mistral_key", "mistral-api-key")],
            "deepseek": [("private.provider_deepseek_key", "deepseek-api-key")],
            "azure": [("private.provider_azure_key", "azure-api-key"),
                      ("private.provider_azure_host", "azure-endpoint-host")],
        }
        for ep in ext_providers:
            for var_name, kname in ext_key_map[ep]:
                ext_gets.append(f"""  <Get assignTo="{var_name}">
    <Key><Parameter>{kname}</Parameter></Key>
  </Get>""")
        P["KVM-GetExternalProviderKeys"] = f"""<KeyValueMapOperations continueOnError="true" enabled="true" name="KVM-GetExternalProviderKeys" mapIdentifier="{o.provider_keys_kvm}">
  <!-- Seed encrypted keys out of band via apigee_ctl.py kvm-put into {o.provider_keys_kvm} -->
  <Scope>environment</Scope>
  <ExpiryTimeInSecs>300</ExpiryTimeInSecs>
{chr(10).join(ext_gets)}
</KeyValueMapOperations>"""
        pre.append(("KVM-GetExternalProviderKeys", NOT_PUBLIC))

    if o.canary:
        P["JS-CanarySplit"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-CanarySplit">
  <ResourceURL>jsc://CanarySplit.js</ResourceURL>
</Javascript>"""
        pre.append(("JS-CanarySplit", f'{NOT_PUBLIC} and (request.verb = "POST")'))

    if o.openai:
        P["AM-PrepOpenAI"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-PrepOpenAI">
  <AssignVariable><Name>flow.target_provider</Name><Value>openai</Value></AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        pre.append((
            "AM-PrepOpenAI",
            f'{NOT_PUBLIC} and ((proxy.pathsuffix JavaRegex "^(/v1)?/chat/completions$") '
            f'or (proxy.pathsuffix JavaRegex "^(/v1)?/responses$") '
            f'or (proxy.pathsuffix JavaRegex "^/openai/deployments/[^/]+/chat/completions$"))',
        ))

    if o.claude:
        P["AM-PrepClaude"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-PrepClaude">
  <AssignVariable><Name>flow.target_provider</Name><Value>anthropic</Value></AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        pre.append((
            "AM-PrepClaude",
            f'{NOT_PUBLIC} and ((proxy.pathsuffix JavaRegex "^(/v1beta|/v1)?/models/claude.*") '
            f'or (proxy.pathsuffix JavaRegex "^(/v1)?/messages(/count_tokens)?$") '
            f'or (flow.model JavaRegex "^claude.*"))',
        ))

    if ext_providers:
        P["JS-SelectExternalProvider"] = f"""<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-SelectExternalProvider">
  <Properties>
    <Property name="enabledProviders">{','.join(ext_providers)}</Property>
  </Properties>
  <ResourceURL>jsc://SelectExternalProvider.js</ResourceURL>
</Javascript>"""
        pre.append(("JS-SelectExternalProvider", f'{NOT_PUBLIC} and (request.verb = "POST")'))

    auto_steps = []
    if o.auto_route:
        def xml_esc(s):
            return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        cats_csv = ",".join(router_cats)
        descs_json = xml_esc(json.dumps(router_descs))
        P["JS-PrepRouterRequest"] = f"""<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-PrepRouterRequest">
  <Properties>
    <Property name="categories">{xml_esc(cats_csv)}</Property>
    <Property name="categoryDescriptions">{descs_json}</Property>
  </Properties>
  <ResourceURL>jsc://PrepRouterRequest.js</ResourceURL>
</Javascript>"""
        P["SC-ModelRouter"] = f"""<ServiceCallout continueOnError="true" enabled="true" name="SC-ModelRouter">
  <!-- Classifier call. continueOnError: on failure JS-AutoRouting falls back to routing.model.{fallback_cat} -->
  <Request clearPayload="true" variable="routerRequest">
    <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
    <Set>
      <Headers>
        <Header name="Content-Type">application/json</Header>
      </Headers>
      <Verb>POST</Verb>
      <Payload contentType="application/json">{{flow.routerBody}}</Payload>
    </Set>
  </Request>
  <Response>routerResponse</Response>
  <HTTPTargetConnection>
    <Properties>
      <Property name="io.timeout.millis">3000</Property>
    </Properties>
    <Authentication>
      <GoogleAccessToken>
        <Scopes>
          <Scope>https://www.googleapis.com/auth/cloud-platform</Scope>
        </Scopes>
      </GoogleAccessToken>
    </Authentication>
    <URL>https://aiplatform.googleapis.com/v1/projects/{o.project}/locations/global/publishers/google/models/{o.router_model}:generateContent</URL>
  </HTTPTargetConnection>
</ServiceCallout>"""
        P["JS-AutoRouting"] = f"""<Javascript continueOnError="false" enabled="true" timeLimit="200" name="JS-AutoRouting">
  <Properties>
    <Property name="defaultModel">{o.default_model}</Property>
    <Property name="categories">{xml_esc(cats_csv)}</Property>
    <Property name="fallbackCategory">{xml_esc(fallback_cat)}</Property>
  </Properties>
  <ResourceURL>jsc://AutoRouting.js</ResourceURL>
</Javascript>"""
        auto_steps = ["JS-PrepRouterRequest", "SC-ModelRouter", "JS-AutoRouting"]

    if o.cache_region:
        P["AM-SetCacheHitExpected"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-SetCacheHitExpected">
  <AssignVariable><Name>flow.cached</Name><Value>true</Value></AssignVariable>
  <AssignVariable><Name>flow.cacheStatus</Name><Value>HIT</Value></AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        P["AM-SetCacheMiss"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-SetCacheMiss">
  <!-- Runs in the TargetEndpoint PreFlow, which a semantic-cache hit never reaches -->
  <AssignVariable><Name>flow.cached</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>flow.cacheStatus</Name><Value>MISS</Value></AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        r = o.cache_region
        P["SCL-Semantic-Cache-Lookup"] = f"""<SemanticCacheLookup async="false" continueOnError="true" enabled="true" name="SCL-Semantic-Cache-Lookup">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <UserPromptSource>{{flow.userPrompt}}</UserPromptSource>
  <Embeddings>
    <VertexAI>
      <URL>https://{r}-aiplatform.googleapis.com/v1/projects/{o.project}/locations/{r}/publishers/google/models/text-embedding-005:predict</URL>
    </VertexAI>
  </Embeddings>
  <SimilaritySearch>
    <VertexAI>
      <URL>https://{o.index_endpoint_host}/v1/projects/{o.project}/locations/{r}/indexEndpoints/{o.index_endpoint_id}:findNeighbors</URL>
      <DeployedIndexID>{o.deployed_index_id}</DeployedIndexID>
      <Threshold>0.95</Threshold>
    </VertexAI>
  </SimilaritySearch>
</SemanticCacheLookup>"""
        P["SCP-Semantic-Cache-Populate"] = f"""<SemanticCachePopulate async="false" continueOnError="true" enabled="true" name="SCP-Semantic-Cache-Populate">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <SimilaritySearch>
    <VertexAI>
      <URL>https://{r}-aiplatform.googleapis.com/v1/projects/{o.project}/locations/{r}/indexes/{o.index_id}:upsertDatapoints</URL>
    </VertexAI>
  </SimilaritySearch>
  <TTLInSeconds>180</TTLInSeconds>
</SemanticCachePopulate>"""
        pre += [("AM-SetCacheHitExpected", f"{NOT_PUBLIC} and {CACHE_ELIGIBLE}"),
                ("SCL-Semantic-Cache-Lookup", f"{NOT_PUBLIC} and {CACHE_ELIGIBLE}")]
        tgt_pre.append(("AM-SetCacheMiss", CACHE_ON))

    if o.token_quota:
        common = """  <Allow count="1000" countRef="verifyapikey.VA-VerifyAPIKey.apiproduct.developer.llmQuota.limit"/>
  <Interval ref="verifyapikey.VA-VerifyAPIKey.apiproduct.developer.llmQuota.interval">1</Interval>
  <TimeUnit ref="verifyapikey.VA-VerifyAPIKey.apiproduct.developer.llmQuota.timeunit">minute</TimeUnit>
  <Distributed>true</Distributed>
  <Synchronous>true</Synchronous>
  <!-- Identifier, LLMModelSource and SharedName MUST be identical in all LTQ policies -->
  <Identifier ref="verifyapikey.VA-VerifyAPIKey.client_id"/>"""
        P["LTQ-TokenEnforce"] = f"""<LLMTokenQuota continueOnError="false" enabled="true" name="LTQ-TokenEnforce" type="rollingwindow">
{common}
  <LLMModelSource>{{flow.quota_model}}</LLMModelSource>
  <EnforceOnly>true</EnforceOnly>
  <SharedName>common-counter</SharedName>
</LLMTokenQuota>"""
        P["LTQ-TokenCount"] = f"""<LLMTokenQuota continueOnError="true" enabled="true" name="LTQ-TokenCount" type="rollingwindow">
{common}
  <LLMTokenUsageSource>{{firstnonnull(flow.totalTokenCount,jsonPath('$.usageMetadata.totalTokenCount',response.content,true))}}</LLMTokenUsageSource>
  <LLMModelSource>{{flow.quota_model}}</LLMModelSource>
  <CountOnly>true</CountOnly>
  <SharedName>common-counter</SharedName>
</LLMTokenQuota>"""
        if sse:
            P["LTQ-TokenCountSSE"] = f"""<LLMTokenQuota continueOnError="true" enabled="true" name="LTQ-TokenCountSSE" type="rollingwindow">
{common}
  <LLMTokenUsageSource>{{firstnonnull(flow.totalTokenCount,jsonPath('$.usageMetadata.totalTokenCount',response.event.current.data,false))}}</LLMTokenUsageSource>
  <LLMModelSource>{{flow.quota_model}}</LLMModelSource>
  <CountOnly>true</CountOnly>
  <SharedName>common-counter</SharedName>
</LLMTokenQuota>"""

    models = [o.default_model] + ([o.claude_model] if o.claude else []) + (["auto"] if o.auto_route else [])
    if o.embeddings and o.embedding_model not in models:
        models.append(o.embedding_model)
    ext_sample_models = {
        "openai": ("openai/gpt-5.4", "openai"),
        "anthropic-1p": ("anthropic-1p/claude-sonnet-5-5", "anthropic"),
        "mistral": ("mistral/mistral-large-latest", "mistral"),
        "deepseek": ("deepseek/deepseek-chat", "deepseek"),
        "azure": ("azure/gpt-5-deployment", "azure-openai"),
    }
    IS_LIST_MODELS = 'request.verb = "GET" and (proxy.pathsuffix = "/v1/models" or proxy.pathsuffix = "/models")'
    # flows_extra entries: (name, req_steps, resp_steps, condition)
    flows_extra.append(("HealthProbe", [], [("AM-HealthOk", None)], IS_HELLO))
    if o.openai:
        cards = [{"id": m, "object": "model", "owned_by": "vertex-ai"} for m in models]
        for ep in ext_providers:
            mid, owner = ext_sample_models[ep]
            cards.append({"id": mid, "object": "model", "owned_by": owner})
        model_cards = json.dumps({"object": "list", "data": cards})
        P["AM-ListModels"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-ListModels">
  <Set>
    <Payload contentType="application/json">{model_cards}</Payload>
    <StatusCode>200</StatusCode>
  </Set>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <AssignTo createNew="false" transport="http" type="response"/>
</AssignMessage>"""
        flows_extra.append(("ListModels", [], [("AM-ListModels", None)], IS_LIST_MODELS))

    # Conditional flows run only on a semantic-cache miss (a lookup hit short-circuits after the PreFlow).
    # Only the FIRST matching conditional flow runs, so specific endpoints (embeddings, responses, /auto)
    # must come before the generic inference flow, and each flow carries its own enforcement steps.
    ltq = [(p, None) for p in (["LTQ-TokenEnforce"] if o.token_quota else [])]
    auto_step_pairs = [(p, None) for p in auto_steps]
    if o.embeddings:
        P["AM-PrepEmbeddings"] = """<AssignMessage continueOnError="false" enabled="true" name="AM-PrepEmbeddings">
  <AssignVariable><Name>flow.target_provider</Name><Value>embeddings</Value></AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        flows_extra.append((
            "EmbeddingsFlow",
            [("AM-PrepEmbeddings", None)],
            [],
            f'{NOT_PUBLIC} and (request.verb = "POST") and (proxy.pathsuffix JavaRegex "^(/v1)?/embeddings$")',
        ))
    if o.responses:
        P["JS-PrepResponses"] = f"""<Javascript continueOnError="false" enabled="true" timeLimit="200" name="JS-PrepResponses">
  <Properties>
    <Property name="defaultModel">{o.default_model}</Property>
  </Properties>
  <ResourceURL>jsc://PrepResponses.js</ResourceURL>
</Javascript>"""
        P["JS-FormatResponses"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-FormatResponses">
  <ResourceURL>jsc://FormatResponses.js</ResourceURL>
</Javascript>"""
        resp_req = [("JS-PrepResponses", None)] + ltq
        if o.auto_route:
            resp_req += [(p, 'flow.quota_model = "auto"') for p in auto_steps]
        flows_extra.append((
            "ResponsesFlow",
            resp_req,
            [],
            f'{NOT_PUBLIC} and (request.verb = "POST") and (proxy.pathsuffix JavaRegex "^(/v1)?/responses$")',
        ))
    if o.auto_route:
        flows_extra.append(("AutoRoutingFlow", ltq + auto_step_pairs, [],
                            f'{NOT_PUBLIC} and proxy.pathsuffix JavaRegex "^(/v1beta|/v1)?/models/auto:.*"'))
        if o.openai:
            # Separate conditional <Flow> per OpenAI-style auto-routing endpoint (one <Flow> per route)
            flows_extra.append((
                "OpenAIAutoRoutingFlow",
                ltq + auto_step_pairs,
                [],
                f'{NOT_PUBLIC} and (proxy.pathsuffix JavaRegex "^(/v1)?/chat/completions$") and (flow.quota_model = "auto")',
            ))
            flows_extra.append((
                "AzureOpenAIAutoRoutingFlow",
                ltq + auto_step_pairs,
                [],
                f'{NOT_PUBLIC} and (proxy.pathsuffix MatchesPath "/openai/deployments/auto/chat/completions")',
            ))
    if ltq:
        flows_extra.append((
            "LLMTokenQuotaFlow",
            ltq,
            [],
            f'{NOT_PUBLIC} and (request.verb = "POST") and !(proxy.pathsuffix JavaRegex "^.*(:countTokens|/count_tokens)$")',
        ))

    buffered_200 = f"response.status.code = 200 and {NOT_STREAM}" if sse else "response.status.code = 200"
    P["EV-ModelResponse"] = """<ExtractVariables continueOnError="true" enabled="true" name="EV-ModelResponse">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <JSONPayload>
    <!-- never name a variable "model" here: it would overwrite flow.model mid-flow -->
    <Variable name="responseModelVersion"><JSONPath>$.modelVersion</JSONPath></Variable>
    <Variable name="vertexTrafficType"><JSONPath>$.usageMetadata.trafficType</JSONPath></Variable>
    <Variable name="promptTokenCount"><JSONPath>$.usageMetadata.promptTokenCount</JSONPath></Variable>
    <Variable name="cachedTokenCount"><JSONPath>$.usageMetadata.cachedContentTokenCount</JSONPath></Variable>
    <Variable name="candidatesTokenCount"><JSONPath>$.usageMetadata.candidatesTokenCount</JSONPath></Variable>
    <Variable name="thoughtsTokenCount"><JSONPath>$.usageMetadata.thoughtsTokenCount</JSONPath></Variable>
    <Variable name="totalTokenCount"><JSONPath>$.usageMetadata.totalTokenCount</JSONPath></Variable>
    <Variable name="responseText"><JSONPath>$.candidates[0].content.parts[0].text</JSONPath></Variable>
  </JSONPayload>
  <Source clearPayload="false">response</Source>
  <VariablePrefix>flow</VariablePrefix>
</ExtractVariables>"""
    post.append(("EV-ModelResponse", buffered_200))
    if o.openai:
        P["EV-OpenAIResponse"] = """<ExtractVariables continueOnError="true" enabled="true" name="EV-OpenAIResponse">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <JSONPayload>
    <Variable name="responseModelVersion"><JSONPath>$.model</JSONPath></Variable>
    <Variable name="respServiceTier"><JSONPath>$.service_tier</JSONPath></Variable>
    <Variable name="promptTokenCount"><JSONPath>$.usage.prompt_tokens</JSONPath></Variable>
    <Variable name="cachedTokenCount"><JSONPath>$.usage.prompt_tokens_details.cached_tokens</JSONPath></Variable>
    <Variable name="deepseekCacheHitTokens"><JSONPath>$.usage.prompt_cache_hit_tokens</JSONPath></Variable>
    <Variable name="audioInputTokenCount"><JSONPath>$.usage.prompt_tokens_details.audio_tokens</JSONPath></Variable>
    <Variable name="imageInputTokenCount"><JSONPath>$.usage.prompt_tokens_details.image_tokens</JSONPath></Variable>
    <Variable name="candidatesTokenCount"><JSONPath>$.usage.completion_tokens</JSONPath></Variable>
    <Variable name="thoughtsTokenCount"><JSONPath>$.usage.completion_tokens_details.reasoning_tokens</JSONPath></Variable>
    <Variable name="audioOutputTokenCount"><JSONPath>$.usage.completion_tokens_details.audio_tokens</JSONPath></Variable>
    <Variable name="imageOutputTokenCount"><JSONPath>$.usage.completion_tokens_details.image_tokens</JSONPath></Variable>
    <Variable name="totalTokenCount"><JSONPath>$.usage.total_tokens</JSONPath></Variable>
    <Variable name="responseText"><JSONPath>$.choices[0].message.content</JSONPath></Variable>
  </JSONPayload>
  <Source clearPayload="false">response</Source>
  <VariablePrefix>flow</VariablePrefix>
</ExtractVariables>"""
        post.append(("EV-OpenAIResponse", f'{buffered_200} and (flow.target_provider = "openai" or flow.target_provider StartsWith "ext-")'))
    if o.cost:
        if o.fallback_model:
            fb_rate_cond = f'{buffered_200} and flow.fallback_used = "true"'
            post.append(("JS-PrepRateLookup", fb_rate_cond))
            post.append(("KVM-GetModelRates", fb_rate_cond))
        P["JS-CalculateCost"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-CalculateCost">
  <IncludeURL>jsc://CostEngine.js</IncludeURL>
  <ResourceURL>jsc://CalculateCost.js</ResourceURL>
</Javascript>"""
        post.append(("JS-CalculateCost", buffered_200))
    if o.budget:
        post.append(("QC-DeductBudget",
                     f'{buffered_200} and flow.cached != "true" and flow.tx_cost_micros != null and flow.tx_cost_micros != "0"'))
        post.append(("JS-BudgetStatus", buffered_200))
    if o.token_quota:
        post.append(("LTQ-TokenCount",
                     f'{buffered_200} and flow.cached != "true" and !(proxy.pathsuffix JavaRegex "^.*(:countTokens|/count_tokens)$")'))
    if o.cache_region:
        post.append(("SCP-Semantic-Cache-Populate",
                     f'response.status.code = 200 and {CACHE_ELIGIBLE} and flow.cached != "true"'))
    if o.armor_region:
        P["SMR-SanitizeModelResponse"] = f"""<SanitizeModelResponse async="false" continueOnError="true" enabled="true" name="SMR-SanitizeModelResponse">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <ModelArmor>
    <TemplateName>projects/{o.project}/locations/{o.armor_region}/templates/{o.response_template}</TemplateName>
  </ModelArmor>
  <LLMResponseSource>{{firstnonnull(flow.responseText,jsonPath('$.candidates[-1].content.parts',response.content,true))}}</LLMResponseSource>
</SanitizeModelResponse>"""
        post.append(("SMR-SanitizeModelResponse", buffered_200))
        if sse:
            P["SMR-SanitizeModelResponseSSE"] = f"""<SanitizeModelResponse async="false" continueOnError="false" enabled="true" name="SMR-SanitizeModelResponseSSE">
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <ModelArmor>
    <TemplateName>projects/{o.project}/locations/{o.armor_region}/templates/{o.response_template}</TemplateName>
  </ModelArmor>
  <LLMResponseSource>{{firstnonnull(flow.currentChunkText,jsonPath('$.candidates[-1].content.parts[-1].text',response.event.current.data,true))}}</LLMResponseSource>
  <ContinuousScan>true</ContinuousScan>
</SanitizeModelResponse>"""
    if o.analytics:
        P["DC-ModelAnalytics"] = """<DataCapture continueOnError="true" enabled="true" name="DC-ModelAnalytics">
  <DisplayName>DC-ModelAnalytics</DisplayName>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <Capture>
    <DataCollector>dc_user_email</DataCollector>
    <Collect ref="flow.userEmail" default="anonymous"/>
  </Capture>
  <Capture>
    <DataCollector>dc_model_name</DataCollector>
    <Collect ref="flow.model" default="unknown"/>
  </Capture>
  <Capture>
    <DataCollector>dc_prompt_token_count</DataCollector>
    <Collect ref="flow.promptTokenCount" default="0"/>
  </Capture>
  <Capture>
    <DataCollector>dc_candidates_token_count</DataCollector>
    <Collect ref="flow.candidatesTokenCount" default="0"/>
  </Capture>
  <Capture>
    <DataCollector>dc_total_token_count</DataCollector>
    <Collect ref="flow.totalTokenCount" default="0"/>
  </Capture>
  <Capture>
    <DataCollector>dc_llm_input_token</DataCollector>
    <Collect ref="flow.promptTokenCount" default="0"/>
  </Capture>
  <Capture>
    <DataCollector>dc_llm_output_token</DataCollector>
    <Collect ref="flow.candidatesTokenCount" default="0"/>
  </Capture>
  <Capture>
    <DataCollector>dc_cache_status</DataCollector>
    <Collect ref="flow.cacheStatus" default="DISABLED"/>
  </Capture>
</DataCapture>"""
        P["DC-FaultAnalytics"] = """<DataCapture continueOnError="true" enabled="true" name="DC-FaultAnalytics">
  <DisplayName>DC-FaultAnalytics</DisplayName>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <Capture>
    <DataCollector>dc_user_email</DataCollector>
    <Collect ref="flow.userEmail" default="anonymous"/>
  </Capture>
  <Capture>
    <DataCollector>dc_model_name</DataCollector>
    <Collect ref="flow.model" default="unknown"/>
  </Capture>
</DataCapture>"""
        post.append(("DC-ModelAnalytics", f'request.verb = "POST" and {buffered_200}'))
    if o.responses:
        post.append(("JS-FormatResponses", f'{buffered_200} and flow.is_responses_api = "true"'))
    if o.trace_capture:
        P["TC-AIGatewayTrace"] = """<TraceCapture continueOnError="true" enabled="true" name="TC-AIGatewayTrace">
  <Variables>
    <Variable name="ai.model" ref="flow.model">unknown</Variable>
    <Variable name="ai.provider" ref="flow.target_provider">unknown</Variable>
    <Variable name="ai.region" ref="flow.target_region">global</Variable>
    <Variable name="ai.service_tier" ref="flow.service_tier">standard</Variable>
    <Variable name="ai.billing_mode" ref="flow.billing_mode">payg</Variable>
    <Variable name="ai.context_tier" ref="flow.context_tier">standard</Variable>
    <Variable name="ai.client_format" ref="flow.client_format">gemini</Variable>
    <Variable name="ai.streaming" ref="flow.is_streaming">false</Variable>
    <Variable name="ai.cache_status" ref="flow.cacheStatus">DISABLED</Variable>
    <Variable name="ai.router_category" ref="flow.router_category">none</Variable>
    <Variable name="ai.canary_bucket" ref="flow.canary_bucket">none</Variable>
    <Variable name="ai.fallback_used" ref="flow.fallback_used">false</Variable>
    <Variable name="ai.total_tokens" ref="flow.totalTokenCount">0</Variable>
    <Variable name="ai.cached_tokens" ref="flow.cachedTokenCount">0</Variable>
    <Variable name="ai.cost_usd" ref="flow.tx_cost_usd">0</Variable>
  </Variables>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</TraceCapture>"""
        post.append(("TC-AIGatewayTrace", None))
    extra_hdrs = ""
    if o.cost:
        extra_hdrs += (
            '\n      <Header name="x-gateway-cost-usd">{flow.tx_cost_usd}</Header>'
            '\n      <Header name="x-gateway-cost-source">{flow.cost_source}</Header>'
            '\n      <Header name="x-gateway-region">{flow.target_region}</Header>'
            '\n      <Header name="x-gateway-rate-multiplier">{flow.rate_multiplier}</Header>'
            '\n      <Header name="x-gateway-context-tier">{flow.context_tier}</Header>'
            '\n      <Header name="x-gateway-service-tier">{flow.service_tier}</Header>'
            '\n      <Header name="x-gateway-billing-mode">{flow.billing_mode}</Header>'
        )
    if o.budget:
        extra_hdrs += (
            '\n      <Header name="x-gateway-budget-used-usd">{flow.budget_used_usd}</Header>'
            '\n      <Header name="x-gateway-budget-remaining-usd">{flow.budget_remaining_usd}</Header>'
            '\n      <Header name="x-gateway-budget-warning">{flow.budget_warning}</Header>'
        )
    if o.fallback_model:
        extra_hdrs += (
            '\n      <Header name="x-gateway-fallback">{flow.fallback_used}</Header>'
            '\n      <Header name="x-gateway-fallback-reason">{flow.fallback_reason}</Header>'
        )
    if o.canary:
        extra_hdrs += '\n      <Header name="x-gateway-canary-bucket">{flow.canary_bucket}</Header>'
    P["AM-SetResponseHeaders"] = f"""<AssignMessage continueOnError="true" enabled="true" name="AM-SetResponseHeaders">
  <Set>
    <Headers>
      <Header name="x-gateway-model">{{flow.model}}</Header>
      <Header name="x-gateway-provider">{{flow.target_provider}}</Header>
      <Header name="x-gateway-streaming">{{flow.is_streaming}}</Header>
      <Header name="x-gateway-cached">{{flow.cached}}</Header>
      <Header name="x-gateway-cache-status">{{flow.cacheStatus}}</Header>
      <Header name="x-gateway-prompt-tokens">{{flow.promptTokenCount}}</Header>
      <Header name="x-gateway-cached-tokens">{{flow.cachedTokenCount}}</Header>
      <Header name="x-gateway-completion-tokens">{{flow.candidatesTokenCount}}</Header>
      <Header name="x-gateway-total-tokens">{{flow.totalTokenCount}}</Header>{extra_hdrs}
      <Header name="x-gateway-auto-routed">{{flow.auto_routed}}</Header>
      <Header name="x-gateway-router-category">{{flow.router_category}}</Header>
      <Header name="x-gateway-router-confidence">{{flow.router_confidence}}</Header>
    </Headers>
  </Set>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <AssignTo createNew="false" transport="http" type="response"/>
</AssignMessage>"""
    post.append(("AM-SetResponseHeaders", f"({NOT_STREAM})" if sse else None))
    P["ML-CloudLogging"] = """<MessageLogging continueOnError="true" enabled="true" name="ML-CloudLogging">
  <CloudLogging>
    <LogName>projects/{organization.name}/logs/apigee</LogName>
    <Message contentType="application/json">{"proxy":"{apiproxy.name}","user":"{flow.userEmail}","model":"{flow.model}","provider":"{flow.target_provider}","region":"{flow.target_region}","serviceTier":"{flow.service_tier}","billingMode":"{flow.billing_mode}","contextTier":"{flow.context_tier}","rateMultiplier":"{flow.rate_multiplier}","clientFormat":"{flow.client_format}","streaming":"{flow.is_streaming}","streamState":"{response.event.stream.state}","streamBytes":"{response.event.stream.content.length}","streamEvents":"{response.event.processed.count}","streamKeepalives":"{response.event.stream.keepalive.count}","llmResponseSource":"{llmresponse.source}","app":"{developer.app.name}","cached":"{flow.cached}","promptTokens":"{flow.promptTokenCount}","cachedTokens":"{flow.cachedTokenCount}","completionTokens":"{flow.candidatesTokenCount}","totalTokens":"{flow.totalTokenCount}","costUsd":"{flow.tx_cost_usd}","listCostUsd":"{flow.list_cost_usd}","costSource":"{flow.cost_source}","routerCategory":"{flow.router_category}","canaryBucket":"{flow.canary_bucket}","fallback":"{flow.fallback_used}","fallbackReason":"{flow.fallback_reason}","status":"{response.status.code}","fault":"{fault.name}","clientReceivedStart":"{client.received.start.timestamp}","targetSentStart":"{target.sent.start.timestamp}","targetReceivedStart":"{target.received.start.timestamp}","targetReceivedEnd":"{target.received.end.timestamp}","clientSentEnd":"{client.sent.end.timestamp}","messageId":"{messageid}"}</Message>
    <ResourceType>api</ResourceType>
  </CloudLogging>
</MessageLogging>"""

    def build_ef_steps(first_js):
        ef = [(first_js, None)]
        if o.armor_region:
            ef.append((
                "SMR-SanitizeModelResponseSSE",
                'response.event.current.data != null and response.event.current.data != "" and response.event.current.data != "[DONE]"',
            ))
        if o.token_quota:
            ef.append(("LTQ-TokenCountSSE", DONE_SSE_EVENT))
        if o.analytics:
            ef.append(("DC-ModelAnalytics", DONE_SSE_EVENT))
        return ef

    # Targets: ALWAYS separate SSE and non-SSE TargetEndpoints (mixing causes empty response.content).
    # Each entry: target_name -> (pre_req_steps, pre_resp_steps, event_flow_steps_or_None, is_streaming)
    targets = {}
    fallback_fault_xml = ""
    if o.fallback_model:
        P["JS-PrepFallback"] = f"""<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-PrepFallback">
  <Properties>
    <Property name="fallbackModel">{o.fallback_model}</Property>
  </Properties>
  <ResourceURL>jsc://PrepFallback.js</ResourceURL>
</Javascript>"""
        P["SC-FallbackModel"] = f"""<ServiceCallout continueOnError="true" enabled="true" name="SC-FallbackModel">
  <!-- Automatic fallback on upstream HTTP 429 / 5xx to fallbackModel (overridable via product routing.fallback_model) -->
  <Request clearPayload="true" variable="fallbackRequest">
    <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
    <Set>
      <Headers>
        <Header name="Content-Type">application/json</Header>
      </Headers>
      <Verb>POST</Verb>
      <Payload contentType="application/json">{{flow.fallback_body}}</Payload>
    </Set>
  </Request>
  <Response>fallbackResponse</Response>
  <HTTPTargetConnection>
    <Properties>
      <Property name="io.timeout.millis">60000</Property>
    </Properties>
    <Authentication>
      <GoogleAccessToken>
        <Scopes>
          <Scope>https://www.googleapis.com/auth/cloud-platform</Scope>
        </Scopes>
      </GoogleAccessToken>
    </Authentication>
    <URL>https://{vertex_host}/{{flow.fallback_api_version}}/projects/{o.project}/locations/{o.model_location}/{{flow.fallback_endpoint_path}}</URL>
  </HTTPTargetConnection>
</ServiceCallout>"""
        P["AM-ApplyFallbackResponse"] = """<AssignMessage continueOnError="true" enabled="true" name="AM-ApplyFallbackResponse">
  <Set>
    <StatusCode>200</StatusCode>
    <ReasonPhrase>OK</ReasonPhrase>
    <Payload contentType="application/json">{fallbackResponse.content}</Payload>
    <Headers>
      <Header name="x-gateway-fallback">true</Header>
      <Header name="x-gateway-fallback-reason">{flow.fallback_reason}</Header>
      <Header name="x-gateway-model">{flow.fallback_model}</Header>
    </Headers>
  </Set>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <AssignTo createNew="false" transport="http" type="response"/>
</AssignMessage>"""
        fallback_fault_xml = """  <FaultRules>
    <FaultRule name="FallbackOn429Or5xx">
      <Condition>(response.status.code = 429) or (response.status.code &gt;= 500)</Condition>
      <Step>
        <Name>JS-PrepFallback</Name>
      </Step>
      <Step>
        <Name>SC-FallbackModel</Name>
      </Step>
      <Step>
        <Name>AM-ApplyFallbackResponse</Name>
        <Condition>fallbackResponse.status.code = 200</Condition>
      </Step>
    </FaultRule>
  </FaultRules>
"""

    # Targets: ALWAYS separate SSE and non-SSE TargetEndpoints (mixing causes empty response.content).
    # Each entry: target_name -> (pre_req, pre_resp, event_flow, is_stream, base_url, google_auth, fault_xml)
    cost_inc = "  <IncludeURL>jsc://CostEngine.js</IncludeURL>\n" if o.cost else ""
    targets = {}
    P["AM-RouteGeminiTarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteGeminiTarget">
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1/projects/{o.project}/locations/{{flow.vertex_location}}/publishers/google/models/{{flow.model}}:generateContent</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
    targets["gemini-vertex-target"] = (
        tgt_pre + [("AM-RouteGeminiTarget", None)], [], None, False, f"https://{vertex_host}", True, fallback_fault_xml,
    )

    if sse:
        P["AM-RouteGeminiStreamTarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteGeminiStreamTarget">
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1/projects/{o.project}/locations/{{flow.vertex_location}}/publishers/google/models/{{flow.model}}:streamGenerateContent?alt=sse</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        P["JS-StreamMetrics"] = f"""<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-StreamMetrics">
{cost_inc}  <ResourceURL>jsc://StreamMetrics.js</ResourceURL>
</Javascript>"""
        targets["gemini-vertex-stream-target"] = (
            [("AM-RouteGeminiStreamTarget", None)],
            [],
            build_ef_steps("JS-StreamMetrics"),
            True,
            f"https://{vertex_host}",
            True,
            "",
        )

    if o.openai:
        P["JS-NormalizeOpenAIRequest"] = f"""<Javascript continueOnError="false" enabled="true" timeLimit="200" name="JS-NormalizeOpenAIRequest">
  <Properties>
    <Property name="defaultModel">{o.default_model}</Property>
  </Properties>
  <ResourceURL>jsc://NormalizeOpenAIRequest.js</ResourceURL>
</Javascript>"""
        P["AM-RouteOpenAITarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteOpenAITarget">
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1beta1/projects/{o.project}/locations/{{flow.vertex_location}}/endpoints/openapi/chat/completions</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        targets["openai-vertex-target"] = (
            tgt_pre + [("JS-NormalizeOpenAIRequest", None), ("AM-RouteOpenAITarget", None)],
            [],
            None,
            False,
            f"https://{vertex_host}",
            True,
            fallback_fault_xml,
        )
        if sse:
            P["AM-RouteOpenAIStreamTarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteOpenAIStreamTarget">
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1beta1/projects/{o.project}/locations/{{flow.vertex_location}}/endpoints/openapi/chat/completions</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
            targets["openai-vertex-stream-target"] = (
                [("JS-NormalizeOpenAIRequest", None), ("AM-RouteOpenAIStreamTarget", None)],
                [],
                build_ef_steps("JS-StreamMetrics"),
                True,
                f"https://{vertex_host}",
                True,
                "",
            )

    if o.claude:
        P["JS-ClaudeRequestPrep"] = """<Javascript continueOnError="false" enabled="true" timeLimit="200" name="JS-ClaudeRequestPrep">
  <ResourceURL>jsc://ClaudeRequestPrep.js</ResourceURL>
</Javascript>"""
        P["AM-RouteClaudeTarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteClaudeTarget">
  <!-- Anthropic on Vertex: body is Anthropic Messages shape; queryparams (?beta=true) are stripped -->
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1/projects/{o.project}/locations/{{flow.vertex_location}}/publishers/anthropic/models/{{flow.target_model}}:{{flow.claude_action}}</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        P["JS-FormatClaudeResponse"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-FormatClaudeResponse">
  <ResourceURL>jsc://FormatClaudeResponse.js</ResourceURL>
</Javascript>"""
        targets["claude-vertex-target"] = (
            tgt_pre + [("JS-ClaudeRequestPrep", None), ("AM-RouteClaudeTarget", None)],
            [("JS-FormatClaudeResponse", None)],
            None,
            False,
            "https://aiplatform.googleapis.com",
            True,
            fallback_fault_xml,
        )
        if sse:
            P["AM-RouteClaudeStreamTarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteClaudeStreamTarget">
  <!-- Anthropic on Vertex SSE: :streamRawPredict with "stream": true in the Anthropic Messages payload -->
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1/projects/{o.project}/locations/{{flow.vertex_location}}/publishers/anthropic/models/{{flow.target_model}}:streamRawPredict</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
            P["JS-FormatClaudeStream"] = f"""<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-FormatClaudeStream">
{cost_inc}  <ResourceURL>jsc://FormatClaudeStream.js</ResourceURL>
</Javascript>"""
            targets["claude-vertex-stream-target"] = (
                [("JS-ClaudeRequestPrep", None), ("AM-RouteClaudeStreamTarget", None)],
                [],
                build_ef_steps("JS-FormatClaudeStream"),
                True,
                "https://aiplatform.googleapis.com",
                True,
                "",
            )

    if o.embeddings:
        P["JS-PrepEmbeddings"] = f"""<Javascript continueOnError="false" enabled="true" timeLimit="200" name="JS-PrepEmbeddings">
  <Properties>
    <Property name="defaultEmbeddingModel">{o.embedding_model}</Property>
  </Properties>
  <ResourceURL>jsc://PrepEmbeddings.js</ResourceURL>
</Javascript>"""
        P["AM-RouteEmbeddingsTarget"] = f"""<AssignMessage continueOnError="false" enabled="true" name="AM-RouteEmbeddingsTarget">
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>https://{{flow.vertex_host}}/v1/projects/{o.project}/locations/{{flow.vertex_location}}/publishers/google/models/{{flow.embedding_model}}:predict</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
</AssignMessage>"""
        P["JS-FormatEmbeddings"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-FormatEmbeddings">
  <ResourceURL>jsc://FormatEmbeddings.js</ResourceURL>
</Javascript>"""
        targets["embeddings-vertex-target"] = (
            [("JS-PrepEmbeddings", None), ("AM-RouteEmbeddingsTarget", None)],
            [("JS-FormatEmbeddings", None)],
            None,
            False,
            f"https://{vertex_host}",
            True,
            "",
        )

    # Direct non-Vertex upstream providers (keys loaded from encrypted KVM into private.*)
    ext_specs = {
        "openai": (
            "ext-openai", "external-openai", "https://api.openai.com",
            "https://api.openai.com/v1/chat/completions",
            '<Header name="Authorization">Bearer {private.provider_openai_key}</Header>',
            "JS-StreamMetrics", None,
        ),
        "anthropic-1p": (
            "ext-anthropic", "external-anthropic", "https://api.anthropic.com",
            "https://api.anthropic.com/v1/messages",
            '<Header name="x-api-key">{private.provider_anthropic_key}</Header>\n      <Header name="anthropic-version">2023-06-01</Header>',
            "JS-FormatClaudeStream", "JS-FormatClaudeResponse",
        ),
        "mistral": (
            "ext-mistral", "external-mistral", "https://api.mistral.ai",
            "https://api.mistral.ai/v1/chat/completions",
            '<Header name="Authorization">Bearer {private.provider_mistral_key}</Header>',
            "JS-StreamMetrics", None,
        ),
        "deepseek": (
            "ext-deepseek", "external-deepseek", "https://api.deepseek.com",
            "https://api.deepseek.com/chat/completions",
            '<Header name="Authorization">Bearer {private.provider_deepseek_key}</Header>',
            "JS-StreamMetrics", None,
        ),
        "azure": (
            "ext-azure", "external-azure", "https://openai.azure.com",
            "https://{private.provider_azure_host}/openai/deployments/{flow.target_model}/chat/completions?api-version=2024-10-21",
            '<Header name="api-key">{private.provider_azure_key}</Header>',
            "JS-StreamMetrics", None,
        ),
    }
    if ext_providers:
        P["JS-PrepExternalRequest"] = """<Javascript continueOnError="false" enabled="true" timeLimit="200" name="JS-PrepExternalRequest">
  <ResourceURL>jsc://PrepExternalRequest.js</ResourceURL>
</Javascript>"""
        if "anthropic-1p" in ext_providers:
            if "JS-FormatClaudeResponse" not in P:
                P["JS-FormatClaudeResponse"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-FormatClaudeResponse">
  <ResourceURL>jsc://FormatClaudeResponse.js</ResourceURL>
</Javascript>"""
            if sse and "JS-FormatClaudeStream" not in P:
                P["JS-FormatClaudeStream"] = """<Javascript continueOnError="true" enabled="true" timeLimit="200" name="JS-FormatClaudeStream">
  <ResourceURL>jsc://FormatClaudeStream.js</ResourceURL>
</Javascript>"""
        for ep in ext_providers:
            prov_tag, tprefix, base_url, full_url, auth_hdrs, ef_js, resp_js = ext_specs[ep]
            am_name = f"AM-Route{tprefix.title().replace('-', '')}"
            P[am_name] = f"""<AssignMessage continueOnError="false" enabled="true" name="{am_name}">
  <Set>
    <Headers>
      {auth_hdrs}
    </Headers>
  </Set>
  <AssignVariable><Name>target.copy.pathsuffix</Name><Value>false</Value></AssignVariable>
  <AssignVariable><Name>target.copy.queryparams</Name><Value>false</Value></AssignVariable>
  <AssignVariable>
    <Name>target.url</Name>
    <Template>{full_url}</Template>
  </AssignVariable>
  <IgnoreUnresolvedVariables>true</IgnoreUnresolvedVariables>
  <AssignTo createNew="false" transport="http" type="request"/>
</AssignMessage>"""
            resp_steps = [(resp_js, None)] if resp_js else []
            targets[f"{tprefix}-target"] = (
                tgt_pre + [("JS-PrepExternalRequest", None), (am_name, None)],
                resp_steps,
                None,
                False,
                base_url,
                False,
                fallback_fault_xml,
            )
            if sse:
                targets[f"{tprefix}-stream-target"] = (
                    [("JS-PrepExternalRequest", None), (am_name, None)],
                    [],
                    build_ef_steps(ef_js),
                    True,
                    base_url,
                    False,
                    "",
                )

    # ---- write files
    root = os.path.join(o.out, "apiproxy")
    for d in ("policies", "proxies", "targets", "resources/jsc"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    for n, x in P.items():
        open(os.path.join(root, "policies", n + ".xml"), "w").write(H + x + "\n")
    js_files = {"ExtractPrompt.js": JS}
    if o.cost:
        js_files["CostEngine.js"] = JS_COST_ENGINE
        js_files["PrepRateLookup.js"] = JS_PREP_RATE_LOOKUP
        js_files["CalculateCost.js"] = JS_CALCULATE_COST
    if o.budget:
        js_files["BudgetStatus.js"] = JS_BUDGET_STATUS
    if o.fallback_model:
        js_files["PrepFallback.js"] = JS_PREP_FALLBACK
    if o.canary:
        js_files["CanarySplit.js"] = JS_CANARY_SPLIT
    if o.embeddings:
        js_files["PrepEmbeddings.js"] = JS_PREP_EMBEDDINGS
        js_files["FormatEmbeddings.js"] = JS_FORMAT_EMBEDDINGS
    if o.responses:
        js_files["PrepResponses.js"] = JS_PREP_RESPONSES
        js_files["FormatResponses.js"] = JS_FORMAT_RESPONSES
    if ext_providers:
        js_files["SelectExternalProvider.js"] = JS_SELECT_EXT_PROVIDER
        js_files["PrepExternalRequest.js"] = JS_PREP_EXT_REQUEST
    if sse:
        js_files["StreamMetrics.js"] = JS_STREAM_METRICS
    if o.openai:
        js_files["NormalizeOpenAIRequest.js"] = JS_OPENAI_REQ
    if o.claude:
        js_files["ClaudeRequestPrep.js"] = JS_CLAUDE_REQ
    if o.claude or "anthropic-1p" in ext_providers:
        js_files["FormatClaudeResponse.js"] = JS_CLAUDE_RESP
        if sse:
            js_files["FormatClaudeStream.js"] = JS_CLAUDE_STREAM
    if o.auto_route:
        js_files["PrepRouterRequest.js"] = JS_ROUTER_REQ
        js_files["AutoRouting.js"] = JS_AUTO_ROUTING
    for fn, src in js_files.items():
        open(os.path.join(root, "resources/jsc", fn), "w").write(src)

    def steps(lst, ind="      "):
        out = []
        for n, c in lst:
            out.append(f"{ind}<Step>\n{ind}  <Name>{n}</Name>")
            if c:
                out.append(f"{ind}  <Condition>{c.replace('>', '&gt;')}</Condition>")
            out.append(f"{ind}</Step>")
        return "\n".join(out)

    flows = [f"""    <Flow name="OptionsPreFlight">
      <Request>
{steps([("CORS-Headers", None)], "        ")}
      </Request>
      <Response/>
      <Condition>request.verb == "OPTIONS" AND request.header.origin != null</Condition>
    </Flow>"""]
    for fname, req_pols, resp_pols, cond in flows_extra:
        req_xml = f"      <Request>\n{steps(req_pols, '        ')}\n      </Request>" if req_pols else "      <Request/>"
        resp_xml = f"      <Response>\n{steps(resp_pols, '        ')}\n      </Response>" if resp_pols else "      <Response/>"
        flows.append(f"""    <Flow name="{fname}">
{req_xml}
{resp_xml}
      <Condition>{cond}</Condition>
    </Flow>""")

    loopback_cond = f"({IS_HELLO}) or ({IS_LIST_MODELS})" if o.openai else IS_HELLO
    rr_lines = [f"""  <RouteRule name="loopback">
    <Condition>{loopback_cond}</Condition>
  </RouteRule>"""]
    if o.embeddings:
        rr_lines.append("""  <RouteRule name="embeddings-target">
    <Condition>flow.target_provider == "embeddings"</Condition>
    <TargetEndpoint>embeddings-vertex-target</TargetEndpoint>
  </RouteRule>""")
    for ep in ext_providers:
        prov_tag, tprefix, *_ = ext_specs[ep]
        if sse:
            rr_lines.append(f"""  <RouteRule name="{tprefix}-stream-target">
    <Condition>(flow.target_provider == "{prov_tag}") and (flow.is_streaming == "true")</Condition>
    <TargetEndpoint>{tprefix}-stream-target</TargetEndpoint>
  </RouteRule>""")
        rr_lines.append(f"""  <RouteRule name="{tprefix}-target">
    <Condition>flow.target_provider == "{prov_tag}"</Condition>
    <TargetEndpoint>{tprefix}-target</TargetEndpoint>
  </RouteRule>""")
    if o.openai and sse:
        rr_lines.append("""  <RouteRule name="openai-stream-target">
    <Condition>(flow.target_provider == "openai") and (flow.is_streaming == "true")</Condition>
    <TargetEndpoint>openai-vertex-stream-target</TargetEndpoint>
  </RouteRule>""")
    if o.openai:
        rr_lines.append("""  <RouteRule name="openai-target">
    <Condition>flow.target_provider == "openai"</Condition>
    <TargetEndpoint>openai-vertex-target</TargetEndpoint>
  </RouteRule>""")
    if o.claude and sse:
        rr_lines.append("""  <RouteRule name="claude-stream-target">
    <Condition>(flow.target_provider == "anthropic") and (flow.is_streaming == "true")</Condition>
    <TargetEndpoint>claude-vertex-stream-target</TargetEndpoint>
  </RouteRule>""")
    if o.claude:
        rr_lines.append("""  <RouteRule name="claude-target">
    <Condition>flow.target_provider == "anthropic"</Condition>
    <TargetEndpoint>claude-vertex-target</TargetEndpoint>
  </RouteRule>""")
    if sse:
        rr_lines.append("""  <RouteRule name="gemini-stream-target">
    <Condition>flow.is_streaming == "true"</Condition>
    <TargetEndpoint>gemini-vertex-stream-target</TargetEndpoint>
  </RouteRule>""")
    rr_lines.append("""  <RouteRule name="gemini-target">
    <TargetEndpoint>gemini-vertex-target</TargetEndpoint>
  </RouteRule>""")
    route_rules = "\n".join(rr_lines)

    default_fault_xml = ""
    if o.analytics:
        default_fault_xml = f"""  <DefaultFaultRule name="attribute-fault">
    <AlwaysEnforce>true</AlwaysEnforce>
{steps([("DC-FaultAnalytics", None)], "    ")}
  </DefaultFaultRule>
"""

    post_req_xml = f"    <Request>\n{steps(post_req)}\n    </Request>" if post_req else "    <Request/>"
    proxy = f"""{H}<ProxyEndpoint name="default">
  <PreFlow name="PreFlow">
    <Request>
{steps(pre)}
    </Request>
    <Response/>
  </PreFlow>
  <Flows>
{chr(10).join(flows)}
  </Flows>
  <PostFlow name="PostFlow">
{post_req_xml}
    <Response>
{steps(post)}
    </Response>
  </PostFlow>
  <PostClientFlow>
    <Response>
{steps([("ML-CloudLogging", None)])}
    </Response>
  </PostClientFlow>
{default_fault_xml}  <HTTPProxyConnection>
    <BasePath>{o.basepath}</BasePath>
  </HTTPProxyConnection>
{route_rules}
</ProxyEndpoint>
"""
    open(os.path.join(root, "proxies/default.xml"), "w").write(proxy)
    for tname, (treq, tresp, tef, is_stream, base_url, google_auth, fault_xml) in targets.items():
        resp_xml = f"    <Response>\n{steps(tresp)}\n    </Response>" if tresp else "    <Response/>"
        ef_xml = ""
        if tef is not None:
            ef_extras = ""
            if o.sse_keepalive:
                ef_extras += f'      <KeepAlive interval="{o.sse_keepalive}">: keepalive</KeepAlive>\n'
            if o.sse_error_event:
                ef_extras += '      <ErrorEvent>event: error\ndata: {"error":{"message":"Upstream stream interrupted"}}</ErrorEvent>\n'
            ef_xml = f"""  <EventFlow name="EventFlow" content-type="text/event-stream">
    <Response>
{steps(tef)}
{ef_extras}    </Response>
  </EventFlow>
"""
        props_xml = ""
        if is_stream:
            props_xml = """    <Properties>
      <Property name="response.streaming.enabled">true</Property>
      <Property name="keepalive.timeout.millis">300000</Property>
      <Property name="io.timeout.millis">300000</Property>
    </Properties>
"""
        auth_xml = """    <Authentication>
      <GoogleAccessToken>
        <Scopes><Scope>https://www.googleapis.com/auth/cloud-platform</Scope></Scopes>
      </GoogleAccessToken>
    </Authentication>
""" if google_auth else ""
        open(os.path.join(root, "targets", tname + ".xml"), "w").write(f"""{H}<TargetEndpoint name="{tname}">
{fault_xml}  <PreFlow name="PreFlow">
    <Request>
{steps(treq)}
    </Request>
{resp_xml}
  </PreFlow>
{ef_xml}  <HTTPTargetConnection>
{props_xml}    <URL>{base_url}</URL>
{auth_xml}  </HTTPTargetConnection>
</TargetEndpoint>
""")
    pol_list = "\n".join(f"    <Policy>{n}</Policy>" for n in sorted(P))
    tgt_list = "\n".join(f"    <TargetEndpoint>{t}</TargetEndpoint>" for t in targets)
    res_list = "\n".join(f"    <Resource>jsc://{fn}</Resource>" for fn in sorted(js_files))
    pom_xml = ""
    if not o.no_proxy_operation_mode:
        if o.default_format == "auto":
            resolved_fmt = "OPENAI_CHAT_COMPLETIONS" if o.openai else "GEMINI_GENERATE_CONTENT"
        elif o.default_format == "none":
            resolved_fmt = ""
        else:
            resolved_fmt = o.default_format
        fmt_attr = f' defaultFormat="{resolved_fmt}"' if resolved_fmt else ""
        pom_xml = f"  <ProxyOperationMode{fmt_attr}>LLM</ProxyOperationMode>\n"
    open(os.path.join(root, f"{o.name}.xml"), "w").write(f"""{H}<APIProxy revision="1" name="{o.name}">
{pom_xml}  <DisplayName>{o.name}</DisplayName>
  <Description>AI Gateway scaffolded by the apigee-ai-gateway skill</Description>
  <BasePaths>{o.basepath}</BasePaths>
  <Policies>
{pol_list}
  </Policies>
  <Resources>
{res_list}
  </Resources>
  <ProxyEndpoints>
    <ProxyEndpoint>default</ProxyEndpoint>
  </ProxyEndpoints>
  <TargetEndpoints>
{tgt_list}
  </TargetEndpoints>
</APIProxy>
""")

    auto_attrs = []
    if o.auto_route:
        # /models/auto & OpenAI "model":"auto": classifier category -> model, per API product (persona).
        # Categories can be customized per product via routing.categories + routing.category_descriptions.
        auto_attrs.append({"name": "routing.categories", "value": ",".join(router_cats)})
        if router_descs:
            auto_attrs.append({"name": "routing.category_descriptions", "value": json.dumps(router_descs)})
        auto_attrs.append({"name": "routing.fallback_category", "value": fallback_cat})
        for idx, cat in enumerate(router_cats):
            if cat == "coding":
                mval = o.claude_model if o.claude else o.default_model
            elif cat in ("simple", "low"):
                mval = o.router_model
            elif cat in ("high", "complex") and o.claude:
                mval = o.claude_model
            else:
                mval = o.default_model
            auto_attrs.append({"name": f"routing.model.{cat}", "value": mval})

    if o.cost:
        # Consolidate FinOps/regional knobs into one JSON attribute to stay under Apigee X's 18-attribute API Product limit.
        auto_attrs.append({
            "name": "finops.policy",
            "value": json.dumps({
                "billingMode": "payg",
                "discountMultiplier": 1.0,
                "region": o.model_location,
                "allowRegionOverride": True,
            }, separators=(",", ":")),
        })
    if o.budget:
        auto_attrs += [
            {"name": "developer.budget.limit", "value": "100000000"},
            {"name": "developer.budget.interval", "value": "1"},
            {"name": "developer.budget.timeunit", "value": "month"},
            {"name": "developer.budget.warn_pct", "value": "80"},
        ]
    if o.fallback_model:
        auto_attrs.append({"name": "routing.fallback_model", "value": o.fallback_model})
    if o.canary:
        auto_attrs.append({
            "name": "routing.canary.rules",
            "value": json.dumps({
                o.default_model: [
                    {"model": o.default_model, "weight": 90},
                    {"model": o.router_model, "weight": 10},
                ]
            }),
        })

    # Build explicit named resource paths for llmOperationGroup (never use /** anti-pattern;
    # use single-segment /* ONLY for dynamic IDs like /openai/deployments/*/chat/completions).
    # Note: llmOperationGroup authorizes LLM inference calls directly — you do NOT need a redundant
    # operationGroup (or /**) for LLM routes. Only include operationGroup for authenticated non-LLM
    # routes like GET /v1/models or POST /v1/messages/count_tokens.
    non_llm_ops = []
    if o.claude:
        non_llm_ops.append({"resource": "/v1/messages/count_tokens", "methods": ["POST"]})
    if o.openai:
        non_llm_ops.append({"resource": "/v1/models", "methods": ["GET"]})

    llm_configs = []
    for m in models:
        if o.embeddings and m == o.embedding_model:
            llm_configs.append({
                "apiSource": o.name,
                "llmOperations": [{"resource": "/v1/embeddings", "methods": ["POST"], "model": m}],
                "llmTokenQuota": {"limit": "10000", "interval": "1", "timeUnit": "minute"},
            })
            continue
        m_paths = [f"/models/{m}:generateContent"]
        if sse:
            m_paths.append(f"/models/{m}:streamGenerateContent")
        if o.claude and m == o.claude_model:
            m_paths.append("/v1/messages")
            m_paths.append(f"/models/{m}:rawPredict")
            if sse:
                m_paths.append(f"/models/{m}:streamRawPredict")
        if o.openai:
            m_paths.append("/v1/chat/completions")
            m_paths.append("/openai/deployments/*/chat/completions")
        if o.responses:
            m_paths.append("/v1/responses")
        for res in m_paths:
            # Apigee X requires exactly ONE entity per llmOperations[] list.
            llm_configs.append({
                "apiSource": o.name,
                "llmOperations": [{"resource": res, "methods": ["POST"], "model": m}],
                "llmTokenQuota": {"limit": "10000", "interval": "1", "timeUnit": "minute"},
            })

    product = {
        "name": f"{o.name} - Standard",
        "displayName": f"{o.name} - Standard",
        "approvalType": "auto",
        "attributes": [{"name": "access", "value": "private"}] + auto_attrs,
        "environments": ["<ENV>"],
        "llmOperationGroup": {"operationConfigs": llm_configs},
    }
    if non_llm_ops:
        # Include operationGroup ONLY for authenticated non-LLM routes (apiSource must match llmOperationGroup).
        product["operationGroup"] = {
            "operationConfigType": "proxy",
            "operationConfigs": [{
                "apiSource": o.name,
                "operations": non_llm_ops,
            }],
        }
    open(os.path.join(o.out, "api_product.json"), "w").write(json.dumps(product, indent=2) + "\n")
    if o.cost:
        rate_models = {
            o.default_model: {
                "provider": "google",
                "tier": "medium",
                "input": 0.50,
                "cachedInput": 0.05,
                "output": 3.00,
                "webSearchCostPerQuery": 0.014,
            },
        }
        if o.claude:
            rate_models[o.claude_model.split("@")[0]] = {
                "provider": "vertex-anthropic",
                "tier": "medium",
                "input": 1.00,
                "cachedInput": 0.10,
                "cacheWriteInput": 1.25,
                "cacheWrite1hInput": 2.00,
                "output": 5.00,
                "webSearchCostPerQuery": 0.01,
                "contextTiers": [{"gtTokens": 200000, "input": 2.00, "cachedInput": 0.20, "output": 7.50}],
            }
        if o.auto_route and o.router_model not in rate_models:
            rate_models[o.router_model] = {
                "provider": "google",
                "tier": "low",
                "input": 0.10,
                "cachedInput": 0.01,
                "output": 0.40,
            }
        if o.embeddings and o.embedding_model not in rate_models:
            rate_models[o.embedding_model] = {
                "provider": "google",
                "tier": "low",
                "input": 0.025,
                "output": 0.0,
            }
        rate_card = {
            "_comment": "Canonical LLM pricing catalog (USD / 1M tokens). Compile & sync sharded KVM entries via compile_rate_card.py --sync.",
            "defaults": {
                "cacheWrite5mMultiplier": 1.25,
                "cacheWrite1hMultiplier": 2.0,
                "serviceTiers": {"standard": 1.0, "priority": 1.8, "flex": 0.5, "batch": 0.5},
                "defaultModel": {"tier": "medium", "input": 1.00, "cachedInput": 0.10, "output": 5.00},
            },
            "providers": {
                "google": {
                    "defaultRegion": "global",
                    "regionalMultiplier": 1.1,
                    "regionMultipliers": {"global": 1.0},
                    "serviceTiers": {"standard": 1.0, "priority": 1.8, "flex": 0.5, "batch": 0.5},
                },
                "vertex-anthropic": {
                    "defaultRegion": "global",
                    "regionalMultiplier": 1.1,
                    "regionMultipliers": {"global": 1.0},
                    "serviceTiers": {"standard": 1.0, "batch": 0.5},
                },
                "openai": {
                    "defaultRegion": "global",
                    "regionalMultiplier": 1.0,
                    "serviceTiers": {"standard": 1.0, "priority": 2.0, "fast": 2.0, "flex": 0.5, "batch": 0.5},
                },
                "azure": {
                    "defaultRegion": "eastus",
                    "regionalMultiplier": 1.0,
                    "regionMultipliers": {"eastus": 1.0, "global": 1.0, "westeurope": 1.1, "swedencentral": 1.1},
                },
                "bedrock": {
                    "defaultRegion": "us-east-1",
                    "regionalMultiplier": 1.0,
                    "regionMultipliers": {"global": 0.9, "us": 1.0, "us-east-1": 1.0, "eu": 1.1, "apac": 1.1, "au": 1.1},
                },
                "deepseek": {
                    "defaultRegion": "global",
                    "regionalMultiplier": 1.0,
                    "offPeak": {"weekdaysOnly": True, "peakUtcWindows": [[1, 4], [6, 10]], "multiplier": 0.5},
                },
            },
            "models": rate_models,
        }
        open(os.path.join(o.out, "rate_card.json"), "w").write(json.dumps(rate_card, indent=2) + "\n")
        scripts_dir = os.path.dirname(os.path.abspath(__file__))
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from compile_rate_card import compile_shards
        rate_shards = compile_shards(rate_card)
        open(os.path.join(o.out, "rate_shards.json"), "w").write(json.dumps(rate_shards, indent=2, sort_keys=True) + "\n")
    print(f"Scaffolded {o.out} ({len(P)} policies, targets: {', '.join(targets)})")
    print("Next: validate_bundle.py, then deploy_bundle.sh --sa <runtime SA with aiplatform.user"
          + (", modelarmor.user" if o.armor_region else "") + ">, then create the API product + app.")


JS = textwrap.dedent("""\
    // Extract the user prompt (Gemini / Antigravity v1internal / Anthropic / OpenAI / flat) into flow.userPrompt
    // so SanitizeUserPrompt, PromptTokenLimit and SemanticCacheLookup share one provider-agnostic source.
    // Also detect SSE streaming (:streamGenerateContent / :streamRawPredict or body.stream === true).
    // flow.quota_model is the model id LLMTokenQuota keys on (without @YYYYMMDD suffix); never mutate mid-flow.
    var model = context.getVariable("flow.model") || "";
    var suffix = String(context.getVariable("proxy.pathsuffix") || "");
    var isCountTokens = /(:countTokens|\/count_tokens)$/i.test(suffix);
    var isStreaming = !isCountTokens && /:(streamGenerateContent|streamRawPredict)$/i.test(suffix);
    var body = context.getVariable("request.content") || "";

    // Extract requested region (header or /locations/{region}/ path) and service tier / Vertex consumption headers.
    var hdrReg = String(context.getVariable("request.header.x-gateway-region")
      || context.getVariable("request.header.x-vertex-region") || "").trim().toLowerCase();
    if (!hdrReg) {
      var locM = suffix.match(/\/locations\/([a-z0-9-]+)\//i);
      if (locM && locM[1]) { hdrReg = locM[1].toLowerCase(); }
    }
    if (hdrReg && /^[a-z0-9-]+$/.test(hdrReg)) { context.setVariable("flow.requested_region", hdrReg); }

    var vtxReqType = String(context.getVariable("request.header.X-Vertex-AI-LLM-Request-Type")
      || context.getVariable("request.header.x-vertex-ai-llm-request-type") || "").trim().toLowerCase();
    if (vtxReqType === "dedicated" || vtxReqType === "shared") {
      context.setVariable("flow.vertex_request_type", vtxReqType);
    }
    var vtxSharedTier = String(context.getVariable("request.header.X-Vertex-AI-LLM-Shared-Request-Type")
      || context.getVariable("request.header.x-vertex-ai-llm-shared-request-type") || "").trim().toLowerCase();
    var reqSvcTier = vtxSharedTier
      || String(context.getVariable("request.header.x-gateway-service-tier") || "").trim().toLowerCase();

    var betaHdr = String(context.getVariable("request.header.anthropic-beta") || "").toLowerCase();
    var reqCacheTtl = (betaHdr.indexOf("extended-cache-ttl") !== -1) ? "1h" : "5m";
    if (body && body.indexOf('"ttl"') !== -1 && /"ttl"\s*:\s*"1h"/i.test(body)) { reqCacheTtl = "1h"; }
    context.setVariable("flow.requested_cache_ttl", reqCacheTtl);

    try {
      var p = JSON.parse(body), text = "";
      if (p && typeof p.request === "object" && p.request && p.request.contents) {
        // Unwrap Antigravity /v1internal {request: {contents, session_id, ...}} envelope for Vertex GenAI.
        if (!model && p.model) { model = String(p.model); }
        p = p.request;
        delete p.session_id;
        context.setVariable("request.content", JSON.stringify(p));
      }
      if (!model && p && typeof p.model === "string") {
        model = p.model;
      }
      if (!reqSvcTier && p) {
        var bodyTier = typeof p.service_tier === "string" ? p.service_tier
          : (typeof p.serviceTier === "string" ? p.serviceTier
             : (p.serviceTier && typeof p.serviceTier.type === "string" ? p.serviceTier.type : ""));
        if (bodyTier && /^[a-z0-9_-]+$/i.test(bodyTier)) { reqSvcTier = bodyTier.toLowerCase(); }
      }
      if (p && p.stream === true && !isCountTokens) { isStreaming = true; }
      if (p && p.contents && p.contents.length) {
        var parts = p.contents[p.contents.length - 1].parts || [];
        text = parts.filter(function (x) { return x && x.text && !x.thought; }).map(function (x) { return x.text; }).join(" ");
      } else if (p && p.messages && p.messages.length) {
        var c = p.messages[p.messages.length - 1].content;
        text = typeof c === "string" ? c : (c || []).filter(function (x) { return x && x.text; }).map(function (x) { return x.text; }).join(" ");
      } else if (p && p.input !== undefined) {
        if (typeof p.input === "string") { text = p.input; }
        else if (Object.prototype.toString.call(p.input) === "[object Array]" && p.input.length) {
          var lastIn = p.input[p.input.length - 1];
          text = typeof lastIn === "string" ? lastIn : (typeof lastIn.content === "string" ? lastIn.content : JSON.stringify(lastIn));
        }
      } else if (p && p.prompt) {
        text = typeof p.prompt === "string" ? p.prompt : JSON.stringify(p.prompt);
      }
      if (text) { context.setVariable("flow.userPrompt", text); }
    } catch (e) { /* non-JSON body: leave unset */ }
    if (model) {
      context.setVariable("flow.raw_model", String(model));
      var cleanModel = String(model).replace(/^(google|anthropic)\\//, "").replace(/^models\\//, "");
      context.setVariable("flow.model", cleanModel);
      context.setVariable("flow.quota_model", cleanModel.split("@")[0]);
    }
    context.setVariable("flow.is_streaming", isStreaming ? "true" : "false");
    var clientFormat = "gemini";
    if (/^(\/v1)?\/(chat\/completions|responses)$/i.test(suffix) || /^\/openai\/deployments\/[^\/]+\/chat\/completions$/i.test(suffix)) {
      clientFormat = "openai";
    } else if (/^(\/v1)?\/messages(\/count_tokens)?$/i.test(suffix)) {
      clientFormat = "anthropic";
    }
    context.setVariable("flow.client_format", clientFormat);
    if (reqSvcTier === "reserved") {
      context.setVariable("flow.vertex_request_type", "dedicated");
      reqSvcTier = "standard";
    } else if (reqSvcTier === "auto") {
      reqSvcTier = "standard";
    }
    context.setVariable("flow.service_tier", reqSvcTier || "standard");
    """)

JS_COST_ENGINE = textwrap.dedent("""\
    // Fast Pre-Flattened Sharded-KVM 10-Parameter Pricing Evaluator (Rhino ES5 compatible).
    // Loaded via <IncludeURL>jsc://CostEngine.js</IncludeURL> ONLY in response/SSE scripts:
    //   - JS-CalculateCost, JS-StreamMetrics, JS-FormatClaudeStream.
    // On the 99% home-provider hit path, executes ONE ~250-byte JSON.parse(flow.rate_shard_model).
    function aiCostSanitizeKey(raw) {
      return String(raw || "").trim().toLowerCase().replace(/[^a-z0-9._-]/g, "-");
    }

    function aiCostParseShard(raw) {
      if (!raw) { return null; }
      var s = String(raw);
      if (!s || s.charAt(0) !== "{") { s = s.trim(); if (!s) { return null; } }
      try { return JSON.parse(s); } catch (e) { return null; }
    }

    function aiCostToInt(v) {
      if (typeof v === "number") { return v > 0 ? Math.floor(v) : 0; }
      if (!v) { return 0; }
      var n = parseInt(v, 10);
      return (isNaN(n) || n < 0) ? 0 : n;
    }

    function aiCostToNum(v, fallback) {
      if (typeof v === "number") { return isFinite(v) ? v : fallback; }
      if (!v) { return fallback; }
      var n = parseFloat(v);
      return (isNaN(n) || !isFinite(n)) ? fallback : n;
    }

    function aiCostEvaluateAndSet(ctx, usageOverride) {
      var u = usageOverride || {};
      var m = aiCostParseShard(ctx.getVariable("flow.rate_shard_model"));
      var costSource = "kvm:sharded";
      if (!m || typeof m.input !== "number" || typeof m.output !== "number") {
        m = aiCostParseShard(ctx.getVariable("flow.rate_shard_defaults"));
        if (!m || typeof m.input !== "number" || typeof m.output !== "number") {
          ctx.setVariable("flow.cost_source", "unavailable: missing model shard " + String(ctx.getVariable("flow.rate_base_model") || "unknown"));
          return null;
        }
        costSource = "kvm:default";
      }

      ctx.setVariable("flow.cost_source", costSource);
      if (m.tier) { ctx.setVariable("flow.costTier", String(m.tier)); }

      var region = aiCostSanitizeKey(u.region || ctx.getVariable("flow.target_region") || "global") || "global";
      var serviceTier = aiCostSanitizeKey(u.serviceTier || ctx.getVariable("flow.respServiceTier") || ctx.getVariable("flow.service_tier") || "standard") || "standard";
      var billingMode = aiCostSanitizeKey(u.billingMode || ctx.getVariable("flow.billing_mode") || "payg") || "payg";
      if (serviceTier === "auto") { serviceTier = "standard"; }
      else if (serviceTier === "reserved") { billingMode = "ptu"; serviceTier = "standard"; }
      ctx.setVariable("flow.target_region", region);
      ctx.setVariable("flow.service_tier", serviceTier);
      ctx.setVariable("flow.billing_mode", billingMode);

      if (String(ctx.getVariable("flow.cached") || "") === "true") {
        ctx.setVariable("flow.context_tier", "standard");
        ctx.setVariable("flow.rate_multiplier", "0");
        ctx.setVariable("flow.tx_cost_usd", "0.000000");
        ctx.setVariable("flow.list_cost_usd", "0.000000");
        ctx.setVariable("flow.tx_cost_micros", "0");
        return { costUsd: 0, costMicros: 0 };
      }

      var promptTokens = u.promptTokens !== undefined ? u.promptTokens : aiCostToInt(ctx.getVariable("flow.promptTokenCount"));
      var cachedRead = u.cachedReadTokens !== undefined ? u.cachedReadTokens : aiCostToInt(ctx.getVariable("flow.cachedTokenCount"));
      if (cachedRead > promptTokens) { cachedRead = promptTokens; }
      var cw5m = u.cacheWrite5mTokens !== undefined ? u.cacheWrite5mTokens : aiCostToInt(ctx.getVariable("flow.cacheWrite5mTokenCount"));
      var cw1h = u.cacheWrite1hTokens !== undefined ? u.cacheWrite1hTokens : aiCostToInt(ctx.getVariable("flow.cacheWrite1hTokenCount"));
      var audioIn = u.audioInputTokens !== undefined ? u.audioInputTokens : aiCostToInt(ctx.getVariable("flow.audioInputTokenCount"));
      var imageIn = u.imageInputTokens !== undefined ? u.imageInputTokens : aiCostToInt(ctx.getVariable("flow.imageInputTokenCount"));

      var remIn = promptTokens - cachedRead;
      if (cw5m > remIn) { cw5m = remIn; } remIn -= cw5m;
      if (cw1h > remIn) { cw1h = remIn; } remIn -= cw1h;
      if (audioIn > remIn) { audioIn = remIn; } remIn -= audioIn;
      if (imageIn > remIn) { imageIn = remIn; }
      var uncachedTextIn = remIn - imageIn;

      var effectiveOut = u.effectiveOutputTokens !== undefined ? u.effectiveOutputTokens : aiCostToInt(ctx.getVariable("flow.candidatesTokenCount"));
      var reasoningOut = u.reasoningTokens !== undefined ? u.reasoningTokens : aiCostToInt(ctx.getVariable("flow.thoughtsTokenCount"));
      var audioOut = u.audioOutputTokens !== undefined ? u.audioOutputTokens : aiCostToInt(ctx.getVariable("flow.audioOutputTokenCount"));
      var imageOut = u.imageOutputTokens !== undefined ? u.imageOutputTokens : aiCostToInt(ctx.getVariable("flow.imageOutputTokenCount"));

      var remOut = effectiveOut;
      if (reasoningOut > remOut) { reasoningOut = remOut; } remOut -= reasoningOut;
      if (audioOut > remOut) { audioOut = remOut; } remOut -= audioOut;
      if (imageOut > remOut) { imageOut = remOut; }
      var visibleTextOut = remOut - imageOut;
      var webSearches = u.webSearchQueries !== undefined ? u.webSearchQueries : aiCostToInt(ctx.getVariable("flow.webSearchRequests"));

      var effIn = m.input;
      var effCached = m.cachedInput !== undefined ? m.cachedInput : effIn;
      var effCw5m = m.cacheWriteInput !== undefined ? m.cacheWriteInput : (effIn * 1.25);
      var effCw1h = m.cacheWrite1hInput !== undefined ? m.cacheWrite1hInput : (effIn * 2.0);
      var effAudioIn = m.audioInput !== undefined ? m.audioInput : effIn;
      var effImageIn = m.imageInput !== undefined ? m.imageInput : effIn;
      var effOut = m.output;
      var effReasoningOut = m.reasoningOutput !== undefined ? m.reasoningOutput : effOut;
      var effAudioOut = m.audioOutput !== undefined ? m.audioOutput : effOut;
      var effImageOut = m.imageOutput !== undefined ? m.imageOutput : effOut;
      var cw5Ratio = (m.cacheWriteInput !== undefined && m.input > 0) ? (m.cacheWriteInput / m.input) : 1.25;
      var cw1hRatio = (m.cacheWrite1hInput !== undefined && m.input > 0) ? (m.cacheWrite1hInput / m.input) : 2.0;

      var contextTierLabel = "standard";
      if (m.contextTiers && m.contextTiers.length > 0) {
        var matchedTier = null;
        for (var ti = 0; ti < m.contextTiers.length; ti++) {
          var ct = m.contextTiers[ti];
          if (!ct) { continue; }
          if (typeof ct.gteTokens === "number" ? (promptTokens >= ct.gteTokens) : (promptTokens > ct.gtTokens)) {
            matchedTier = ct;
          }
        }
        if (matchedTier) {
          contextTierLabel = (typeof matchedTier.gteTokens === "number")
            ? (">=" + Math.round(matchedTier.gteTokens / 1000) + "k")
            : (">" + Math.round(matchedTier.gtTokens / 1000) + "k");
          if (typeof matchedTier.multiplier === "number" && matchedTier.multiplier > 0) {
            var ctm = matchedTier.multiplier;
            var outCtm = (typeof matchedTier.outputMultiplier === "number" && matchedTier.outputMultiplier > 0) ? matchedTier.outputMultiplier : ctm;
            effIn *= ctm; effCached *= ctm; effCw5m *= ctm; effCw1h *= ctm; effAudioIn *= ctm; effImageIn *= ctm;
            effOut *= outCtm; effReasoningOut *= outCtm; effAudioOut *= outCtm; effImageOut *= outCtm;
          } else {
            if (typeof matchedTier.input === "number") {
              effIn = matchedTier.input;
              effCw5m = (typeof matchedTier.cacheWriteInput === "number") ? matchedTier.cacheWriteInput : (effIn * cw5Ratio);
              effCw1h = (typeof matchedTier.cacheWrite1hInput === "number") ? matchedTier.cacheWrite1hInput : (effIn * cw1hRatio);
            }
            if (typeof matchedTier.cachedInput === "number") { effCached = matchedTier.cachedInput; }
            if (typeof matchedTier.audioInput === "number") { effAudioIn = matchedTier.audioInput; }
            if (typeof matchedTier.imageInput === "number") { effImageIn = matchedTier.imageInput; }
            if (typeof matchedTier.output === "number") {
              effOut = matchedTier.output;
              effReasoningOut = (typeof matchedTier.reasoningOutput === "number") ? matchedTier.reasoningOutput : effOut;
            }
            if (typeof matchedTier.audioOutput === "number") { effAudioOut = matchedTier.audioOutput; }
            if (typeof matchedTier.imageOutput === "number") { effImageOut = matchedTier.imageOutput; }
          }
        }
      }

      var billingProvider = String(ctx.getVariable("flow.rate_billing_provider") || m.provider || "google");
      var crossCloudProvider = (billingProvider !== m.provider)
        ? aiCostParseShard(ctx.getVariable("flow.rate_shard_provider"))
        : null;

      var regionMult = 1.0;
      var regOverride = (m.regions && m.regions[region]) || null;
      if (regOverride) {
        if (typeof regOverride.input === "number" && typeof regOverride.output === "number") {
          regionMult = m.input > 0 ? (regOverride.input / m.input) : 1.0;
          var ctxScaleIn = m.input > 0 ? (effIn / m.input) : 1.0;
          var ctxScaleOut = m.output > 0 ? (effOut / m.output) : 1.0;
          effIn = regOverride.input * ctxScaleIn;
          effCached = ((typeof regOverride.cachedInput === "number") ? regOverride.cachedInput : regOverride.input) * ctxScaleIn;
          effCw5m = ((typeof regOverride.cacheWriteInput === "number") ? regOverride.cacheWriteInput : (regOverride.input * cw5Ratio)) * ctxScaleIn;
          effCw1h = ((typeof regOverride.cacheWrite1hInput === "number") ? regOverride.cacheWrite1hInput : (regOverride.input * cw1hRatio)) * ctxScaleIn;
          effAudioIn = (typeof regOverride.audioInput === "number") ? regOverride.audioInput : (effAudioIn * regionMult);
          effImageIn = (typeof regOverride.imageInput === "number") ? regOverride.imageInput : (effImageIn * regionMult);
          effOut = regOverride.output * ctxScaleOut;
          effReasoningOut = ((typeof regOverride.reasoningOutput === "number") ? regOverride.reasoningOutput : regOverride.output) * ctxScaleOut;
          effAudioOut = (typeof regOverride.audioOutput === "number") ? regOverride.audioOutput : (effAudioOut * regionMult);
          effImageOut = (typeof regOverride.imageOutput === "number") ? regOverride.imageOutput : (effImageOut * regionMult);
        } else if (typeof regOverride.multiplier === "number" && regOverride.multiplier > 0) {
          regionMult = regOverride.multiplier;
          effIn *= regionMult; effCached *= regionMult; effCw5m *= regionMult; effCw1h *= regionMult; effAudioIn *= regionMult; effImageIn *= regionMult;
          effOut *= regionMult; effReasoningOut *= regionMult; effAudioOut *= regionMult; effImageOut *= regionMult;
        }
      } else {
        var regSource = crossCloudProvider || m;
        var defReg = regSource.defaultRegion || "global";
        if (regSource.regionMultipliers && typeof regSource.regionMultipliers[region] === "number") {
          regionMult = regSource.regionMultipliers[region];
        } else if (region !== defReg && region !== "global" && typeof regSource.regionalMultiplier === "number" && regSource.regionalMultiplier > 0) {
          regionMult = regSource.regionalMultiplier;
        }
        if (regionMult !== 1.0) {
          effIn *= regionMult; effCached *= regionMult; effCw5m *= regionMult; effCw1h *= regionMult; effAudioIn *= regionMult; effImageIn *= regionMult;
          effOut *= regionMult; effReasoningOut *= regionMult; effAudioOut *= regionMult; effImageOut *= regionMult;
        }
      }

      var svcMult = 1.0;
      if (serviceTier !== "standard" && serviceTier !== "default") {
        if (crossCloudProvider && crossCloudProvider.serviceTiers && typeof crossCloudProvider.serviceTiers[serviceTier] === "number") {
          svcMult = crossCloudProvider.serviceTiers[serviceTier];
        } else if (m.serviceTiers && typeof m.serviceTiers[serviceTier] === "number") {
          svcMult = m.serviceTiers[serviceTier];
        }
      }

      var offPeakMult = 1.0;
      if (m.offPeak && typeof m.offPeak.multiplier === "number" && m.offPeak.multiplier > 0) {
        var epochMs = aiCostToNum(ctx.getVariable("client.received.start.timestamp"), 0);
        var dt = epochMs > 0 ? new Date(epochMs) : null;
        var utcHour = u.utcHour !== undefined ? u.utcHour : (dt ? dt.getUTCHours() : -1);
        var utcDay = u.utcDay !== undefined ? u.utcDay : (dt ? dt.getUTCDay() : -1);
        if (utcHour >= 0) {
          if (m.offPeak.peakUtcWindows && m.offPeak.peakUtcWindows.length) {
            var isWeekend = (m.offPeak.weekdaysOnly === true) && (utcDay === 0 || utcDay === 6);
            var inPeak = false;
            if (!isWeekend) {
              for (var pw = 0; pw < m.offPeak.peakUtcWindows.length; pw++) {
                var win = m.offPeak.peakUtcWindows[pw];
                if (win && win.length >= 2 && utcHour >= win[0] && utcHour < win[1]) { inPeak = true; break; }
              }
            }
            if (!inPeak) { offPeakMult = m.offPeak.multiplier; }
          } else if (m.offPeak.startUtcHour !== undefined && m.offPeak.endUtcHour !== undefined) {
            var sHr = m.offPeak.startUtcHour || 0, eHr = m.offPeak.endUtcHour || 0;
            if (sHr < eHr ? (utcHour >= sHr && utcHour < eHr) : (utcHour >= sHr || utcHour < eHr)) {
              offPeakMult = m.offPeak.multiplier;
            }
          }
        }
      }

      var tokenScale = svcMult * offPeakMult;
      if (tokenScale !== 1.0) {
        effIn *= tokenScale; effCached *= tokenScale; effCw5m *= tokenScale; effCw1h *= tokenScale; effAudioIn *= tokenScale; effImageIn *= tokenScale;
        effOut *= tokenScale; effReasoningOut *= tokenScale; effAudioOut *= tokenScale; effImageOut *= tokenScale;
      }

      var tokenCostUsd = (
          (uncachedTextIn * effIn) + (audioIn * effAudioIn) + (imageIn * effImageIn)
        + (cachedRead * effCached) + (cw5m * effCw5m) + (cw1h * effCw1h)
        + (visibleTextOut * effOut) + (reasoningOut * effReasoningOut)
        + (audioOut * effAudioOut) + (imageOut * effImageOut)
      ) / 1000000;

      var listCostUsd = tokenCostUsd + (webSearches * (m.webSearchCostPerQuery || 0)) + (m.requestFeeUsd || 0);
      var discountMult = aiCostToNum(ctx.getVariable("flow.discount_multiplier"), 1.0);
      if (discountMult <= 0) { discountMult = 1.0; }
      var combinedMult = Math.round(regionMult * svcMult * offPeakMult * discountMult * 10000) / 10000;
      var finalCostUsd = (billingMode === "ptu" || billingMode === "provisioned") ? 0 : (listCostUsd * discountMult);
      var costMicros = finalCostUsd > 0 ? Math.max(1, Math.round(finalCostUsd * 1000000)) : 0;

      ctx.setVariable("flow.context_tier", contextTierLabel);
      ctx.setVariable("flow.rate_multiplier", String(combinedMult));
      ctx.setVariable("flow.list_cost_usd", listCostUsd.toFixed(6));
      ctx.setVariable("flow.tx_cost_usd", finalCostUsd.toFixed(6));
      ctx.setVariable("flow.tx_cost_micros", String(costMicros));
      return { costUsd: finalCostUsd, listCostUsd: listCostUsd, costMicros: costMicros, region: region, contextTier: contextTierLabel, serviceTier: serviceTier, multiplier: combinedMult };
    }
    """)

JS_PREP_RATE_LOOKUP = textwrap.dedent("""\
    // Lightweight standalone request-phase rate lookup & regional Vertex resolver (Rhino ES5).
    // Runs in ProxyEndpoint PostFlow Request (after /auto, canary & embeddings) WITHOUT loading CostEngine.js.
    (function () {
      function sanitizeKey(raw) {
        return String(raw || "").trim().toLowerCase().replace(/[^a-z0-9._-]/g, "-");
      }
      function extractEmbeddedRegion(rawModel) {
        var s = String(rawModel || "").trim().toLowerCase();
        var slashMatch = s.match(/^(?:bedrock|azure_ai)\\/([a-z]{2}(?:-[a-z0-9]+)*)\\//);
        if (slashMatch && slashMatch[1] && slashMatch[1] !== "claude_platform") { return slashMatch[1]; }
        var dotMatch = s.match(/^(global|us|eu|apac|au)\\.(?:anthropic|amazon|meta|mistral|cohere)\\./);
        return (dotMatch && dotMatch[1]) ? dotMatch[1] : "";
      }
      function normalizeBaseModel(rawModel) {
        var s = String(rawModel || "").trim();
        s = s.replace(/^(?:bedrock|azure_ai)\\/[a-z0-9_-]+\\//i, "");
        s = s.replace(/^(google|anthropic|anthropic-1p|openai|mistral|deepseek|azure|azure_ai|vertex_ai|bedrock|xai|cohere|meta|meta_llama|oci)\\//i, "");
        s = s.replace(/^(?:global|us|eu|apac|au)\\.(?=amazon\\.)/i, "");
        s = s.replace(/^(?:(?:global|us|eu|apac|au)\\.)?(?:anthropic|cohere|meta|mistral|xai)\\./i, "");
        s = s.replace(/^models\\//i, "").replace(/:\\d+$/, "");
        s = s.split("@")[0].replace(/-\\d{4}-\\d{2}-\\d{2}$/, "").replace(/-(\\d{8})$/, "");
        if (/^claude-/i.test(s)) { s = s.replace(/-v\\d+$/i, ""); }
        var lower = s.toLowerCase();
        if (/^(mistral-(?:large|medium|small)|codestral|devstral|magistral-(?:medium|small)|ministral-(?:3b|8b|14b))-\\d{4}$/.test(lower)) {
          return lower.replace(/-\\d{4}$/, "-latest");
        }
        return sanitizeKey(s);
      }
      function resolveBillingProvider(tp, baseModel, rawModel) {
        var raw = String(rawModel || "").toLowerCase();
        var p = String(tp || "google").toLowerCase();
        if (/^bedrock\\/|^(?:global|us|eu|apac|au)\\.(?:anthropic|amazon|meta|mistral|cohere)\\.|^amazon\\./.test(raw) || /^amazon\\./.test(baseModel)) { return "bedrock"; }
        if (p === "anthropic") { return "vertex-anthropic"; }
        if (p === "ext-anthropic") { return "anthropic-1p"; }
        if (p === "ext-openai") { return "openai"; }
        if (p === "ext-azure") { return "azure"; }
        if (p === "ext-mistral") { return "mistral"; }
        if (p === "ext-deepseek") { return "deepseek"; }
        if (/^grok-/.test(baseModel) || /^xai\\//.test(raw)) { return "xai"; }
        if (/^(command-|embed-v)/.test(baseModel) || /^cohere\\//.test(raw)) { return "cohere"; }
        if (/^llama-/.test(baseModel) || /^meta[_-]/.test(raw)) { return "meta"; }
        if (/^(mistral-|codestral|devstral|magistral|ministral|pixtral)/.test(baseModel)) { return "mistral"; }
        if (/^deepseek-/.test(baseModel)) { return "deepseek"; }
        if (p === "openai") {
          if (/^claude/.test(baseModel)) { return "vertex-anthropic"; }
          if (/^(gpt-|o[1345](-|$)|text-embedding-3-)/.test(baseModel)) { return "openai"; }
          return "google";
        }
        return "google";
      }

      var fallbackUsed = String(context.getVariable("flow.fallback_used") || "") === "true";
      var finopsPol = {};
      var rawPol = context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.finops.policy");
      if (rawPol) { try { finopsPol = JSON.parse(String(rawPol)) || {}; } catch (e) { finopsPol = {}; } }

      var bMode = sanitizeKey(
        context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.finops.billing_mode")
        || finopsPol.billingMode || "payg"
      ) || "payg";
      var vtxReqType = String(context.getVariable("flow.vertex_request_type") || "");
      if (vtxReqType === "dedicated") { bMode = "ptu"; }
      else if (vtxReqType === "shared") { bMode = "payg"; }

      var dMultRaw = parseFloat(
        context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.finops.discount_multiplier")
        || finopsPol.discountMultiplier || "1"
      );
      var dMult = (isNaN(dMultRaw) || !isFinite(dMultRaw) || dMultRaw <= 0) ? 1.0 : dMultRaw;
      context.setVariable("flow.billing_mode", bMode);
      context.setVariable("flow.discount_multiplier", String(dMult));

      var rawModel = String(context.getVariable("flow.raw_model") || "");
      var activeModel = String(context.getVariable("flow.model") || context.getVariable("flow.target_model") || rawModel || "default");
      var baseModel = normalizeBaseModel(activeModel) || "default";
      var prefixSource = (rawModel && normalizeBaseModel(rawModel) === baseModel) ? rawModel : activeModel;

      var defaultReg = sanitizeKey((typeof properties !== "undefined" && properties && properties.defaultRegion) || "global") || "global";
      var region = defaultReg;
      var reqReg = "", embReg = "", prodReg = "";
      if (fallbackUsed) {
        region = "global";
      } else {
        var allowAttr = context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.allow_region_override");
        var allowOverride = (allowAttr !== null && allowAttr !== "")
          ? String(allowAttr).toLowerCase() !== "false"
          : (finopsPol.allowRegionOverride !== false);
        reqReg = allowOverride ? String(context.getVariable("flow.requested_region") || "") : "";
        embReg = extractEmbeddedRegion(prefixSource);
        prodReg = String(
          context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.region")
          || context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.vertex_region")
          || finopsPol.region || ""
        );
        var candidate = sanitizeKey(reqReg || embReg || prodReg || defaultReg);
        if (candidate && /^[a-z0-9-]+$/.test(candidate)) { region = candidate; }
      }

      var tp = String(context.getVariable("flow.target_provider") || "google");
      var billingProvider = resolveBillingProvider(tp, baseModel, prefixSource);
      if ((tp === "ext-openai" || tp === "ext-anthropic" || tp === "ext-mistral" || tp === "ext-deepseek") && !reqReg && !embReg && !prodReg) {
        region = "global";
      } else if (tp === "ext-azure" && !reqReg && !embReg && !prodReg) {
        var azReg = sanitizeKey(context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.azure_region") || "eastus");
        if (azReg && /^[a-z0-9-]+$/.test(azReg)) { region = azReg; }
      } else if (billingProvider === "bedrock" && !reqReg && !embReg && !prodReg) {
        region = "us-east-1";
      }

      var vtxLoc = (billingProvider === "google" || billingProvider === "vertex-anthropic") ? region : "global";
      context.setVariable("flow.target_region", region);
      context.setVariable("flow.vertex_location", vtxLoc);
      context.setVariable("flow.vertex_host", vtxLoc === "global" ? "aiplatform.googleapis.com" : (vtxLoc + "-aiplatform.googleapis.com"));
      context.setVariable("flow.rate_base_model", baseModel);
      context.setVariable("flow.rate_billing_provider", billingProvider);
      context.setVariable("flow.kvm_key_model", "model__" + baseModel);
      context.setVariable("flow.kvm_key_provider", "provider__" + billingProvider);
      context.setVariable("flow.rate_shard_model", "");
      context.setVariable("flow.rate_shard_provider", "");
    })();
    """)

JS_CALCULATE_COST = textwrap.dedent("""\
    // Buffered PostFlow cost calculation using pre-flattened KVM shards & native EV-* variables.
    // Eliminates JSON.parse(response.content) on 99.9% of buffered text/embedding responses by
    // gating body parsing behind fast C-string indexOf() checks for AUDIO/IMAGE/webSearch/billed_units.
    (function () {
      var promptTokens = aiCostToInt(context.getVariable("flow.promptTokenCount"));
      var rawCached = aiCostToInt(context.getVariable("flow.cachedTokenCount"))
        || aiCostToInt(context.getVariable("flow.deepseekCacheHitTokens"));
      var cachedTokens = rawCached > promptTokens ? promptTokens : rawCached;
      var candidatesTokens = aiCostToInt(context.getVariable("flow.candidatesTokenCount"));
      var thoughtsTokens = aiCostToInt(context.getVariable("flow.thoughtsTokenCount"));
      var existingTotal = aiCostToInt(context.getVariable("flow.totalTokenCount"));
      var audioIn = aiCostToInt(context.getVariable("flow.audioInputTokenCount"));
      var audioOut = aiCostToInt(context.getVariable("flow.audioOutputTokenCount"));
      var imageIn = aiCostToInt(context.getVariable("flow.imageInputTokenCount"));
      var imageOut = aiCostToInt(context.getVariable("flow.imageOutputTokenCount"));
      var webSearches = aiCostToInt(context.getVariable("flow.webSearchRequests"));

      var tp = String(context.getVariable("flow.target_provider") || "google");
      if (tp !== "embeddings") {
        var bodyStr = context.getVariable("response.content");
        if (bodyStr) {
          var s = String(bodyStr);
          var hasGeminiNested = (tp === "google") && (
            s.indexOf('"AUDIO"') !== -1 || s.indexOf('"IMAGE"') !== -1 || s.indexOf('"webSearchQueries"') !== -1
          );
          var hasOpenAISearch = (s.indexOf('"web_search_call"') !== -1);
          var hasCohereBilled = (promptTokens === 0 && s.indexOf('"billed_units"') !== -1);
          if (hasGeminiNested || hasOpenAISearch || hasCohereBilled) {
            try {
              var parsed = JSON.parse(s);
              if (hasGeminiNested) {
                var um = parsed.usageMetadata || {};
                var pDetails = um.promptTokensDetails || [];
                var gAudIn = 0, gImgIn = 0;
                for (var i = 0; i < pDetails.length; i++) {
                  var pm = String((pDetails[i] && pDetails[i].modality) || "").toUpperCase();
                  if (pm === "AUDIO") { gAudIn += aiCostToInt(pDetails[i].tokenCount); }
                  else if (pm === "IMAGE") { gImgIn += aiCostToInt(pDetails[i].tokenCount); }
                }
                if (gAudIn > 0) { audioIn = gAudIn; }
                if (gImgIn > 0) { imageIn = gImgIn; }
                var cDetails = um.candidatesTokensDetails || [];
                var gAudOut = 0, gImgOut = 0;
                for (var j = 0; j < cDetails.length; j++) {
                  var cm = String((cDetails[j] && cDetails[j].modality) || "").toUpperCase();
                  if (cm === "AUDIO") { gAudOut += aiCostToInt(cDetails[j].tokenCount); }
                  else if (cm === "IMAGE") { gImgOut += aiCostToInt(cDetails[j].tokenCount); }
                }
                if (gAudOut > 0) { audioOut = gAudOut; }
                if (gImgOut > 0) { imageOut = gImgOut; }
                var gm = parsed.candidates && parsed.candidates[0] && parsed.candidates[0].groundingMetadata;
                if (gm && gm.webSearchQueries && gm.webSearchQueries.length) {
                  webSearches = gm.webSearchQueries.length;
                }
              }
              if (hasOpenAISearch && parsed.output && parsed.output.length) {
                var oaiSearches = 0;
                for (var oi = 0; oi < parsed.output.length; oi++) {
                  if (parsed.output[oi] && parsed.output[oi].type === "web_search_call") { oaiSearches++; }
                }
                if (oaiSearches > 0) { webSearches = oaiSearches; }
              }
              if (hasCohereBilled && parsed.usage && parsed.usage.billed_units) {
                var bu = parsed.usage.billed_units;
                promptTokens = aiCostToInt(bu.input_tokens);
                candidatesTokens = aiCostToInt(bu.output_tokens);
                if (bu.search_units) { webSearches = aiCostToInt(bu.search_units); }
                context.setVariable("flow.promptTokenCount", String(promptTokens));
              }
            } catch (e) { /* non-JSON body */ }
          }
        }
      }

      // Auto-detect additive (Vertex Gemini) vs inclusive (OpenAI 1P) reasoning/thoughts tokens.
      var addThoughts = (tp === "google")
        ? thoughtsTokens
        : ((thoughtsTokens > 0 && existingTotal >= (promptTokens + candidatesTokens + thoughtsTokens)) ? thoughtsTokens : 0);
      var effectiveOutputTokens = candidatesTokens + addThoughts;
      var computedTotal = promptTokens + effectiveOutputTokens;
      var totalTokens = existingTotal > computedTotal ? existingTotal : computedTotal;

      context.setVariable("flow.cachedTokenCount", String(cachedTokens));
      context.setVariable("flow.candidatesTokenCount", String(effectiveOutputTokens));
      context.setVariable("flow.totalTokenCount", String(totalTokens));
      if (webSearches > 0) { context.setVariable("flow.webSearchRequests", String(webSearches)); }

      // Reconcile authoritative Vertex trafficType & Azure x-ms-region response telemetry.
      var evalOpts = {
        promptTokens: promptTokens,
        cachedReadTokens: cachedTokens,
        audioInputTokens: audioIn,
        imageInputTokens: imageIn,
        effectiveOutputTokens: effectiveOutputTokens,
        reasoningTokens: thoughtsTokens,
        audioOutputTokens: audioOut,
        imageOutputTokens: imageOut,
        webSearchQueries: webSearches
      };
      var vtxTraffic = String(context.getVariable("flow.vertexTrafficType") || "").toUpperCase();
      if (vtxTraffic === "PROVISIONED_THROUGHPUT") { evalOpts.billingMode = "ptu"; }
      else if (vtxTraffic === "ON_DEMAND") { evalOpts.billingMode = "payg"; evalOpts.serviceTier = "standard"; }
      else if (vtxTraffic === "ON_DEMAND_PRIORITY") { evalOpts.billingMode = "payg"; evalOpts.serviceTier = "priority"; }
      else if (vtxTraffic === "ON_DEMAND_FLEX") { evalOpts.billingMode = "payg"; evalOpts.serviceTier = "flex"; }

      var msReg = String(context.getVariable("response.header.x-ms-region") || "").trim().toLowerCase().replace(/\\s+/g, "");
      if (msReg && /^[a-z0-9-]+$/.test(msReg)) { evalOpts.region = msReg; }

      aiCostEvaluateAndSet(context, evalOpts);
    })();
    """)

JS_STREAM_METRICS = textwrap.dedent("""\
    // Process each SSE chunk inside <EventFlow> for Gemini (:streamGenerateContent?alt=sse) and OpenAI SSE.
    // IMPORTANT: Always reset flow.stream_done to "false" on line 1 so trailing events like "data: [DONE]"
    // never re-trigger LTQ-TokenCountSSE or DC-ModelAnalytics a second time.
    context.setVariable("flow.stream_done", "false");
    context.setVariable("flow.currentChunkText", "");
    try {
      var raw = context.getVariable("response.event.current.data") || "";
      if (raw) {
        var lines = String(raw).split("\\n");
        for (var i = 0; i < lines.length; i++) {
          var line = lines[i].trim();
          if (!line) { continue; }
          if (line.indexOf("data:") === 0) { line = line.substring(5).trim(); }
          if (!line || line === "[DONE]" || line.charAt(0) !== "{") { continue; }
          var ev = JSON.parse(line), deltaText = "";
          if (ev.modelVersion) { context.setVariable("flow.responseModelVersion", String(ev.modelVersion)); }
          else if (ev.model) { context.setVariable("flow.responseModelVersion", String(ev.model)); }

          if (ev.candidates && ev.candidates.length && ev.candidates[0].content && ev.candidates[0].content.parts) {
            var parts = ev.candidates[0].content.parts;
            for (var p = 0; p < parts.length; p++) {
              if (parts[p] && typeof parts[p].text === "string" && !parts[p].thought) {
                deltaText += parts[p].text;
              }
            }
          } else if (ev.choices && ev.choices.length && ev.choices[0].delta && typeof ev.choices[0].delta.content === "string") {
            deltaText = ev.choices[0].delta.content;
          }
          if (deltaText) {
            context.setVariable("flow.currentChunkText", deltaText);
            var prev = context.getVariable("flow.responseText") || "";
            if (prev.length < 4096) {
              context.setVariable("flow.responseText", (prev + deltaText).substring(0, 4096));
            }
          }

          var u = ev.usageMetadata;
          if (u) {
            var gp = u.promptTokenCount || 0, gc = u.cachedContentTokenCount || 0;
            var gcand = u.candidatesTokenCount || 0, gth = u.thoughtsTokenCount || 0;
            var gtot = u.totalTokenCount !== undefined ? u.totalTokenCount : (gp + gcand + gth);
            var gAudIn = 0, gImgIn = 0, gAudOut = 0, gImgOut = 0;
            if (u.promptTokensDetails && u.promptTokensDetails.length) {
              for (var pi = 0; pi < u.promptTokensDetails.length; pi++) {
                var pMod = String((u.promptTokensDetails[pi] && u.promptTokensDetails[pi].modality) || "").toUpperCase();
                if (pMod === "AUDIO") { gAudIn += u.promptTokensDetails[pi].tokenCount || 0; }
                else if (pMod === "IMAGE") { gImgIn += u.promptTokensDetails[pi].tokenCount || 0; }
              }
            }
            if (u.candidatesTokensDetails && u.candidatesTokensDetails.length) {
              for (var ci = 0; ci < u.candidatesTokensDetails.length; ci++) {
                var cMod = String((u.candidatesTokensDetails[ci] && u.candidatesTokensDetails[ci].modality) || "").toUpperCase();
                if (cMod === "AUDIO") { gAudOut += u.candidatesTokensDetails[ci].tokenCount || 0; }
                else if (cMod === "IMAGE") { gImgOut += u.candidatesTokensDetails[ci].tokenCount || 0; }
              }
            }
            var sTraffic = String(u.trafficType || "").toUpperCase();
            var sBMode = "", sSvcTier = "";
            if (sTraffic === "PROVISIONED_THROUGHPUT") { sBMode = "ptu"; }
            else if (sTraffic === "ON_DEMAND") { sBMode = "payg"; sSvcTier = "standard"; }
            else if (sTraffic === "ON_DEMAND_PRIORITY") { sBMode = "payg"; sSvcTier = "priority"; }
            else if (sTraffic === "ON_DEMAND_FLEX") { sBMode = "payg"; sSvcTier = "flex"; }
            if (sBMode) { context.setVariable("flow.billing_mode", sBMode); }
            if (sSvcTier) { context.setVariable("flow.service_tier", sSvcTier); }
            context.setVariable("flow.promptTokenCount", String(gp));
            context.setVariable("flow.cachedTokenCount", String(gc));
            context.setVariable("flow.candidatesTokenCount", String(gcand + gth));
            context.setVariable("flow.thoughtsTokenCount", String(gth));
            context.setVariable("flow.totalTokenCount", String(gtot));
            // Intermediate Gemini chunks can carry candidatesTokenCount; only finishReason marks the single final chunk.
            if (ev.candidates && ev.candidates[0] && ev.candidates[0].finishReason) {
              context.setVariable("flow.stream_done", "true");
              if (typeof aiCostEvaluateAndSet === "function") {
                var sseEval = {
                  promptTokens: gp, cachedReadTokens: gc, audioInputTokens: gAudIn, imageInputTokens: gImgIn,
                  effectiveOutputTokens: gcand + gth, reasoningTokens: gth, audioOutputTokens: gAudOut, imageOutputTokens: gImgOut
                };
                if (sBMode) { sseEval.billingMode = sBMode; }
                if (sSvcTier) { sseEval.serviceTier = sSvcTier; }
                aiCostEvaluateAndSet(context, sseEval);
              }
            }
          } else if (ev.usage && (ev.usage.total_tokens !== undefined || ev.usage.prompt_tokens !== undefined)) {
            var oaiP = ev.usage.prompt_tokens || 0, oaiC = ev.usage.completion_tokens || 0;
            var oaiCached = (ev.usage.prompt_tokens_details && ev.usage.prompt_tokens_details.cached_tokens) || ev.usage.prompt_cache_hit_tokens || 0;
            var oaiAudIn = (ev.usage.prompt_tokens_details && ev.usage.prompt_tokens_details.audio_tokens) || 0;
            var oaiImgIn = (ev.usage.prompt_tokens_details && ev.usage.prompt_tokens_details.image_tokens) || 0;
            var oaiReason = (ev.usage.completion_tokens_details && ev.usage.completion_tokens_details.reasoning_tokens) || 0;
            var oaiAudOut = (ev.usage.completion_tokens_details && ev.usage.completion_tokens_details.audio_tokens) || 0;
            var oaiImgOut = (ev.usage.completion_tokens_details && ev.usage.completion_tokens_details.image_tokens) || 0;
            var oaiRawTot = ev.usage.total_tokens !== undefined ? ev.usage.total_tokens : (oaiP + oaiC);
            var oaiAddReason = (oaiReason > 0 && oaiRawTot >= (oaiP + oaiC + oaiReason)) ? oaiReason : 0;
            var oaiOut = oaiC + oaiAddReason;
            var oaiT = oaiRawTot > (oaiP + oaiOut) ? oaiRawTot : (oaiP + oaiOut);
            context.setVariable("flow.promptTokenCount", String(oaiP));
            context.setVariable("flow.cachedTokenCount", String(oaiCached));
            context.setVariable("flow.candidatesTokenCount", String(oaiOut));
            context.setVariable("flow.thoughtsTokenCount", String(oaiReason));
            context.setVariable("flow.totalTokenCount", String(oaiT));
            context.setVariable("flow.stream_done", "true");
            if (typeof aiCostEvaluateAndSet === "function") {
              var oaiEval = {
                promptTokens: oaiP, cachedReadTokens: oaiCached, audioInputTokens: oaiAudIn, imageInputTokens: oaiImgIn,
                effectiveOutputTokens: oaiOut, reasoningTokens: oaiReason, audioOutputTokens: oaiAudOut, imageOutputTokens: oaiImgOut
              };
              if (ev.service_tier && typeof ev.service_tier === "string") { oaiEval.serviceTier = ev.service_tier; }
              aiCostEvaluateAndSet(context, oaiEval);
            }
          }
        }
      }
    } catch (e) { /* non-JSON SSE event: ignore */ }
    """)

JS_OPENAI_REQ = textwrap.dedent("""\
    // Normalize OpenAI / Azure OpenAI Chat Completions payload for Vertex AI's OpenAI-compatible endpoint:
    //   1. Prefix model with "google/" (required by /endpoints/openapi/chat/completions).
    //   2. Inject stream_options: {include_usage: true} on SSE streams so Vertex emits final token usage before [DONE].
    try {
      var b = JSON.parse(context.getVariable("request.content") || "{}");
      var routed = context.getVariable("flow.auto_routed") === "true" ? context.getVariable("flow.model") : "";
      var m = routed || (b.model && b.model !== "auto" ? b.model : "") || context.getVariable("flow.model") || properties.defaultModel;
      m = String(m).replace(/^google\\//, "");
      context.setVariable("flow.model", m);
      if (!context.getVariable("flow.quota_model")) {
        context.setVariable("flow.quota_model", m.split("@")[0]);
      }
      b.model = "google/" + m;
      if (context.getVariable("flow.is_streaming") === "true" || b.stream === true) {
        b.stream = true;
        b.stream_options = b.stream_options || {};
        b.stream_options.include_usage = true;
      }
      context.setVariable("request.content", JSON.stringify(b));
    } catch (e) {
      context.setVariable("flow.openai_prep_error", String(e));
    }
    """)

JS_CLAUDE_REQ = textwrap.dedent("""\
    // Prepare Anthropic-on-Vertex request (:rawPredict / :streamRawPredict / :countTokens).
    // Supports BOTH Gemini generateContent callers (one client contract) AND native Anthropic Messages callers
    // (Claude Code / Claude Desktop / Anthropic SDK). Filters 1P-only anthropic-beta flags that Vertex AI rejects
    // with HTTP 400 and normalizes -YYYYMMDD model suffixes to @YYYYMMDD without mutating flow.quota_model.
    try {
      var rawModel = String(context.getVariable("flow.model") || "");
      var suffix = String(context.getVariable("proxy.pathsuffix") || "");
      var isCountTokens = /(:countTokens|\/count_tokens)$/i.test(suffix);
      var isStream = !isCountTokens && (context.getVariable("flow.is_streaming") === "true");
      var body = JSON.parse(context.getVariable("request.content") || "{}");
      if (!rawModel && body.model) { rawModel = String(body.model); }
      // Map Anthropic 1P date suffix (-20250514) to Vertex version separator (@20250514) for target.url.
      var targetModel = rawModel.replace(/-(\\d{8})$/, "@$1");
      context.setVariable("flow.target_model", targetModel);
      context.setVariable("flow.claude_action", isCountTokens ? "countTokens" : "rawPredict");

      // Filter request.header.anthropic-beta to flags supported by Vertex AI (prevents 1P flag HTTP 400 storms).
      var betaHdr = context.getVariable("request.header.anthropic-beta");
      if (betaHdr) {
        var isHaiku = /haiku/i.test(targetModel);
        var allowed = {
          "claude-code-20250219": true,
          "interleaved-thinking-2025-05-14": true,
          "context-management-2025-06-27": true,
          "thinking-token-count-2026-05-13": !isHaiku,
          "advanced-tool-use-2025-11-20": true,
          "effort-2025-11-24": true,
          "token-efficient-tools-2025-02-19": true,
          "computer-use-2025-01-24": true,
          "context-1m-2025-08-07": true,
          "extended-cache-ttl-2025-04-11": true
        };
        var flags = String(betaHdr).split(","), kept = [];
        for (var f = 0; f < flags.length; f++) {
          var fl = flags[f].trim();
          if (fl && allowed[fl]) { kept.push(fl); }
        }
        if (kept.length) {
          context.setVariable("request.header.anthropic-beta", kept.join(","));
        } else if (typeof context.removeVariable === "function") {
          context.removeVariable("request.header.anthropic-beta");
        } else {
          context.setVariable("request.header.anthropic-beta", "");
        }
      }

      var isArr = function (v) { return Object.prototype.toString.call(v) === "[object Array]"; };
      if (isArr(body.contents)) {
        var msgs = [], lastId = {}, seq = 0;
        for (var i = 0; i < body.contents.length; i++) {
          var item = body.contents[i] || {}, role = item.role === "model" ? "assistant" : "user";
          var blocks = [], results = [], parts = item.parts || [];
          for (var j = 0; j < parts.length; j++) {
            var pt = parts[j];
            if (!pt) { continue; }
            if (pt.text) { blocks.push({ type: "text", text: pt.text }); }
            else if (pt.functionCall) {
              var id = pt.functionCall.id || ("toolu_" + (++seq));
              lastId[pt.functionCall.name] = id;
              blocks.push({ type: "tool_use", id: id, name: pt.functionCall.name, input: pt.functionCall.args || {} });
            } else if (pt.functionResponse) {
              var fr = pt.functionResponse, r = fr.response;
              results.push({ type: "tool_result", tool_use_id: fr.id || lastId[fr.name] || ("toolu_" + fr.name),
                             content: typeof r === "string" ? r : JSON.stringify(r === undefined ? {} : r) });
            }
          }
          if (results.length) { msgs.push({ role: "user", content: results.concat(blocks) }); continue; }
          if (blocks.length) { msgs.push({ role: role, content: blocks }); }
        }
        // Anthropic requires alternating roles: merge neighbours with the same role.
        var merged = [];
        for (var k = 0; k < msgs.length; k++) {
          var prev = merged[merged.length - 1];
          if (prev && prev.role === msgs[k].role) { prev.content = prev.content.concat(msgs[k].content); }
          else { merged.push(msgs[k]); }
        }
        var out = { anthropic_version: "vertex-2023-10-16", messages: merged, max_tokens: 1024 };
        if (isStream) { out.stream = true; }
        if (body.systemInstruction && isArr(body.systemInstruction.parts)) {
          var sys = [];
          for (var s = 0; s < body.systemInstruction.parts.length; s++) {
            if (body.systemInstruction.parts[s] && body.systemInstruction.parts[s].text) { sys.push(body.systemInstruction.parts[s].text); }
          }
          if (sys.length) { out.system = sys.join("\\n"); }
        }
        var gc = body.generationConfig || {};
        if (gc.temperature !== undefined) { out.temperature = gc.temperature; }
        if (gc.maxOutputTokens !== undefined) { out.max_tokens = gc.maxOutputTokens; }
        if (gc.topP !== undefined) { out.top_p = gc.topP; }
        if (gc.stopSequences !== undefined) { out.stop_sequences = gc.stopSequences; }
        if (isArr(body.tools)) {
          var tools = [];
          for (var t = 0; t < body.tools.length; t++) {
            var decls = (body.tools[t] || {}).functionDeclarations || [];
            for (var d = 0; d < decls.length; d++) {
              tools.push({ name: decls[d].name, description: decls[d].description || "",
                           input_schema: decls[d].parameters || { type: "object", properties: {} } });
            }
          }
          if (tools.length) { out.tools = tools; if (out.max_tokens < 2048) { out.max_tokens = 2048; } }
        }
        context.setVariable("request.content", JSON.stringify(out));
        context.setVariable("flow.convert_claude_to_gemini_resp", "true");
      } else if (isArr(body.messages)) {
        if (context.getVariable("flow.client_format") === "openai") {
          // Translate OpenAI Chat Completions (messages, system/developer, tools, tool_calls, tool_choice, role:"tool") -> Anthropic Messages.
          var sysMsgs = [], anthMsgs = [];
          for (var oi = 0; oi < body.messages.length; oi++) {
            var om = body.messages[oi] || {};
            var oText = typeof om.content === "string" ? om.content :
              (isArr(om.content) ? om.content.filter(function (x) { return x && x.text; }).map(function (x) { return x.text; }).join("\\n") : "");
            if (om.role === "system" || om.role === "developer") {
              if (oText) { sysMsgs.push(oText); }
              continue;
            }
            var aRole = om.role === "assistant" ? "assistant" : "user";
            var aBlocks = [];
            if (om.role === "tool") {
              aBlocks.push({
                type: "tool_result",
                tool_use_id: om.tool_call_id || "toolu_unknown",
                content: oText || ""
              });
            } else {
              if (oText) { aBlocks.push({ type: "text", text: oText }); }
              if (om.role === "assistant" && isArr(om.tool_calls)) {
                for (var tcIdx = 0; tcIdx < om.tool_calls.length; tcIdx++) {
                  var tc = om.tool_calls[tcIdx] || {}, fn = tc["function"] || {};
                  var parsedArgs = {};
                  if (typeof fn.arguments === "string") {
                    try { parsedArgs = JSON.parse(fn.arguments || "{}"); } catch (ae) { parsedArgs = {}; }
                  } else if (fn.arguments && typeof fn.arguments === "object") {
                    parsedArgs = fn.arguments;
                  }
                  aBlocks.push({
                    type: "tool_use",
                    id: tc.id || ("toolu_" + (tcIdx + 1)),
                    name: fn.name || "",
                    input: parsedArgs
                  });
                }
              }
            }
            if (!aBlocks.length) { continue; }
            var prevA = anthMsgs[anthMsgs.length - 1];
            if (prevA && prevA.role === aRole) { prevA.content = prevA.content.concat(aBlocks); }
            else { anthMsgs.push({ role: aRole, content: aBlocks }); }
          }
          var oOut = {
            anthropic_version: "vertex-2023-10-16",
            messages: anthMsgs,
            max_tokens: body.max_completion_tokens || body.max_tokens || 1024
          };
          if (sysMsgs.length) { oOut.system = sysMsgs.join("\\n"); }
          if (body.temperature !== undefined) { oOut.temperature = body.temperature; }
          if (body.top_p !== undefined) { oOut.top_p = body.top_p; }
          if (isArr(body.tools) && body.tools.length) {
            var anthTools = [];
            for (var ot = 0; ot < body.tools.length; ot++) {
              var oTool = body.tools[ot] || {}, oFn = oTool["function"] || oTool;
              if (oFn && oFn.name) {
                anthTools.push({
                  name: oFn.name,
                  description: oFn.description || "",
                  input_schema: oFn.parameters || { type: "object", properties: {} }
                });
              }
            }
            if (anthTools.length) {
              oOut.tools = anthTools;
              if (oOut.max_tokens < 2048) { oOut.max_tokens = 2048; }
            }
          }
          if (body.tool_choice !== undefined) {
            if (body.tool_choice === "auto") { oOut.tool_choice = { type: "auto" }; }
            else if (body.tool_choice === "required") { oOut.tool_choice = { type: "any" }; }
            else if (body.tool_choice && typeof body.tool_choice === "object" && body.tool_choice["function"] && body.tool_choice["function"].name) {
              oOut.tool_choice = { type: "tool", name: body.tool_choice["function"].name };
            }
          }
          if (isStream) { oOut.stream = true; }
          context.setVariable("request.content", JSON.stringify(oOut));
          context.setVariable("flow.convert_claude_to_openai_resp", "true");
          context.setVariable("flow.convert_claude_to_gemini_resp", "false");
        } else {
          // Already Anthropic-shaped: add Vertex fields (except countTokens where anthropic_version is omitted) and drop "model".
          if (isCountTokens) {
            delete body.anthropic_version;
            delete body.max_tokens;
            delete body.stream;
          } else {
            if (!body.anthropic_version) { body.anthropic_version = "vertex-2023-10-16"; }
            if (!body.max_tokens) { body.max_tokens = 1024; }
            if (isStream) { body.stream = true; }
          }
          delete body.model;
          context.setVariable("request.content", JSON.stringify(body));
        }
      }
    } catch (e) {
      context.setVariable("flow.claude_prep_error", String(e));
    }
    """)

JS_CLAUDE_RESP = textwrap.dedent("""\
    // Extract Claude buffered usage (incl. cache_read_input_tokens / cache_creation_input_tokens) into flow.*
    // and (when flow.convert_claude_to_gemini_resp === "true") convert Anthropic Messages -> Gemini response. Rhino (ES5).
    // Note: Anthropic usage.input_tokens excludes cache_read_input_tokens and cache_creation_input_tokens, so
    // promptTokenCount = input_tokens + cache_read_input_tokens + cache_creation_input_tokens and
    // cachedContentTokenCount = cache_read_input_tokens.
    try {
      var c = JSON.parse(context.getVariable("response.content") || "{}");
      var u = c.usage || {};
      var rawIn = u.input_tokens || 0;
      var cacheRead = u.cache_read_input_tokens || 0;
      var cacheCreateTotal = u.cache_creation_input_tokens || 0;
      var ccObj = (u.cache_creation && typeof u.cache_creation === "object") ? u.cache_creation : {};
      var cw1h = 0, cw5m = 0;
      if (ccObj.ephemeral_1h_input_tokens !== undefined || ccObj.ephemeral_5m_input_tokens !== undefined) {
        cw1h = ccObj.ephemeral_1h_input_tokens || 0;
        cw5m = ccObj.ephemeral_5m_input_tokens !== undefined ? (ccObj.ephemeral_5m_input_tokens || 0) : Math.max(0, cacheCreateTotal - cw1h);
      } else if (cacheCreateTotal > 0) {
        if (String(context.getVariable("flow.requested_cache_ttl") || "5m") === "1h") { cw1h = cacheCreateTotal; }
        else { cw5m = cacheCreateTotal; }
      }
      if ((cw5m + cw1h) > cacheCreateTotal) { cacheCreateTotal = cw5m + cw1h; }
      var pin = rawIn + cacheRead + cacheCreateTotal;
      var pout = u.output_tokens || 0;
      var webSearches = (u.server_tool_use && u.server_tool_use.web_search_requests) || 0;
      if (u.input_tokens !== undefined || u.output_tokens !== undefined || u.cache_read_input_tokens !== undefined) {
        context.setVariable("flow.promptTokenCount", String(pin));
        context.setVariable("flow.cachedTokenCount", String(cacheRead));
        context.setVariable("flow.cacheWrite5mTokenCount", String(cw5m));
        context.setVariable("flow.cacheWrite1hTokenCount", String(cw1h));
        context.setVariable("flow.candidatesTokenCount", String(pout));
        context.setVariable("flow.totalTokenCount", String(pin + pout));
      }
      if (webSearches > 0) { context.setVariable("flow.webSearchRequests", String(webSearches)); }
      if (u.service_tier && typeof u.service_tier === "string") {
        context.setVariable("flow.service_tier", u.service_tier.toLowerCase());
      }
      if (Object.prototype.toString.call(c.content) === "[object Array]") {
        var parts = [], text = "", fullText = "", oaiToolCalls = [];
        for (var i = 0; i < c.content.length; i++) {
          var b = c.content[i] || {};
          if (b.type === "text" && b.text) { text += b.text; fullText += b.text; }
          else if (b.type === "tool_use") {
            if (text) { parts.push({ text: text }); text = ""; }
            parts.push({ functionCall: { id: b.id || "", name: b.name || "", args: b.input || {} } });
            oaiToolCalls.push({
              id: b.id || ("call_" + (oaiToolCalls.length + 1)),
              type: "function",
              "function": { name: b.name || "", arguments: JSON.stringify(b.input || {}) }
            });
          }
        }
        if (fullText) { context.setVariable("flow.responseText", fullText.substring(0, 4096)); }
        if (context.getVariable("flow.convert_claude_to_openai_resp") === "true") {
          var oaiFinish = c.stop_reason === "max_tokens" ? "length" : ((c.stop_reason === "tool_use" || oaiToolCalls.length) ? "tool_calls" : "stop");
          var oaiMsg = { role: "assistant", content: fullText || (oaiToolCalls.length ? null : "") };
          if (oaiToolCalls.length) { oaiMsg.tool_calls = oaiToolCalls; }
          context.setVariable("response.content", JSON.stringify({
            id: c.id || "chatcmpl-claude",
            object: "chat.completion",
            model: c.model || context.getVariable("flow.model") || "",
            choices: [{ index: 0, message: oaiMsg, finish_reason: oaiFinish }],
            usage: {
              prompt_tokens: pin,
              completion_tokens: pout,
              total_tokens: pin + pout,
              prompt_tokens_details: { cached_tokens: cacheRead }
            }
          }));
        } else if (context.getVariable("flow.convert_claude_to_gemini_resp") !== "false") {
          if (text) { parts.push({ text: text }); }
          if (!parts.length) { parts.push({ text: "" }); }
          var finish = c.stop_reason === "max_tokens" ? "MAX_TOKENS" : (c.stop_reason === "refusal" ? "SAFETY" : "STOP");
          var usageMeta = { promptTokenCount: pin, candidatesTokenCount: pout, totalTokenCount: pin + pout };
          if (cacheRead > 0) { usageMeta.cachedContentTokenCount = cacheRead; }
          context.setVariable("response.content", JSON.stringify({
            candidates: [{ content: { role: "model", parts: parts }, finishReason: finish }],
            usageMetadata: usageMeta,
            modelVersion: c.model || context.getVariable("flow.model")
          }));
        }
      }
    } catch (e) {
      context.setVariable("flow.claude_format_error", String(e));
    }
    """)

JS_CLAUDE_STREAM = textwrap.dedent("""\
    // Anthropic :streamRawPredict SSE event processor inside <EventFlow>.
    // Resets flow.stream_done = "false" on every chunk so trailing message_stop / ping events never
    // trigger LTQ-TokenCountSSE or DC-ModelAnalytics twice. Converts to Gemini SSE when
    // flow.convert_claude_to_gemini_resp === "true", or preserves native Anthropic SSE otherwise.
    context.setVariable("flow.stream_done", "false");
    context.setVariable("flow.currentChunkText", "");
    try {
      var raw = context.getVariable("response.event.current.data") || "";
      var convert = context.getVariable("flow.convert_claude_to_gemini_resp") === "true";
      var convertOpenAI = context.getVariable("flow.convert_claude_to_openai_resp") === "true";
      var mediate = convert || convertOpenAI;
      if (raw) {
        var ev = JSON.parse(raw), t = ev.type || "";
        var model = context.getVariable("flow.claude_stream_model") || context.getVariable("flow.model") || "";
        var emitGemini = function (obj) {
          var s = JSON.stringify(obj);
          context.setVariable("response.event.current.data", s);
          context.setVariable("response.event.current.content", "data: " + s + "\\n\\n");
        };
        var emitOpenAI = function (obj, done) {
          var s = JSON.stringify(obj);
          context.setVariable("response.event.current.data", s);
          context.setVariable("response.event.current.content", "data: " + s + "\\n\\n" + (done ? "data: [DONE]\\n\\n" : ""));
        };
        var suppress = function () {
          context.setVariable("response.event.current.data", "");
          context.setVariable("response.event.current.content", "");
        };
        if (t === "message_start") {
          var m = ev.message || {}, mu = m.usage || {};
          if (m.model) {
            model = m.model;
            context.setVariable("flow.claude_stream_model", model);
            context.setVariable("flow.responseModelVersion", model);
          }
          var mCacheRead = mu.cache_read_input_tokens || 0;
          var mCacheCreate = mu.cache_creation_input_tokens || 0;
          var mCcObj = (mu.cache_creation && typeof mu.cache_creation === "object") ? mu.cache_creation : {};
          var mCw1h = 0, mCw5m = 0;
          if (mCcObj.ephemeral_1h_input_tokens !== undefined || mCcObj.ephemeral_5m_input_tokens !== undefined) {
            mCw1h = mCcObj.ephemeral_1h_input_tokens || 0;
            mCw5m = mCcObj.ephemeral_5m_input_tokens !== undefined ? (mCcObj.ephemeral_5m_input_tokens || 0) : Math.max(0, mCacheCreate - mCw1h);
          } else if (mCacheCreate > 0) {
            if (String(context.getVariable("flow.requested_cache_ttl") || "5m") === "1h") { mCw1h = mCacheCreate; }
            else { mCw5m = mCacheCreate; }
          }
          if ((mCw5m + mCw1h) > mCacheCreate) { mCacheCreate = mCw5m + mCw1h; }
          var mTotalIn = (mu.input_tokens || 0) + mCacheRead + mCacheCreate;
          context.setVariable("flow.claude_input_tokens", String(mTotalIn));
          context.setVariable("flow.claude_cached_tokens", String(mCacheRead));
          context.setVariable("flow.cacheWrite5mTokenCount", String(mCw5m));
          context.setVariable("flow.cacheWrite1hTokenCount", String(mCw1h));
          context.setVariable("flow.promptTokenCount", String(mTotalIn));
          context.setVariable("flow.cachedTokenCount", String(mCacheRead));
          if (mediate) { suppress(); }
        } else if (t === "content_block_start") {
          var cb = ev.content_block || {};
          if (cb.type === "tool_use") {
            var nextIdx = parseInt(context.getVariable("flow.claude_tool_idx") || "-1", 10) + 1;
            context.setVariable("flow.claude_tool_idx", String(nextIdx));
            context.setVariable("flow.claude_tool_id", cb.id || ("call_" + nextIdx));
            context.setVariable("flow.claude_tool_name", cb.name || "");
            context.setVariable("flow.claude_tool_json", "");
            if (convertOpenAI) {
              emitOpenAI({
                id: "chatcmpl-claude",
                object: "chat.completion.chunk",
                model: model,
                choices: [{
                  index: 0,
                  delta: { tool_calls: [{ index: nextIdx, id: cb.id || ("call_" + nextIdx), type: "function", "function": { name: cb.name || "", arguments: "" } }] },
                  finish_reason: null
                }]
              }, false);
            } else if (convert) { suppress(); }
          } else if (mediate) { suppress(); }
        } else if (t === "content_block_delta") {
          var d = ev.delta || {};
          if (d.type === "text_delta" && d.text) {
            context.setVariable("flow.currentChunkText", d.text);
            var prevTxt = context.getVariable("flow.responseText") || "";
            if (prevTxt.length < 4096) {
              context.setVariable("flow.responseText", (prevTxt + d.text).substring(0, 4096));
            }
            if (convert) {
              emitGemini({ candidates: [{ content: { role: "model", parts: [{ text: d.text }] } }], modelVersion: model });
            } else if (convertOpenAI) {
              emitOpenAI({ id: "chatcmpl-claude", object: "chat.completion.chunk", model: model,
                           choices: [{ index: 0, delta: { content: d.text }, finish_reason: null }] }, false);
            }
          } else if (d.type === "input_json_delta") {
            var prev = context.getVariable("flow.claude_tool_json") || "";
            context.setVariable("flow.claude_tool_json", prev + (d.partial_json || ""));
            if (convertOpenAI && d.partial_json) {
              var curIdx = parseInt(context.getVariable("flow.claude_tool_idx") || "0", 10) || 0;
              emitOpenAI({
                id: "chatcmpl-claude",
                object: "chat.completion.chunk",
                model: model,
                choices: [{
                  index: 0,
                  delta: { tool_calls: [{ index: curIdx, "function": { arguments: d.partial_json } }] },
                  finish_reason: null
                }]
              }, false);
            } else if (mediate) { suppress(); }
          } else if (mediate) { suppress(); }
        } else if (t === "content_block_stop") {
          var tname = context.getVariable("flow.claude_tool_name") || "";
          if (tname) {
            var tid = context.getVariable("flow.claude_tool_id") || "", args = {};
            try { args = JSON.parse(context.getVariable("flow.claude_tool_json") || "{}"); } catch (je) { args = {}; }
            context.setVariable("flow.claude_tool_name", "");
            context.setVariable("flow.claude_tool_id", "");
            context.setVariable("flow.claude_tool_json", "");
            if (convert) {
              emitGemini({ candidates: [{ content: { role: "model", parts: [{ functionCall: { id: tid, name: tname, args: args } }] } }], modelVersion: model });
            } else if (convertOpenAI) { suppress(); }
          } else if (mediate) { suppress(); }
        } else if (t === "message_delta") {
          var pin = parseInt(context.getVariable("flow.claude_input_tokens") || context.getVariable("flow.promptTokenCount") || "0", 10) || 0;
          var cachedIn = parseInt(context.getVariable("flow.claude_cached_tokens") || context.getVariable("flow.cachedTokenCount") || "0", 10) || 0;
          if (ev.usage && ev.usage.cache_read_input_tokens !== undefined) {
            cachedIn = ev.usage.cache_read_input_tokens || 0;
          }
          var pout = (ev.usage && ev.usage.output_tokens) || 0;
          var cWebSearches = (ev.usage && ev.usage.server_tool_use && ev.usage.server_tool_use.web_search_requests) || 0;
          var tot = pin + pout;
          context.setVariable("flow.promptTokenCount", String(pin));
          context.setVariable("flow.cachedTokenCount", String(cachedIn));
          context.setVariable("flow.candidatesTokenCount", String(pout));
          context.setVariable("flow.totalTokenCount", String(tot));
          if (cWebSearches > 0) { context.setVariable("flow.webSearchRequests", String(cWebSearches)); }
          context.setVariable("flow.stream_done", "true");
          if (typeof aiCostEvaluateAndSet === "function") {
            var clEval = {
              promptTokens: pin,
              cachedReadTokens: cachedIn,
              cacheWrite5mTokens: aiCostToInt(context.getVariable("flow.cacheWrite5mTokenCount")),
              cacheWrite1hTokens: aiCostToInt(context.getVariable("flow.cacheWrite1hTokenCount")),
              effectiveOutputTokens: pout,
              webSearchQueries: cWebSearches
            };
            if (ev.usage && ev.usage.service_tier) { clEval.serviceTier = ev.usage.service_tier; }
            aiCostEvaluateAndSet(context, clEval);
          }
          if (convert) {
            var sr = (ev.delta && ev.delta.stop_reason) || "end_turn";
            var fin = sr === "max_tokens" ? "MAX_TOKENS" : (sr === "refusal" ? "SAFETY" : "STOP");
            var uMeta = { promptTokenCount: pin, candidatesTokenCount: pout, totalTokenCount: tot };
            if (cachedIn > 0) { uMeta.cachedContentTokenCount = cachedIn; }
            emitGemini({
              candidates: [{ content: { role: "model", parts: [{ text: "" }] }, finishReason: fin }],
              usageMetadata: uMeta,
              modelVersion: model
            });
          } else if (convertOpenAI) {
            var oSr = (ev.delta && ev.delta.stop_reason) || "end_turn";
            var oFin = oSr === "max_tokens" ? "length" : (oSr === "tool_use" ? "tool_calls" : "stop");
            emitOpenAI({
              id: "chatcmpl-claude",
              object: "chat.completion.chunk",
              model: model,
              choices: [{ index: 0, delta: {}, finish_reason: oFin }],
              usage: {
                prompt_tokens: pin,
                completion_tokens: pout,
                total_tokens: tot,
                prompt_tokens_details: { cached_tokens: cachedIn }
              }
            }, true);
          }
        } else if (mediate) {
          suppress();
        }
      }
    } catch (e) {
      context.setVariable("flow.claude_stream_error", String(e));
    }
    """)

JS_ROUTER_REQ = textwrap.dedent("""\
    // Builds the classifier request body for SC-ModelRouter with a dynamic category list & JSON responseSchema.
    // Categories resolve in order: API product attribute `routing.categories` -> policy `properties.categories`
    // -> default "coding,deep_reasoning,simple,general". Optional descriptions from `routing.category_descriptions` (JSON).
    (function () {
      var defaultDescs = {
        coding: "writing, reviewing, or debugging code",
        deep_reasoning: "multi-step analysis, math, architecture, or planning",
        simple: "short factual Q&A, formatting, or chit-chat",
        general: "everything else"
      };
      var rawCats = String(
        context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.categories")
        || (properties && properties.categories)
        || "coding,deep_reasoning,simple,general"
      );
      var parts = rawCats.split(","), cats = [];
      for (var i = 0; i < parts.length; i++) {
        var c = parts[i].trim();
        if (c && cats.indexOf(c) === -1) { cats.push(c); }
      }
      if (!cats.length) { cats = ["coding", "deep_reasoning", "simple", "general"]; }
      context.setVariable("flow.router_categories", cats.join(","));

      var descs = {};
      var rawDesc = context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.category_descriptions")
        || (properties && properties.categoryDescriptions) || "";
      if (rawDesc) {
        try { descs = JSON.parse(String(rawDesc)) || {}; } catch (e) { descs = {}; }
      }
      var catSpec = [];
      for (var j = 0; j < cats.length; j++) {
        var k = cats[j], d = descs[k] || defaultDescs[k] || "";
        catSpec.push(d ? (k + " (" + d + ")") : k);
      }
      var prompt = String(context.getVariable("flow.userPrompt") || "").substring(0, 4000);
      context.setVariable("flow.routerBody", JSON.stringify({
        contents: [{ role: "user", parts: [{ text:
          "Classify the user request into exactly one category from: " + catSpec.join(", ") +
          ". Return JSON with category and confidence (0.0 to 1.0).\\n\\nUser request:\\n" + prompt }] }],
        generationConfig: {
          temperature: 0, maxOutputTokens: 40,
          responseMimeType: "application/json",
          responseSchema: {
            type: "OBJECT",
            properties: {
              category: { type: "STRING", "enum": cats },
              confidence: { type: "NUMBER" }
            },
            required: ["category"]
          }
        }
      }));
    })();
    """)

JS_AUTO_ROUTING = textwrap.dedent("""\
    // Resolve classifier category -> model from API product attributes `routing.model.<category>`.
    // Adapts dynamically to whatever categories are configured via `routing.categories` (API product) or policy properties.
    // Supports BOTH Gemini-style (/models/auto:*) AND OpenAI-style (/v1/chat/completions with "model":"auto") callers:
    //   - OpenAI callers routing to Gemini stay on target_provider="openai" (Vertex OpenAI endpoint).
    //   - OpenAI callers routing to Claude switch to target_provider="anthropic" + convert_claude_to_openai_resp="true".
    // flow.quota_model stays "auto" so LLMTokenQuota continues to key on the "auto" operation.
    (function () {
      var rawCats = String(
        context.getVariable("flow.router_categories")
        || context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.categories")
        || (properties && properties.categories)
        || "coding,deep_reasoning,simple,general"
      );
      var parts = rawCats.split(","), cats = [];
      for (var i = 0; i < parts.length; i++) {
        var c = parts[i].trim();
        if (c && cats.indexOf(c) === -1) { cats.push(c); }
      }
      if (!cats.length) { cats = ["coding", "deep_reasoning", "simple", "general"]; }

      var fallback = String(
        context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.fallback_category")
        || (properties && properties.fallbackCategory)
        || (cats.indexOf("general") !== -1 ? "general" : cats[cats.length - 1])
      );
      var category = fallback, confidence = "";
      try {
        var r = JSON.parse(context.getVariable("routerResponse.content") || "{}");
        var t = r.candidates[0].content.parts[0].text;
        var parsed = JSON.parse(t);
        if (parsed && typeof parsed.category === "string" && cats.indexOf(parsed.category) !== -1) {
          category = parsed.category;
        }
        if (parsed && typeof parsed.confidence === "number" && !isNaN(parsed.confidence)) {
          confidence = parsed.confidence.toFixed(2);
        }
      } catch (e) { category = fallback; }

      var prefix = "verifyapikey.VA-VerifyAPIKey.apiproduct.routing.model.";
      var model = context.getVariable(prefix + category)
        || context.getVariable(prefix + fallback)
        || context.getVariable(prefix + "general")
        || (properties && properties.defaultModel) || "";

      context.setVariable("flow.auto_routed", "true");
      context.setVariable("flow.router_category", category);
      if (confidence) { context.setVariable("flow.router_confidence", confidence); }
      context.setVariable("flow.model", model);
      var isClaude = /^claude/.test(model);
      var isOpenAIClient = context.getVariable("flow.client_format") === "openai";
      if (isClaude) {
        context.setVariable("flow.target_provider", "anthropic");
        if (isOpenAIClient) {
          context.setVariable("flow.convert_claude_to_openai_resp", "true");
          context.setVariable("flow.convert_claude_to_gemini_resp", "false");
        }
      } else {
        context.setVariable("flow.target_provider", isOpenAIClient ? "openai" : "google");
      }
    })();
    """)

JS_BUDGET_STATUS = textwrap.dedent("""\
    // Compute developer/team dollar budget utilization & soft-warning headers from QC-DeductBudget micro-dollar counters.
    (function () {
      var usedMicros = parseInt(context.getVariable("ratelimit.QC-DeductBudget.used.count")
        || context.getVariable("ratelimit.QC-EnforceBudgetLimit.used.count") || "0", 10) || 0;
      var limitMicros = parseInt(context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.limit")
        || "100000000", 10) || 100000000;
      var warnPct = parseFloat(context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.warn_pct") || "80");
      if (isNaN(warnPct) || warnPct <= 0) { warnPct = 80; }
      var remMicros = Math.max(0, limitMicros - usedMicros);
      var pct = limitMicros > 0 ? (usedMicros / limitMicros) * 100 : 0;
      context.setVariable("flow.budget_used_usd", (usedMicros / 1000000).toFixed(6));
      context.setVariable("flow.budget_limit_usd", (limitMicros / 1000000).toFixed(2));
      context.setVariable("flow.budget_remaining_usd", (remMicros / 1000000).toFixed(6));
      context.setVariable("flow.budget_warning", pct >= warnPct ? "true" : "false");
    })();
    """)

JS_PREP_FALLBACK = textwrap.dedent("""\
    // Prepare automatic fallback request on upstream 429 / 5xx inside TargetEndpoint <FaultRules>.
    // Fallback model resolves from API product attribute `routing.fallback_model` -> policy `properties.fallbackModel`.
    (function () {
      var fbModel = String(
        context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.fallback_model")
        || (properties && properties.fallbackModel) || ""
      ).replace(/^google\\//, "");
      if (!fbModel) { return; }
      var status = String(context.getVariable("response.status.code") || context.getVariable("error.status.code") || "5xx");
      var isOpenAI = context.getVariable("flow.client_format") === "openai";
      var rawReq = context.getVariable("request.content") || "{}";
      var fbBody = rawReq;
      if (isOpenAI) {
        try {
          var b = JSON.parse(rawReq);
          b.model = "google/" + fbModel;
          b.stream = false;
          fbBody = JSON.stringify(b);
        } catch (e) {}
        context.setVariable("flow.fallback_api_version", "v1beta1");
        context.setVariable("flow.fallback_endpoint_path", "endpoints/openapi/chat/completions");
      } else {
        context.setVariable("flow.fallback_api_version", "v1");
        context.setVariable("flow.fallback_endpoint_path", "publishers/google/models/" + fbModel + ":generateContent");
      }
      context.setVariable("flow.fallback_used", "true");
      context.setVariable("flow.fallback_reason", "upstream_" + status);
      context.setVariable("flow.fallback_model", fbModel);
      context.setVariable("flow.model", fbModel);
      context.setVariable("flow.target_region", "global");
      context.setVariable("flow.fallback_body", fbBody);
    })();
    """)

JS_CANARY_SPLIT = textwrap.dedent("""\
    // Weighted canary / A-B model splitting driven by API product attribute `routing.canary.rules` (JSON):
    //   {"gemini-3.6-flash": [{"model": "gemini-3.6-flash", "weight": 90}, {"model": "gemini-3.8-flash", "weight": 10}]}
    // Sticky bucketing uses x-canary-key -> flow.userEmail -> messageid; keeps flow.quota_model unchanged.
    (function () {
      var rawRules = context.getVariable("verifyapikey.VA-VerifyAPIKey.apiproduct.routing.canary.rules");
      var model = String(context.getVariable("flow.model") || "");
      if (!rawRules || !model) { return; }
      var rules;
      try { rules = JSON.parse(String(rawRules)); } catch (e) { return; }
      var variants = rules && rules[model];
      if (!variants || Object.prototype.toString.call(variants) !== "[object Array]" || !variants.length) { return; }
      var totalWeight = 0;
      for (var i = 0; i < variants.length; i++) { totalWeight += Number(variants[i].weight) || 0; }
      if (totalWeight <= 0) { return; }
      var seed = String(context.getVariable("request.header.x-canary-key")
        || context.getVariable("flow.userEmail") || context.getVariable("messageid") || "");
      var hash = 0;
      for (var h = 0; h < seed.length; h++) { hash = ((hash * 31) + seed.charCodeAt(h)) % 100000; }
      var roll = (Math.abs(hash) % 10000) / 10000 * totalWeight;
      var acc = 0, chosen = variants[0].model;
      for (var j = 0; j < variants.length; j++) {
        acc += Number(variants[j].weight) || 0;
        if (roll < acc) { chosen = variants[j].model; break; }
      }
      if (chosen) {
        context.setVariable("flow.model", chosen);
        context.setVariable("flow.canary_bucket", chosen === model ? "control" : ("canary:" + chosen));
      }
    })();
    """)

JS_PREP_EMBEDDINGS = textwrap.dedent("""\
    // Translate OpenAI POST /v1/embeddings {model, input} -> Vertex AI {instances: [{content: ...}]}.
    (function () {
      var b = JSON.parse(context.getVariable("request.content") || "{}");
      var m = String(b.model || (properties && properties.defaultEmbeddingModel) || "text-embedding-005").replace(/^google\\//, "");
      if (/^text-embedding-3-/.test(m)) { m = (properties && properties.defaultEmbeddingModel) || "text-embedding-005"; }
      context.setVariable("flow.embedding_model", m);
      context.setVariable("flow.model", m);
      var inputs = Object.prototype.toString.call(b.input) === "[object Array]" ? b.input : [b.input || ""];
      var instances = [];
      for (var i = 0; i < inputs.length; i++) {
        instances.push({ content: String(inputs[i] || "") });
      }
      var payload = { instances: instances };
      if (b.dimensions) { payload.parameters = { outputDimensionality: Number(b.dimensions) }; }
      context.setVariable("request.content", JSON.stringify(payload));
    })();
    """)

JS_FORMAT_EMBEDDINGS = textwrap.dedent("""\
    // Translate Vertex AI :predict embeddings response -> OpenAI /v1/embeddings {object:"list", data:[...], usage}.
    try {
      var r = JSON.parse(context.getVariable("response.content") || "{}");
      var preds = r.predictions || [], data = [], totalTokens = 0;
      for (var i = 0; i < preds.length; i++) {
        var emb = (preds[i] && preds[i].embeddings) || {};
        data.push({ object: "embedding", index: i, embedding: emb.values || [] });
        if (emb.statistics && emb.statistics.token_count) { totalTokens += Number(emb.statistics.token_count) || 0; }
      }
      context.setVariable("flow.promptTokenCount", String(totalTokens));
      context.setVariable("flow.totalTokenCount", String(totalTokens));
      context.setVariable("response.content", JSON.stringify({
        object: "list",
        data: data,
        model: context.getVariable("flow.embedding_model") || context.getVariable("flow.model") || "",
        usage: { prompt_tokens: totalTokens, total_tokens: totalTokens }
      }));
    } catch (e) {
      context.setVariable("flow.embeddings_format_error", String(e));
    }
    """)

JS_PREP_RESPONSES = textwrap.dedent("""\
    // Translate OpenAI Responses API (POST /v1/responses {model, instructions, input, max_output_tokens, tools})
    // into Chat Completions shape so it runs through all existing targets, auto-routing, quotas, and cost calculation.
    (function () {
      var b = JSON.parse(context.getVariable("request.content") || "{}");
      var m = String(b.model || context.getVariable("flow.model") || (properties && properties.defaultModel) || "");
      context.setVariable("flow.is_responses_api", "true");
      context.setVariable("flow.client_format", "openai");
      if (m) {
        context.setVariable("flow.model", m);
        context.setVariable("flow.quota_model", m.split("@")[0]);
      }
      var msgs = [];
      if (b.instructions) { msgs.push({ role: "system", content: String(b.instructions) }); }
      if (typeof b.input === "string") {
        msgs.push({ role: "user", content: b.input });
      } else if (Object.prototype.toString.call(b.input) === "[object Array]") {
        for (var i = 0; i < b.input.length; i++) {
          var item = b.input[i];
          if (typeof item === "string") { msgs.push({ role: "user", content: item }); }
          else if (item && item.role) {
            var c = typeof item.content === "string" ? item.content :
              (Object.prototype.toString.call(item.content) === "[object Array]"
                ? item.content.map(function (p) { return (p && p.text) || ""; }).join("") : "");
            msgs.push({ role: item.role, content: c });
          }
        }
      }
      var cc = { model: m, messages: msgs };
      if (b.max_output_tokens !== undefined) { cc.max_completion_tokens = b.max_output_tokens; }
      if (b.temperature !== undefined) { cc.temperature = b.temperature; }
      if (b.top_p !== undefined) { cc.top_p = b.top_p; }
      if (b.tools !== undefined) { cc.tools = b.tools; }
      if (b.stream === true) { cc.stream = true; }
      context.setVariable("request.content", JSON.stringify(cc));
    })();
    """)

JS_FORMAT_RESPONSES = textwrap.dedent("""\
    // Wrap buffered OpenAI chat.completion JSON -> OpenAI Responses API object:"response".
    try {
      var c = JSON.parse(context.getVariable("response.content") || "{}");
      var msg = (c.choices && c.choices[0] && c.choices[0].message) || {};
      var u = c.usage || {};
      var pin = u.prompt_tokens || 0, pout = u.completion_tokens || 0;
      var cached = (u.prompt_tokens_details && u.prompt_tokens_details.cached_tokens) || 0;
      var outItems = [];
      if (msg.content) {
        outItems.push({
          id: "msg_" + (c.id || "1"),
          type: "message",
          role: "assistant",
          status: "completed",
          content: [{ type: "output_text", text: msg.content }]
        });
      }
      if (Object.prototype.toString.call(msg.tool_calls) === "[object Array]") {
        for (var i = 0; i < msg.tool_calls.length; i++) {
          var tc = msg.tool_calls[i] || {}, fn = tc["function"] || {};
          outItems.push({
            type: "function_call",
            call_id: tc.id || ("call_" + i),
            name: fn.name || "",
            arguments: fn.arguments || "{}"
          });
        }
      }
      context.setVariable("response.content", JSON.stringify({
        id: "resp_" + String(c.id || "gateway").replace(/^chatcmpl-/, ""),
        object: "response",
        status: "completed",
        model: c.model || context.getVariable("flow.model") || "",
        output: outItems,
        usage: {
          input_tokens: pin,
          output_tokens: pout,
          total_tokens: u.total_tokens || (pin + pout),
          input_tokens_details: { cached_tokens: cached }
        }
      }));
    } catch (e) {
      context.setVariable("flow.responses_format_error", String(e));
    }
    """)

JS_SELECT_EXT_PROVIDER = textwrap.dedent("""\
    // Route prefixed (openai/*, anthropic-1p/*, mistral/*, deepseek/*, azure/*) or bare known external models
    // (gpt-*, o1*, o3*, o4*, mistral-*, deepseek-*) to dedicated non-Vertex TargetEndpoints.
    (function () {
      var enabled = String((properties && properties.enabledProviders) || "").split(",");
      var has = function (p) { return enabled.indexOf(p) !== -1; };
      var raw = String(context.getVariable("flow.raw_model") || context.getVariable("flow.model") || "");
      if (!raw || raw === "auto") { return; }
      var provider = "", targetModel = raw;
      if (raw.indexOf("openai/") === 0 && has("openai")) { provider = "ext-openai"; targetModel = raw.substring(7); }
      else if (raw.indexOf("anthropic-1p/") === 0 && has("anthropic-1p")) { provider = "ext-anthropic"; targetModel = raw.substring(13); }
      else if (raw.indexOf("mistral/") === 0 && has("mistral")) { provider = "ext-mistral"; targetModel = raw.substring(8); }
      else if (raw.indexOf("deepseek/") === 0 && has("deepseek")) { provider = "ext-deepseek"; targetModel = raw.substring(9); }
      else if (raw.indexOf("azure/") === 0 && has("azure")) { provider = "ext-azure"; targetModel = raw.substring(6); }
      else if (/^(gpt-|o[134](-|$)|chatgpt-)/i.test(raw) && has("openai")) { provider = "ext-openai"; }
      else if (/^(mistral-|codestral|pixtral)/i.test(raw) && has("mistral")) { provider = "ext-mistral"; }
      else if (/^deepseek-/i.test(raw) && has("deepseek")) { provider = "ext-deepseek"; }
      if (provider) {
        context.setVariable("flow.target_provider", provider);
        context.setVariable("flow.target_model", targetModel);
        context.setVariable("flow.model", targetModel);
      }
    })();
    """)

JS_PREP_EXT_REQUEST = textwrap.dedent("""\
    // Normalize request body for direct non-Vertex upstreams (OpenAI, Mistral, DeepSeek, Azure, Anthropic 1P).
    try {
      var b = JSON.parse(context.getVariable("request.content") || "{}");
      var provider = String(context.getVariable("flow.target_provider") || "");
      var targetModel = String(context.getVariable("flow.target_model") || context.getVariable("flow.model") || "");
      var isStream = context.getVariable("flow.is_streaming") === "true" || b.stream === true;
      if (provider === "ext-anthropic") {
        // Direct Anthropic 1P /v1/messages requires "model" and max_tokens, no vertex anthropic_version.
        if (context.getVariable("flow.client_format") === "openai" && Object.prototype.toString.call(b.messages) === "[object Array]") {
          var sys = [], msgs = [];
          for (var i = 0; i < b.messages.length; i++) {
            var m = b.messages[i] || {};
            if (m.role === "system" || m.role === "developer") { if (m.content) { sys.push(String(m.content)); } }
            else { msgs.push({ role: m.role === "assistant" ? "assistant" : "user", content: m.content }); }
          }
          b = { model: targetModel, messages: msgs, max_tokens: b.max_completion_tokens || b.max_tokens || 1024 };
          if (sys.length) { b.system = sys.join("\\n"); }
          context.setVariable("flow.convert_claude_to_openai_resp", "true");
          context.setVariable("flow.convert_claude_to_gemini_resp", "false");
        } else {
          b.model = targetModel;
          if (!b.max_tokens) { b.max_tokens = 1024; }
          delete b.anthropic_version;
        }
        if (isStream) { b.stream = true; }
      } else {
        if (targetModel) { b.model = targetModel; }
        if (isStream) {
          b.stream = true;
          b.stream_options = b.stream_options || {};
          b.stream_options.include_usage = true;
        }
      }
      context.setVariable("request.content", JSON.stringify(b));
    } catch (e) {
      context.setVariable("flow.ext_prep_error", String(e));
    }
    """)

if __name__ == "__main__":
    main()
