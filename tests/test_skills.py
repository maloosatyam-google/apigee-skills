#!/usr/bin/env python3
"""Offline test suite for the Apigee skills repo (stdlib only; `node` optional for JS tests).

  python3 tests/test_skills.py            # or: make test
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SK = os.path.join(ROOT, "skills")
VALIDATE = os.path.join(SK, "apigee-proxy-builder", "scripts", "validate_bundle.py")
RECOMMEND = os.path.join(SK, "apigee-proxy-builder", "scripts", "recommend_policies.py")
API = os.path.join(SK, "apigee-proxy-builder", "scripts", "scaffold_api_proxy.py")
SF = os.path.join(SK, "apigee-proxy-builder", "scripts", "scaffold_shared_flow.py")
AI = os.path.join(SK, "apigee-ai-gateway", "scripts", "scaffold_ai_gateway.py")
MCP = os.path.join(SK, "apigee-mcp-gateway", "scripts", "scaffold_mcp_proxy.py")
CTL = os.path.join(SK, "apigee-proxy-lifecycle", "scripts", "apigee_ctl.py")
EDIT = os.path.join(SK, "apigee-proxy-lifecycle", "scripts", "bundle_edit.py")
DEPLOY = os.path.join(SK, "apigee-proxy-builder", "scripts", "deploy_bundle.sh")
PROVISION = os.path.join(SK, "apigee-x-provisioning", "scripts", "provision.py")
TF_MODULE = os.path.join(SK, "apigee-x-provisioning", "terraform")
SPEC = os.path.join(ROOT, "examples", "specs", "orders-v1.json")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def run(*args, ok=True, env=None, stdin=None):
    p = subprocess.run([str(a) for a in args], capture_output=True, text=True, env=env, input=stdin)
    if ok and p.returncode != 0:
        raise AssertionError(f"{' '.join(map(str, args))} failed ({p.returncode}):\n{p.stdout}\n{p.stderr}")
    if ok is False and p.returncode == 0:
        raise AssertionError(f"{' '.join(map(str, args))} unexpectedly succeeded:\n{p.stdout}")
    return p


def py(*args, **kw):
    return run(sys.executable, *args, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="apigee-skills-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, *parts):
        return os.path.join(self.tmp, *parts)

    def validate(self, d, strict=True):
        args = [VALIDATE, d] + (["--strict"] if strict else [])
        return py(*args)


class SkillLayout(unittest.TestCase):
    def test_every_skill_has_frontmatter_and_valid_links(self):
        import re
        for name in os.listdir(SK):
            md = os.path.join(SK, name, "SKILL.md")
            self.assertTrue(os.path.isfile(md), f"{name} has no SKILL.md")
            txt = open(md).read()
            self.assertTrue(txt.startswith("---\n"), f"{name}: missing frontmatter")
            fm = txt.split("---", 2)[1]
            self.assertIn(f"name: {name}", fm, f"{name}: frontmatter name must match folder")
            self.assertIn("description:", fm)
            for link in re.findall(r"\]\(((?:\.\./|references/|scripts/)[^)#\s]+)", txt):
                self.assertTrue(os.path.exists(os.path.normpath(os.path.join(SK, name, link))),
                                f"{name}/SKILL.md links to missing {link}")
        link_re = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]+)?\)")
        for dp, _, fns in os.walk(ROOT):
            if "/.git" in dp or "/.terraform" in dp or "/build" in dp:
                continue
            for fn in fns:
                if not fn.endswith(".md"):
                    continue
                p = os.path.join(dp, fn)
                txt = open(p).read()
                for target in link_re.findall(txt):
                    if target.startswith(("http://", "https://", "mailto:", "file://")):
                        self.assertNotIn("docs.apigee.com", target, f"legacy Edge doc URL in {p}: {target}")
                        continue
                    resolved = os.path.normpath(os.path.join(dp, target))
                    self.assertTrue(os.path.exists(resolved), f"{p} links to missing {target}")
        for mf in ("plugin.json", ".claude-plugin/plugin.json", "gemini-extension.json"):
            data = json.load(open(os.path.join(ROOT, mf)))
            self.assertEqual(data["name"], "apigee-skills")
            self.assertIn("description", data)
            self.assertIn("version", data)

    def test_no_demo_coupling(self):
        bad = ["maloosatyam.demo", "altostrat", "apigee-ai-gateway-demo", "ui/server/"]  # repo URL itself is fine
        for d, _, files in os.walk(ROOT):
            if "/.git" in d or "/tests" in d:
                continue
            for f in files:
                if f.endswith((".md", ".py", ".sh", ".json")):
                    txt = open(os.path.join(d, f), errors="ignore").read()
                    for b in bad:
                        self.assertNotIn(b, txt, f"{os.path.join(d, f)} references demo-specific '{b}'")


class Scaffolds(Base):
    def test_api_proxy_full(self):
        out = self.p("orders")
        py(API, "--out", out, "--name", "orders-v1", "--basepath", "/orders/v1", "--target",
           "https://mocktarget.apigee.net", "--auth", "apikey", "--quota", "--cors", "*", "--oas", SPEC,
           "--cache-ttl", "60", "--health", "--cloud-logging")
        self.validate(out)
        prod = json.load(open(os.path.join(out, "api_product.json")))
        resources = {o["resource"] for o in prod["operationGroup"]["operationConfigs"][0]["operations"]}
        self.assertIn("/orders/*", resources)
        xml = open(os.path.join(out, "apiproxy/proxies/default.xml")).read()
        self.assertLess(xml.index('name="Health"'), xml.index('name="NotFound"'))

    def test_api_proxy_variants(self):
        py(API, "--out", self.p("a"), "--name", "a", "--basepath", "/a", "--target-server", "ts1,ts2",
           "--auth", "oauth", "--token-endpoint", "--quota")
        self.validate(self.p("a"))
        py(API, "--out", self.p("b"), "--name", "b", "--basepath", "/b", "--target", "https://b-x.a.run.app",
           "--target-auth", "idtoken", "--auth", "jwt", "--jwks-url", "https://example.com/jwks",
           "--issuer", "https://issuer", "--jwt-quota", "60")
        self.validate(self.p("b"))
        py(API, "--out", self.p("c"), "--name", "c", "--basepath", "/c", "--target", "https://c", "--auth", "none")
        r = py(VALIDATE, self.p("c"))
        self.assertIn("no authentication policy", r.stdout)

    def test_shared_flow(self):
        py(SF, "--out", self.p("sf"), "--name", "sf-sec", "--features", "apikey,spikearrest,threat,strip-auth")
        self.validate(self.p("sf"))

    def test_ai_gateway_all_features(self):
        out = self.p("ai")
        py(AI, "--out", out, "--project", "p", "--token-quota", "--prompt-token-limit", "5000pm",
           "--armor-region", "us-central1", "--cache-region", "us-central1", "--index-endpoint-host", "h",
           "--index-endpoint-id", "e", "--index-id", "i", "--claude", "--openai", "--analytics", "--cost", "--auto-route")
        self.validate(out)
        xml = open(os.path.join(out, "apiproxy/proxies/default.xml")).read()
        self.assertLess(xml.index("KVM-GetModelRates"), xml.index("JS-CalculateCost"))
        self.assertLess(xml.index("EV-ModelResponse"), xml.index("JS-CalculateCost"))
        self.assertLess(xml.index("JS-CalculateCost"), xml.index("AM-SetResponseHeaders"))
        ev_model = open(os.path.join(out, "apiproxy/policies/EV-ModelResponse.xml")).read()
        self.assertIn("cachedContentTokenCount", ev_model)
        self.assertIn("thoughtsTokenCount", ev_model)
        ev_oai = open(os.path.join(out, "apiproxy/policies/EV-OpenAIResponse.xml")).read()
        self.assertIn("prompt_tokens_details.cached_tokens", ev_oai)
        hdrs = open(os.path.join(out, "apiproxy/policies/AM-SetResponseHeaders.xml")).read()
        self.assertIn("x-gateway-cached-tokens", hdrs)
        self.assertIn("x-gateway-cost-usd", hdrs)
        rc = json.load(open(os.path.join(out, "rate_card.json")))
        self.assertIn("cachedInput", rc["models"]["gemini-3.6-flash"])
        self.assertIn("cachedInput", rc["models"]["claude-haiku-5-5"])
        self.assertIn("cachedInput", rc["defaults"]["defaultModel"])
        shards = json.load(open(os.path.join(out, "rate_shards.json")))
        self.assertIn("model__gemini-3.6-flash", shards)
        self.assertIn("rate__defaults", shards)
        self.assertLess(xml.index('name="HealthProbe"'), xml.index('name="AutoRoutingFlow"'))
        self.assertLess(xml.index('name="ListModels"'), xml.index('name="AutoRoutingFlow"'))
        self.assertLess(xml.index('name="AutoRoutingFlow"'), xml.index('name="OpenAIAutoRoutingFlow"'))
        self.assertLess(xml.index('name="OpenAIAutoRoutingFlow"'), xml.index('name="AzureOpenAIAutoRoutingFlow"'))
        self.assertLess(xml.index('name="AzureOpenAIAutoRoutingFlow"'), xml.index('name="LLMTokenQuotaFlow"'))
        prod = json.load(open(os.path.join(out, "api_product.json")))
        models = [c["llmOperations"][0]["model"] for c in prod["llmOperationGroup"]["operationConfigs"]]
        self.assertIn("auto", models)
        self.assertTrue(all(len(c["llmOperations"]) == 1 for c in prod["llmOperationGroup"]["operationConfigs"]))
        self.assertEqual(prod["operationGroup"]["operationConfigs"][0]["apiSource"], "ai-gateway-v1")
        og_ops = prod["operationGroup"]["operationConfigs"][0]["operations"]
        og_by_res = {op["resource"]: op["methods"] for op in og_ops}
        # operationGroup carries ONLY authenticated non-LLM routes (llmOperationGroup handles LLM routes directly)
        self.assertEqual(og_by_res, {"/v1/messages/count_tokens": ["POST"], "/v1/models": ["GET"]})
        llm_res = {c["llmOperations"][0]["resource"] for c in prod["llmOperationGroup"]["operationConfigs"]}
        self.assertIn("/v1/chat/completions", llm_res)
        self.assertIn("/v1/messages", llm_res)
        self.assertIn("/openai/deployments/*/chat/completions", llm_res)
        self.assertTrue(all("**" not in r for r in llm_res))
        self.assertTrue(any(a["name"] == "routing.categories" for a in prod["attributes"]))
        self.assertTrue(any(a["name"] == "routing.model.coding" for a in prod["attributes"]))
        # Verify SSE targets, RouteRule ordering, EventFlow policies and streaming guards
        self.assertLess(xml.index('name="loopback"'), xml.index('name="openai-stream-target"'))
        self.assertLess(xml.index('name="openai-stream-target"'), xml.index('name="openai-target"'))
        self.assertLess(xml.index('name="openai-target"'), xml.index('name="claude-stream-target"'))
        self.assertLess(xml.index('name="claude-stream-target"'), xml.index('name="claude-target"'))
        self.assertLess(xml.index('name="claude-target"'), xml.index('name="gemini-stream-target"'))
        self.assertLess(xml.index('name="gemini-stream-target"'), xml.index('name="gemini-target"'))
        self.assertIn('flow.is_streaming != "true"', xml)
        self.assertIn("DC-FaultAnalytics", xml)
        ev_key = open(os.path.join(out, "apiproxy/policies/EV-ExtractAPIKey.xml")).read()
        self.assertLess(ev_key.index('name="Authorization"'), ev_key.index('name="x-apikey"'))
        gem_st = open(os.path.join(out, "apiproxy/targets/gemini-vertex-stream-target.xml")).read()
        self.assertIn('<EventFlow name="EventFlow" content-type="text/event-stream">', gem_st)
        self.assertIn('<Property name="response.streaming.enabled">true</Property>', gem_st)
        self.assertLess(gem_st.index("JS-StreamMetrics"), gem_st.index("SMR-SanitizeModelResponseSSE"))
        self.assertLess(gem_st.index("SMR-SanitizeModelResponseSSE"), gem_st.index("LTQ-TokenCountSSE"))
        self.assertLess(gem_st.index("LTQ-TokenCountSSE"), gem_st.index("DC-ModelAnalytics"))
        claude_st = open(os.path.join(out, "apiproxy/targets/claude-vertex-stream-target.xml")).read()
        self.assertIn("JS-FormatClaudeStream", claude_st)
        self.assertLess(claude_st.index("SMR-SanitizeModelResponseSSE"), claude_st.index("LTQ-TokenCountSSE"))
        oai_st = open(os.path.join(out, "apiproxy/targets/openai-vertex-stream-target.xml")).read()
        self.assertIn("JS-NormalizeOpenAIRequest", oai_st)
        self.assertIn("DC-ModelAnalytics", oai_st)

    def test_ai_gateway_minimal(self):
        out = self.p("ai")
        py(AI, "--out", out, "--project", "p")
        self.validate(out)
        self.assertTrue(os.path.isfile(self.p("ai", "apiproxy/targets/gemini-vertex-stream-target.xml")))
        # Pure LLM product uses llmOperationGroup alone — no redundant operationGroup needed
        prod = json.load(open(os.path.join(out, "api_product.json")))
        self.assertNotIn("operationGroup", prod)
        self.assertIn("llmOperationGroup", prod)

    def test_ai_gateway_no_sse_and_regional(self):
        out = self.p("ai_nosse")
        py(AI, "--out", out, "--project", "p", "--model-location", "us-central1", "--claude", "--token-quota", "--no-sse")
        self.validate(out)
        self.assertFalse(os.path.exists(os.path.join(out, "apiproxy/targets/gemini-vertex-stream-target.xml")))
        self.assertFalse(os.path.exists(os.path.join(out, "apiproxy/targets/claude-vertex-stream-target.xml")))
        self.assertTrue(os.path.isfile(os.path.join(out, "apiproxy/policies/RF-StreamingNotSupported.xml")))
        init_xml = open(os.path.join(out, "apiproxy/policies/AM-InitCacheStatus.xml")).read()
        self.assertIn("<Value>us-central1</Value>", init_xml)
        self.assertIn("<Value>us-central1-aiplatform.googleapis.com</Value>", init_xml)
        route = open(os.path.join(out, "apiproxy/policies/AM-RouteGeminiTarget.xml")).read()
        self.assertIn("https://{flow.vertex_host}/v1/projects/p/locations/{flow.vertex_location}/", route)

    def test_ai_gateway_custom_router_categories(self):
        out = self.p("ai_cats")
        py(AI, "--out", out, "--project", "p", "--openai", "--claude", "--auto-route",
           "--router-categories", "low:simple lookups,medium:everyday tasks,high:complex coding")
        self.validate(out)
        prod = json.load(open(os.path.join(out, "api_product.json")))
        attrs = {a["name"]: a["value"] for a in prod["attributes"]}
        self.assertEqual(attrs["routing.categories"], "low,medium,high")
        self.assertEqual(attrs["routing.fallback_category"], "high")
        self.assertIn("routing.model.low", attrs)
        self.assertIn("routing.model.medium", attrs)
        self.assertIn("routing.model.high", attrs)
        prep_xml = open(os.path.join(out, "apiproxy/policies/JS-PrepRouterRequest.xml")).read()
        self.assertIn("<Property name=\"categories\">low,medium,high</Property>", prep_xml)

    def test_ai_gateway_enterprise_parity(self):
        out = self.p("ai_ent")
        py(AI, "--out", out, "--project", "p", "--token-quota", "--claude", "--openai", "--analytics",
           "--budget", "--fallback-model", "gemini-3.6-flash",
           "--external-providers", "openai,anthropic-1p,mistral,deepseek,azure",
           "--embeddings", "--responses", "--canary", "--trace-capture", "--auto-route")
        self.validate(out)
        xml = open(os.path.join(out, "apiproxy/proxies/default.xml")).read()
        for tok in ("QC-EnforceBudgetLimit", "RF-BudgetExceeded", "QC-DeductBudget", "JS-BudgetStatus",
                    "KVM-GetExternalProviderKeys", "JS-CanarySplit", "JS-SelectExternalProvider",
                    'name="EmbeddingsFlow"', 'name="ResponsesFlow"', "JS-FormatResponses", "TC-AIGatewayTrace"):
            self.assertIn(tok, xml)
        for tgt in ("embeddings-vertex-target", "external-openai-target", "external-openai-stream-target",
                    "external-anthropic-target", "external-anthropic-stream-target",
                    "external-mistral-target", "external-deepseek-target", "external-azure-target"):
            self.assertTrue(os.path.isfile(os.path.join(out, f"apiproxy/targets/{tgt}.xml")), f"missing {tgt}")
        gem_t = open(os.path.join(out, "apiproxy/targets/gemini-vertex-target.xml")).read()
        self.assertIn("FallbackOn429Or5xx", gem_t)
        self.assertIn("SC-FallbackModel", gem_t)
        ext_kvm = open(os.path.join(out, "apiproxy/policies/KVM-GetExternalProviderKeys.xml")).read()
        self.assertIn('assignTo="private.provider_openai_key"', ext_kvm)
        self.assertNotIn("InitialEntries", ext_kvm)
        prod = json.load(open(os.path.join(out, "api_product.json")))
        attrs = {a["name"]: a["value"] for a in prod["attributes"]}
        self.assertEqual(attrs["developer.budget.limit"], "100000000")
        self.assertEqual(attrs["routing.fallback_model"], "gemini-3.6-flash")
        self.assertIn("routing.canary.rules", attrs)

    def test_mcp(self):
        out = self.p("mcp")
        py(MCP, "--out", out, "--name", "orders-mcp", "--basepath", "/orders/mcp", "--target",
           "https://orders-mcp-x.a.run.app/mcp", "--tools", "searchOrders,getOrder,issueRefund",
           "--persona", "Support:searchOrders,getOrder,issueRefund", "--persona", "Insights:searchOrders",
           "--limit", "issueRefund:amount:50:Support:REFUND_LIMIT:Refunds over $50 need approval.")
        self.validate(out)
        self.assertEqual(len(os.listdir(os.path.join(out, "products"))), 2)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class AiJavaScript(Base):
    HARNESS = r"""
const fs=require('fs'), assert=require('assert');
function run(f, vars, props, inc){ const c={v:Object.assign({},vars),getVariable(k){return this.v[k]},setVariable(k,x){this.v[k]=x}};
  const src=(inc?(inc.map(p=>fs.readFileSync(p,'utf8')).join('\n')+'\n'):'')+fs.readFileSync(f,'utf8');
  new Function('context','properties',src)(c,props||{}); return c.v; }
const J=process.argv[2];
let v=run(J+'/ClaudeRequestPrep.js',{"request.content":JSON.stringify({systemInstruction:{parts:[{text:"S"}]},
  contents:[{role:"user",parts:[{text:"hi"}]},{role:"model",parts:[{functionCall:{name:"w",args:{c:1}}}]},
  {role:"user",parts:[{functionResponse:{name:"w",response:{t:3}}}]}],generationConfig:{maxOutputTokens:300}})});
let r=JSON.parse(v["request.content"]); assert.strictEqual(r.system,"S"); assert.strictEqual(r.messages.length,3);
assert.strictEqual(r.messages[2].content[0].tool_use_id,"toolu_1"); assert.strictEqual(r.anthropic_version,"vertex-2023-10-16");
v=run(J+'/FormatClaudeResponse.js',{"response.content":JSON.stringify({content:[{type:"text",text:"A"}],stop_reason:"end_turn",usage:{input_tokens:4,output_tokens:6}})});
r=JSON.parse(v["response.content"]); assert.strictEqual(r.usageMetadata.totalTokenCount,10); assert.strictEqual(r.candidates[0].content.parts[0].text,"A");
v=run(J+'/AutoRouting.js',{"routerResponse.content":JSON.stringify({candidates:[{content:{parts:[{text:'{"category":"coding"}'}]}}]}),
  "verifyapikey.VA-VerifyAPIKey.apiproduct.routing.model.coding":"claude-opus-5-5"},{defaultModel:"g"});
assert.strictEqual(v["flow.model"],"claude-opus-5-5"); assert.strictEqual(v["flow.target_provider"],"anthropic");
v=run(J+'/AutoRouting.js',{},{defaultModel:"g"}); assert.strictEqual(v["flow.model"],"g"); assert.strictEqual(v["flow.router_category"],"general");
v=run(J+'/ExtractPrompt.js',{"flow.model":"auto","request.content":JSON.stringify({contents:[{parts:[{text:"q"}]}]})});
assert.strictEqual(v["flow.quota_model"],"auto"); assert.strictEqual(v["flow.userPrompt"],"q"); assert.strictEqual(v["flow.is_streaming"],"false");
v=run(J+'/ExtractPrompt.js',{"flow.model":"gemini-3.6-flash","proxy.pathsuffix":"/models/gemini-3.6-flash:streamGenerateContent","request.content":JSON.stringify({contents:[{parts:[{text:"s"}]}]})});
assert.strictEqual(v["flow.is_streaming"],"true"); assert.strictEqual(v["flow.userPrompt"],"s");
v=run(J+'/ExtractPrompt.js',{"request.content":JSON.stringify({messages:[{role:"user",content:"m"}],stream:true})});
assert.strictEqual(v["flow.is_streaming"],"true"); assert.strictEqual(v["flow.userPrompt"],"m");
v=run(J+'/ClaudeRequestPrep.js',{"flow.is_streaming":"true","request.content":JSON.stringify({contents:[{role:"user",parts:[{text:"hi"}]}]})});
assert.strictEqual(JSON.parse(v["request.content"]).stream,true);
v=run(J+'/StreamMetrics.js',{"response.event.current.data":JSON.stringify({modelVersion:"gemini-3.6-flash",usageMetadata:{promptTokenCount:5,candidatesTokenCount:7,totalTokenCount:12}})});
assert.strictEqual(v["flow.totalTokenCount"],"12"); assert.strictEqual(v["flow.promptTokenCount"],"5");
// Full Claude SSE -> Gemini SSE stream lifecycle (text + tool_use + final usage)
let ctx={"flow.convert_claude_to_gemini_resp":"true","flow.model":"claude-haiku-5-5"};
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"message_start",message:{model:"claude-haiku-5-5",usage:{input_tokens:12}}})}));
assert.strictEqual(ctx["response.event.current.content"],""); assert.strictEqual(ctx["flow.claude_input_tokens"],"12");
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"content_block_delta",delta:{type:"text_delta",text:"Hello"}})}));
assert.strictEqual(JSON.parse(ctx["response.event.current.data"]).candidates[0].content.parts[0].text,"Hello");
assert.ok(ctx["response.event.current.content"].indexOf("data: ")===0);
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"content_block_start",content_block:{type:"tool_use",id:"toolu_9",name:"lookup"}})}));
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"content_block_delta",delta:{type:"input_json_delta",partial_json:'{"id":'}})}));
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"content_block_delta",delta:{type:"input_json_delta",partial_json:'42}'}})}));
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"content_block_stop"})}));
assert.strictEqual(JSON.parse(ctx["response.event.current.data"]).candidates[0].content.parts[0].functionCall.args.id,42);
ctx=run(J+'/FormatClaudeStream.js',Object.assign(ctx,{"response.event.current.data":JSON.stringify({type:"message_delta",delta:{stop_reason:"end_turn"},usage:{output_tokens:8}})}));
let fin=JSON.parse(ctx["response.event.current.data"]);
assert.strictEqual(fin.candidates[0].finishReason,"STOP"); assert.strictEqual(fin.usageMetadata.totalTokenCount,20); assert.strictEqual(ctx["flow.totalTokenCount"],"20");
// Native Anthropic SSE pass-through mode preserves raw event data while capturing tokens and resets stream_done on message_stop
let nat=run(J+'/FormatClaudeStream.js',{"flow.claude_input_tokens":"3","response.event.current.data":'{"type":"message_delta","usage":{"output_tokens":4}}'});
assert.strictEqual(nat["response.event.current.data"],'{"type":"message_delta","usage":{"output_tokens":4}}'); assert.strictEqual(nat["flow.totalTokenCount"],"7"); assert.strictEqual(nat["flow.stream_done"],"true");
nat=run(J+'/FormatClaudeStream.js',Object.assign(nat,{"response.event.current.data":'{"type":"message_stop"}'}));
assert.strictEqual(nat["flow.stream_done"],"false");
// Antigravity /v1internal envelope unwrapping + @YYYYMMDD stripping on quota_model
let agy=run(J+'/ExtractPrompt.js',{"request.content":JSON.stringify({model:"gemini-3.6-flash@20260501",request:{contents:[{parts:[{thought:true,text:"think"},{text:"ask"}]}],session_id:"sess-1"}})});
assert.strictEqual(agy["flow.userPrompt"],"ask"); assert.strictEqual(agy["flow.quota_model"],"gemini-3.6-flash"); assert.strictEqual(JSON.parse(agy["request.content"]).session_id,undefined);
// Claude Code 1P anthropic-beta header filtering, -YYYYMMDD -> @YYYYMMDD mapping & count_tokens handling
let cc=run(J+'/ClaudeRequestPrep.js',{"flow.model":"claude-sonnet-4-5-20250929","request.header.anthropic-beta":"claude-code-20250219, advisor-tool-2026-03-01, thinking-token-count-2026-05-13","request.content":JSON.stringify({messages:[{role:"user",content:"hi"}]})});
assert.strictEqual(cc["flow.target_model"],"claude-sonnet-4-5@20250929"); assert.strictEqual(cc["request.header.anthropic-beta"],"claude-code-20250219,thinking-token-count-2026-05-13");
let hk=run(J+'/ClaudeRequestPrep.js',{"flow.model":"claude-haiku-5-5","proxy.pathsuffix":"/v1/messages/count_tokens","request.header.anthropic-beta":"thinking-token-count-2026-05-13,inline-tools-2026-09-15","request.content":JSON.stringify({model:"claude-haiku-5-5",messages:[{role:"user",content:"hi"}]})});
assert.strictEqual(hk["flow.claude_action"],"countTokens"); assert.strictEqual(hk["request.header.anthropic-beta"],""); assert.strictEqual(JSON.parse(hk["request.content"]).anthropic_version,undefined);
// OpenAI normalization + SSE finishReason / [DONE] non-duplication
let oai=run(J+'/NormalizeOpenAIRequest.js',{"flow.is_streaming":"true","request.content":JSON.stringify({model:"gemini-3.6-flash",messages:[{role:"user",content:"hi"}]})},{defaultModel:"gemini-3.6-flash"});
let oaiBody=JSON.parse(oai["request.content"]); assert.strictEqual(oaiBody.model,"google/gemini-3.6-flash"); assert.strictEqual(oaiBody.stream_options.include_usage,true);
let sm=run(J+'/StreamMetrics.js',{"response.event.current.data":JSON.stringify({candidates:[{content:{parts:[{text:"Hi"}]}}],usageMetadata:{promptTokenCount:5,candidatesTokenCount:2,totalTokenCount:7}})});
assert.strictEqual(sm["flow.stream_done"],"false"); assert.strictEqual(sm["flow.responseText"],"Hi");
sm=run(J+'/StreamMetrics.js',Object.assign(sm,{"response.event.current.data":JSON.stringify({candidates:[{content:{parts:[{text:"!"}]},finishReason:"STOP"}],usageMetadata:{promptTokenCount:5,candidatesTokenCount:3,thoughtsTokenCount:4,totalTokenCount:12}})}));
assert.strictEqual(sm["flow.stream_done"],"true"); assert.strictEqual(sm["flow.thoughtsTokenCount"],"4"); assert.strictEqual(sm["flow.responseText"],"Hi!");
sm=run(J+'/StreamMetrics.js',Object.assign(sm,{"response.event.current.data":"data: [DONE]"}));
assert.strictEqual(sm["flow.stream_done"],"false");
// Sharded KVM 10-parameter CostEngine + PrepRateLookup + CalculateCost + SSE costing
const CE=[J+'/CostEngine.js'];
const shardGem=JSON.stringify({provider:"google",tier:"medium",input:2.0,cachedInput:0.2,cacheWriteInput:2.0,cacheWrite1hInput:2.0,output:10.0,regionalMultiplier:1.1,regionMultipliers:{global:1.0},serviceTiers:{priority:1.8,flex:0.5},webSearchCostPerQuery:0.014,contextTiers:[{gtTokens:200000,input:4.0,cachedInput:0.4,output:15.0}]});
const shardCl=JSON.stringify({provider:"vertex-anthropic",tier:"medium",input:1.0,cachedInput:0.1,cacheWriteInput:1.25,cacheWrite1hInput:2.0,output:5.0,regionalMultiplier:1.1,regionMultipliers:{global:1.0},contextTiers:[{gtTokens:200000,input:2.0,cachedInput:0.2,output:7.5}]});
const shardDef=JSON.stringify({provider:"google",tier:"medium",input:1.5,cachedInput:0.15,cacheWriteInput:1.875,cacheWrite1hInput:3.0,output:6.0,regionalMultiplier:1.0});
const shardBedrockProv=JSON.stringify({defaultRegion:"us-east-1",regionalMultiplier:1.0,regionMultipliers:{global:0.9,us:1.0,"us-east-1":1.0,eu:1.1,au:1.1}});
const shardAzureProv=JSON.stringify({defaultRegion:"eastus",regionalMultiplier:1.0,regionMultipliers:{eastus:1.0,global:1.0,westeurope:1.1}});
const shardGrok=JSON.stringify({provider:"xai",tier:"high",input:3.0,cachedInput:0.3,output:15.0,contextTiers:[{gteTokens:200000,input:6.0,cachedInput:0.6,output:30.0}]});
const shardDS=JSON.stringify({provider:"deepseek",tier:"low",input:0.5,cachedInput:0.05,output:2.0,offPeak:{weekdaysOnly:true,peakUtcWindows:[[1,4],[6,10]],multiplier:0.5}});
// 1. Uncached + context-cached input + output + thinking tokens (kvm:sharded)
let cc1=run(J+'/CalculateCost.js',{"flow.target_provider":"google","flow.target_region":"global","flow.promptTokenCount":"100000","flow.cachedTokenCount":"80000","flow.candidatesTokenCount":"8000","flow.thoughtsTokenCount":"2000","flow.totalTokenCount":"10","flow.rate_shard_model":shardGem,"flow.rate_shard_defaults":shardDef},{},CE);
const exp1=((20000*2.0)+(80000*0.2)+(10000*10.0))/1e6;
assert.strictEqual(cc1["flow.tx_cost_usd"],exp1.toFixed(6));
assert.strictEqual(cc1["flow.tx_cost_micros"],String(Math.round(exp1*1e6)));
assert.strictEqual(cc1["flow.candidatesTokenCount"],"10000");
assert.strictEqual(cc1["flow.totalTokenCount"],"110000");
assert.strictEqual(cc1["flow.cost_source"],"kvm:sharded");
// 2. Vertex single-region 1.1x uplift + authoritative trafficType reconciliation (ON_DEMAND overrides priority -> 1.0x; ON_DEMAND_FLEX -> 0.5x; PTU -> $0 + list_cost_usd)
let ccReg=run(J+'/CalculateCost.js',{"flow.target_provider":"google","flow.target_region":"us-central1","flow.service_tier":"priority","flow.vertexTrafficType":"ON_DEMAND","flow.promptTokenCount":"100000","flow.cachedTokenCount":"80000","flow.candidatesTokenCount":"8000","flow.thoughtsTokenCount":"2000","flow.rate_shard_model":shardGem},{},CE);
assert.strictEqual(ccReg["flow.service_tier"],"standard");
assert.strictEqual(ccReg["flow.rate_multiplier"],"1.1");
assert.strictEqual(ccReg["flow.tx_cost_usd"],(exp1*1.1).toFixed(6));
let ccFlex=run(J+'/CalculateCost.js',{"flow.target_provider":"google","flow.target_region":"us-central1","flow.vertexTrafficType":"ON_DEMAND_FLEX","flow.promptTokenCount":"100000","flow.cachedTokenCount":"80000","flow.candidatesTokenCount":"8000","flow.thoughtsTokenCount":"2000","flow.rate_shard_model":shardGem},{},CE);
assert.strictEqual(ccFlex["flow.rate_multiplier"],"0.55");
assert.strictEqual(ccFlex["flow.tx_cost_usd"],(exp1*0.55).toFixed(6));
let ccPtu=run(J+'/CalculateCost.js',{"flow.target_provider":"google","flow.vertexTrafficType":"PROVISIONED_THROUGHPUT","flow.promptTokenCount":"100000","flow.cachedTokenCount":"80000","flow.candidatesTokenCount":"8000","flow.thoughtsTokenCount":"2000","flow.rate_shard_model":shardGem},{},CE);
assert.strictEqual(ccPtu["flow.billing_mode"],"ptu"); assert.strictEqual(ccPtu["flow.tx_cost_usd"],"0.000000"); assert.strictEqual(ccPtu["flow.tx_cost_micros"],"0"); assert.strictEqual(ccPtu["flow.list_cost_usd"],exp1.toFixed(6));
// 3. Clamp cachedTokens <= promptTokens, semantic-cache hit $0, 1-micro floor, fallback default shard, missing shard
let cc2=run(J+'/CalculateCost.js',{"flow.target_provider":"google","flow.promptTokenCount":"1000","flow.cachedTokenCount":"5000","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardGem},{},CE);
assert.strictEqual(cc2["flow.cachedTokenCount"],"1000");
assert.strictEqual(cc2["flow.tx_cost_usd"],((1000*0.2)/1e6).toFixed(6));
let cc3=run(J+'/CalculateCost.js',{"flow.promptTokenCount":"10000","flow.candidatesTokenCount":"5000","flow.cached":"true","flow.rate_shard_model":shardGem},{},CE);
assert.strictEqual(cc3["flow.tx_cost_usd"],"0.000000"); assert.strictEqual(cc3["flow.tx_cost_micros"],"0");
let cc4=run(J+'/CalculateCost.js',{"flow.promptTokenCount":"1","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardCl},{},CE);
assert.strictEqual(cc4["flow.tx_cost_micros"],"1");
let ccDef=run(J+'/CalculateCost.js',{"flow.promptTokenCount":"1000000","flow.cachedTokenCount":"0","flow.candidatesTokenCount":"0","flow.rate_shard_defaults":shardDef},{},CE);
assert.strictEqual(ccDef["flow.tx_cost_usd"],"1.500000"); assert.strictEqual(ccDef["flow.cost_source"],"kvm:default");
let ccMiss=run(J+'/CalculateCost.js',{"flow.rate_base_model":"unknown-m","flow.promptTokenCount":"1000"},{},CE);
assert.ok(ccMiss["flow.cost_source"].indexOf("unavailable:")===0); assert.strictEqual(ccMiss["flow.tx_cost_usd"],undefined);
// 4. PrepRateLookup: dated snapshots, Mistral -YYMM, Bedrock global. prefix, finops.policy CUD + region
let pr1=run(J+'/PrepRateLookup.js',{"flow.model":"gpt-4o-2024-11-20","flow.target_provider":"ext-azure","verifyapikey.VA-VerifyAPIKey.apiproduct.finops.policy":JSON.stringify({billingMode:"payg",discountMultiplier:0.85,region:"westeurope"})});
assert.strictEqual(pr1["flow.kvm_key_model"],"model__gpt-4o"); assert.strictEqual(pr1["flow.kvm_key_provider"],"provider__azure"); assert.strictEqual(pr1["flow.discount_multiplier"],"0.85"); assert.strictEqual(pr1["flow.target_region"],"westeurope");
let pr2=run(J+'/PrepRateLookup.js',{"flow.model":"mistral-large-2411","flow.target_provider":"ext-mistral"});
assert.strictEqual(pr2["flow.kvm_key_model"],"model__mistral-large-latest");
let pr3=run(J+'/PrepRateLookup.js',{"flow.raw_model":"global.anthropic.claude-haiku-5-5-v1:0","flow.model":"global.anthropic.claude-haiku-5-5-v1:0","flow.target_provider":"openai"});
assert.strictEqual(pr3["flow.kvm_key_model"],"model__claude-haiku-5-5"); assert.strictEqual(pr3["flow.rate_billing_provider"],"bedrock"); assert.strictEqual(pr3["flow.target_region"],"global");
// Cross-cloud Bedrock global. 0.9x (base + >200k cliff) + Azure x-ms-region + xAI >=200k inclusive + DeepSeek weekend 0.5x
let ccBed=run(J+'/CalculateCost.js',{"flow.rate_billing_provider":"bedrock","flow.target_region":"global","flow.promptTokenCount":"100000","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardCl,"flow.rate_shard_provider":shardBedrockProv},{},CE);
assert.strictEqual(ccBed["flow.tx_cost_usd"],"0.090000");
let ccBedLong=run(J+'/CalculateCost.js',{"flow.rate_billing_provider":"bedrock","flow.target_region":"global","flow.promptTokenCount":"1000000","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardCl,"flow.rate_shard_provider":shardBedrockProv},{},CE);
assert.strictEqual(ccBedLong["flow.context_tier"],">200k"); assert.strictEqual(ccBedLong["flow.tx_cost_usd"],"1.800000");
let ccAz=run(J+'/CalculateCost.js',{"flow.rate_billing_provider":"azure","flow.target_region":"eastus","response.header.x-ms-region":"West Europe","flow.promptTokenCount":"100000","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardGem,"flow.rate_shard_provider":shardAzureProv},{},CE);
assert.strictEqual(ccAz["flow.target_region"],"westeurope"); assert.strictEqual(ccAz["flow.tx_cost_usd"],"0.220000");
let ccGrok=run(J+'/CalculateCost.js',{"flow.promptTokenCount":"200000","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardGrok},{},CE);
assert.strictEqual(ccGrok["flow.context_tier"],">=200k"); assert.strictEqual(ccGrok["flow.tx_cost_usd"],"1.200000");
let ccDsWknd=run(J+'/CalculateCost.js',{"client.received.start.timestamp":String(Date.UTC(2026,11,12,2,0,0)),"flow.promptTokenCount":"1000000","flow.candidatesTokenCount":"0","flow.rate_shard_model":shardDS},{},CE);
assert.strictEqual(ccDsWknd["flow.tx_cost_usd"],"0.250000");
// 5. FormatClaudeResponse.js splits 5m/1h cache writes + maps cache_read into Gemini usageMetadata
let fcCache=run(J+'/FormatClaudeResponse.js',{"flow.convert_claude_to_gemini_resp":"true","response.content":JSON.stringify({content:[{type:"text",text:"Hi"}],stop_reason:"end_turn",usage:{input_tokens:200,cache_read_input_tokens:800,cache_creation_input_tokens:50,cache_creation:{ephemeral_5m_input_tokens:20,ephemeral_1h_input_tokens:30},output_tokens:50}})});
let fcJson=JSON.parse(fcCache["response.content"]);
assert.strictEqual(fcCache["flow.promptTokenCount"],"1050"); assert.strictEqual(fcCache["flow.cachedTokenCount"],"800");
assert.strictEqual(fcCache["flow.cacheWrite5mTokenCount"],"20"); assert.strictEqual(fcCache["flow.cacheWrite1hTokenCount"],"30");
assert.strictEqual(fcJson.usageMetadata.promptTokenCount,1050); assert.strictEqual(fcJson.usageMetadata.cachedContentTokenCount,800);
// 6. SSE stream costing in StreamMetrics.js (Gemini + OpenAI) and FormatClaudeStream.js (Anthropic) via shared CostEngine.js
let smCost=run(J+'/StreamMetrics.js',{"flow.target_region":"global","flow.rate_shard_model":shardGem,"response.event.current.data":JSON.stringify({candidates:[{content:{parts:[{text:"ok"}]},finishReason:"STOP"}],usageMetadata:{promptTokenCount:100000,cachedContentTokenCount:80000,candidatesTokenCount:8000,thoughtsTokenCount:2000,totalTokenCount:110000}})},{},CE);
assert.strictEqual(smCost["flow.cachedTokenCount"],"80000"); assert.strictEqual(smCost["flow.tx_cost_usd"],exp1.toFixed(6));
let oaiStreamCost=run(J+'/StreamMetrics.js',{"flow.target_region":"global","flow.rate_shard_model":shardGem,"response.event.current.data":JSON.stringify({usage:{prompt_tokens:100000,prompt_tokens_details:{cached_tokens:80000},completion_tokens:10000,total_tokens:110000}})},{},CE);
assert.strictEqual(oaiStreamCost["flow.cachedTokenCount"],"80000"); assert.strictEqual(oaiStreamCost["flow.tx_cost_usd"],exp1.toFixed(6));
let clStream={"flow.convert_claude_to_gemini_resp":"true","flow.target_region":"global","flow.rate_shard_model":shardCl};
clStream=run(J+'/FormatClaudeStream.js',Object.assign(clStream,{"response.event.current.data":JSON.stringify({type:"message_start",message:{model:"claude-haiku-5-5",usage:{input_tokens:20000,cache_read_input_tokens:80000,cache_creation_input_tokens:0}}})}),{},CE);
clStream=run(J+'/FormatClaudeStream.js',Object.assign(clStream,{"response.event.current.data":JSON.stringify({type:"message_delta",delta:{stop_reason:"end_turn"},usage:{output_tokens:10000}})}),{},CE);
const expClaude=((20000*1.0)+(80000*0.1)+(10000*5.0))/1e6;
assert.strictEqual(clStream["flow.cachedTokenCount"],"80000"); assert.strictEqual(clStream["flow.tx_cost_usd"],expClaude.toFixed(6));
assert.strictEqual(JSON.parse(clStream["response.event.current.data"]).usageMetadata.cachedContentTokenCount,80000);
JSON.parse(run(J+'/PrepRouterRequest.js',{"flow.userPrompt":"x"})["flow.routerBody"]);
// 8. Dynamic routing categories (from API product attributes) + OpenAI-style "model":"auto" routing (Gemini & Claude)
let dynPrep=run(J+'/PrepRouterRequest.js',{"flow.userPrompt":"write sql","verifyapikey.VA-VerifyAPIKey.apiproduct.routing.categories":"low,medium,high","verifyapikey.VA-VerifyAPIKey.apiproduct.routing.category_descriptions":JSON.stringify({low:"trivial",medium:"standard",high:"hard"})});
let dynBody=JSON.parse(dynPrep["flow.routerBody"]);
assert.deepStrictEqual(dynBody.generationConfig.responseSchema.properties.category.enum,["low","medium","high"]);
assert.strictEqual(dynPrep["flow.router_categories"],"low,medium,high");
let epOai=run(J+'/ExtractPrompt.js',{"proxy.pathsuffix":"/v1/chat/completions","request.content":JSON.stringify({model:"auto",messages:[{role:"user",content:"hi"}]})});
assert.strictEqual(epOai["flow.client_format"],"openai"); assert.strictEqual(epOai["flow.quota_model"],"auto");
// OpenAI "model":"auto" routed to Gemini stays on target_provider="openai" and NormalizeOpenAIRequest rewrites model="auto"
let arOaiGem=run(J+'/AutoRouting.js',{"flow.client_format":"openai","flow.router_categories":"low,medium,high","routerResponse.content":JSON.stringify({candidates:[{content:{parts:[{text:'{"category":"low","confidence":0.93}'}]}}]}),"verifyapikey.VA-VerifyAPIKey.apiproduct.routing.model.low":"gemini-3.5-flash-lite"},{defaultModel:"gemini-3.6-flash"});
assert.strictEqual(arOaiGem["flow.target_provider"],"openai"); assert.strictEqual(arOaiGem["flow.model"],"gemini-3.5-flash-lite"); assert.strictEqual(arOaiGem["flow.auto_routed"],"true"); assert.strictEqual(arOaiGem["flow.router_confidence"],"0.93");
let normAuto=run(J+'/NormalizeOpenAIRequest.js',Object.assign(arOaiGem,{"request.content":JSON.stringify({model:"auto",messages:[{role:"user",content:"hi"}]})}),{defaultModel:"gemini-3.6-flash"});
assert.strictEqual(JSON.parse(normAuto["request.content"]).model,"google/gemini-3.5-flash-lite");
// OpenAI "model":"auto" routed to Claude switches to anthropic + converts OpenAI <-> Claude (buffered + SSE)
let arOaiCl=run(J+'/AutoRouting.js',{"flow.client_format":"openai","flow.router_categories":"low,medium,high","routerResponse.content":JSON.stringify({candidates:[{content:{parts:[{text:'{"category":"high","confidence":0.88}'}]}}]}),"verifyapikey.VA-VerifyAPIKey.apiproduct.routing.model.high":"claude-opus-5-5"},{defaultModel:"gemini-3.6-flash"});
assert.strictEqual(arOaiCl["flow.target_provider"],"anthropic"); assert.strictEqual(arOaiCl["flow.convert_claude_to_openai_resp"],"true");
let clReqOai=run(J+'/ClaudeRequestPrep.js',{"flow.client_format":"openai","flow.model":"claude-opus-5-5","request.content":JSON.stringify({model:"auto",messages:[{role:"developer",content:"Be concise"},{role:"user",content:"Solve"}],max_completion_tokens:512})});
let clReqJson=JSON.parse(clReqOai["request.content"]);
assert.strictEqual(clReqJson.system,"Be concise"); assert.strictEqual(clReqJson.max_tokens,512); assert.strictEqual(clReqJson.messages.length,1);
let clRespOai=run(J+'/FormatClaudeResponse.js',{"flow.convert_claude_to_openai_resp":"true","flow.model":"claude-opus-5-5","response.content":JSON.stringify({id:"msg_1",model:"claude-opus-5-5",content:[{type:"text",text:"Done"}],stop_reason:"end_turn",usage:{input_tokens:100,cache_read_input_tokens:400,output_tokens:25}})});
let clRespJson=JSON.parse(clRespOai["response.content"]);
assert.strictEqual(clRespJson.object,"chat.completion"); assert.strictEqual(clRespJson.choices[0].message.content,"Done"); assert.strictEqual(clRespJson.usage.prompt_tokens,500); assert.strictEqual(clRespJson.usage.prompt_tokens_details.cached_tokens,400);
let clStOai={"flow.convert_claude_to_openai_resp":"true","flow.model":"claude-opus-5-5"};
clStOai=run(J+'/FormatClaudeStream.js',Object.assign(clStOai,{"response.event.current.data":JSON.stringify({type:"message_start",message:{model:"claude-opus-5-5",usage:{input_tokens:10,cache_read_input_tokens:40}}})}));
assert.strictEqual(clStOai["response.event.current.content"],"");
clStOai=run(J+'/FormatClaudeStream.js',Object.assign(clStOai,{"response.event.current.data":JSON.stringify({type:"content_block_delta",delta:{type:"text_delta",text:"Hi"}})}));
assert.strictEqual(JSON.parse(clStOai["response.event.current.data"]).object,"chat.completion.chunk");
assert.strictEqual(JSON.parse(clStOai["response.event.current.data"]).choices[0].delta.content,"Hi");
clStOai=run(J+'/FormatClaudeStream.js',Object.assign(clStOai,{"response.event.current.data":JSON.stringify({type:"message_delta",delta:{stop_reason:"end_turn"},usage:{output_tokens:7}})}));
assert.strictEqual(JSON.parse(clStOai["response.event.current.data"]).usage.prompt_tokens_details.cached_tokens,40);
assert.ok(clStOai["response.event.current.content"].indexOf("data: [DONE]")!==-1);
// 9. OpenAI tools / tool_calls / role:"tool" <-> Anthropic tools / tool_use / tool_result (buffered + SSE)
let oaiToolReq=run(J+'/ClaudeRequestPrep.js',{"flow.client_format":"openai","flow.model":"claude-opus-5-5","request.content":JSON.stringify({
  model:"claude-opus-5-5",
  messages:[
    {role:"user",content:"Weather in NYC?"},
    {role:"assistant",content:null,tool_calls:[{id:"call_1",type:"function",function:{name:"get_weather",arguments:'{"city":"NYC"}'}}]},
    {role:"tool",tool_call_id:"call_1",content:"72F sunny"}
  ],
  tools:[{type:"function",function:{name:"get_weather",description:"Weather lookup",parameters:{type:"object",properties:{city:{type:"string"}}}}}],
  tool_choice:{type:"function",function:{name:"get_weather"}}
})});
let oaiToolBody=JSON.parse(oaiToolReq["request.content"]);
assert.strictEqual(oaiToolBody.tools[0].name,"get_weather"); assert.strictEqual(oaiToolBody.tool_choice.type,"tool");
assert.strictEqual(oaiToolBody.messages[1].content[0].type,"tool_use"); assert.strictEqual(oaiToolBody.messages[2].content[0].type,"tool_result");
let oaiToolResp=run(J+'/FormatClaudeResponse.js',{"flow.convert_claude_to_openai_resp":"true","flow.model":"claude-opus-5-5","response.content":JSON.stringify({id:"msg_t",model:"claude-opus-5-5",content:[{type:"tool_use",id:"toolu_1",name:"get_weather",input:{city:"NYC"}}],stop_reason:"tool_use",usage:{input_tokens:20,output_tokens:10}})});
let oaiToolRespJson=JSON.parse(oaiToolResp["response.content"]);
assert.strictEqual(oaiToolRespJson.choices[0].finish_reason,"tool_calls");
assert.strictEqual(oaiToolRespJson.choices[0].message.tool_calls[0].function.name,"get_weather");
let oaiToolSt={"flow.convert_claude_to_openai_resp":"true","flow.model":"claude-opus-5-5"};
oaiToolSt=run(J+'/FormatClaudeStream.js',Object.assign(oaiToolSt,{"response.event.current.data":JSON.stringify({type:"content_block_start",content_block:{type:"tool_use",id:"toolu_9",name:"get_weather"}})}));
assert.strictEqual(JSON.parse(oaiToolSt["response.event.current.data"]).choices[0].delta.tool_calls[0].function.name,"get_weather");
oaiToolSt=run(J+'/FormatClaudeStream.js',Object.assign(oaiToolSt,{"response.event.current.data":JSON.stringify({type:"content_block_delta",delta:{type:"input_json_delta",partial_json:'{"city":"NYC"}'}})}));
assert.strictEqual(JSON.parse(oaiToolSt["response.event.current.data"]).choices[0].delta.tool_calls[0].function.arguments,'{"city":"NYC"}');
// 10. BudgetStatus, PrepFallback, CanarySplit, Embeddings, Responses API, and External Providers
let bs=run(J+'/BudgetStatus.js',{"ratelimit.QC-DeductBudget.used.count":"85000000","verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.limit":"100000000","verifyapikey.VA-VerifyAPIKey.apiproduct.developer.budget.warn_pct":"80"});
assert.strictEqual(bs["flow.budget_used_usd"],"85.000000"); assert.strictEqual(bs["flow.budget_remaining_usd"],"15.000000"); assert.strictEqual(bs["flow.budget_warning"],"true");
let fb=run(J+'/PrepFallback.js',{"flow.client_format":"openai","response.status.code":"429","request.content":JSON.stringify({model:"claude-opus-5-5",messages:[{role:"user",content:"hi"}]})},{fallbackModel:"gemini-3.6-flash"});
assert.strictEqual(fb["flow.fallback_used"],"true"); assert.strictEqual(fb["flow.fallback_reason"],"upstream_429"); assert.strictEqual(JSON.parse(fb["flow.fallback_body"]).model,"google/gemini-3.6-flash");
let cn=run(J+'/CanarySplit.js',{"flow.model":"gemini-3.6-flash","request.header.x-canary-key":"user-1","verifyapikey.VA-VerifyAPIKey.apiproduct.routing.canary.rules":JSON.stringify({"gemini-3.6-flash":[{model:"gemini-3.8-flash",weight:100}]})});
assert.strictEqual(cn["flow.model"],"gemini-3.8-flash"); assert.strictEqual(cn["flow.canary_bucket"],"canary:gemini-3.8-flash");
let embReq=run(J+'/PrepEmbeddings.js',{"request.content":JSON.stringify({model:"text-embedding-3-small",input:["hello","world"],dimensions:256})},{defaultEmbeddingModel:"text-embedding-005"});
assert.strictEqual(embReq["flow.embedding_model"],"text-embedding-005");
assert.strictEqual(JSON.parse(embReq["request.content"]).instances.length,2);
let embResp=run(J+'/FormatEmbeddings.js',{"flow.embedding_model":"text-embedding-005","response.content":JSON.stringify({predictions:[{embeddings:{values:[0.1,0.2],statistics:{token_count:4}}}]})});
assert.strictEqual(JSON.parse(embResp["response.content"]).data[0].embedding.length,2); assert.strictEqual(JSON.parse(embResp["response.content"]).usage.prompt_tokens,4);
let respReq=run(J+'/PrepResponses.js',{"request.content":JSON.stringify({model:"auto",instructions:"Be brief",input:"Hi",max_output_tokens:128})},{defaultModel:"gemini-3.6-flash"});
assert.strictEqual(respReq["flow.is_responses_api"],"true"); assert.strictEqual(JSON.parse(respReq["request.content"]).messages.length,2);
let respFmt=run(J+'/FormatResponses.js',{"response.content":JSON.stringify({id:"chatcmpl-9",model:"gemini-3.6-flash",choices:[{message:{role:"assistant",content:"Hello!"}}],usage:{prompt_tokens:10,completion_tokens:3,total_tokens:13,prompt_tokens_details:{cached_tokens:4}}})});
let respOut=JSON.parse(respFmt["response.content"]);
assert.strictEqual(respOut.object,"response"); assert.strictEqual(respOut.output[0].content[0].text,"Hello!"); assert.strictEqual(respOut.usage.input_tokens_details.cached_tokens,4);
let extSel=run(J+'/SelectExternalProvider.js',{"flow.raw_model":"openai/gpt-5.4","flow.model":"openai/gpt-5.4"},{enabledProviders:"openai,mistral,deepseek,anthropic-1p,azure"});
assert.strictEqual(extSel["flow.target_provider"],"ext-openai"); assert.strictEqual(extSel["flow.target_model"],"gpt-5.4");
let extPrep=run(J+'/PrepExternalRequest.js',{"flow.target_provider":"ext-openai","flow.target_model":"gpt-5.4","flow.is_streaming":"true","request.content":JSON.stringify({model:"openai/gpt-5.4",messages:[{role:"user",content:"hi"}]})});
assert.strictEqual(JSON.parse(extPrep["request.content"]).model,"gpt-5.4"); assert.strictEqual(JSON.parse(extPrep["request.content"]).stream_options.include_usage,true);
console.log("ok");
"""

    def test_generated_js(self):
        out = self.p("ai")
        py(AI, "--out", out, "--project", "p", "--claude", "--openai", "--auto-route", "--token-quota",
           "--budget", "--fallback-model", "gemini-3.6-flash", "--canary", "--embeddings", "--responses",
           "--external-providers", "openai,anthropic-1p,mistral,deepseek,azure")
        h = self.p("h.js")
        open(h, "w").write(self.HARNESS)
        run("node", h, os.path.join(out, "apiproxy/resources/jsc"))


class ValidatorCatchesBugs(Base):
    def _ai(self):
        out = self.p("ai")
        py(AI, "--out", out, "--project", "p", "--token-quota")
        return out

    def _pol(self, out, name):
        return os.path.join(out, "apiproxy", "policies", name + ".xml")

    @staticmethod
    def _sub(path, old, new):
        txt = open(path).read()
        assert old in txt, f"{old!r} not in {path}"
        with open(path, "w") as f:
            f.write(txt.replace(old, new))

    def test_ltq_pair_mismatch(self):
        out = self._ai()
        f = self._pol(out, "LTQ-TokenCount")
        self._sub(f, "verifyapikey.VA-VerifyAPIKey.client_id", "flow.emailId")
        r = py(VALIDATE, out, ok=False)
        self.assertIn("members disagree", r.stdout)

    def test_missing_policy_and_resource(self):
        out = self._ai()
        os.remove(self._pol(out, "EV-ModelResponse"))
        os.remove(os.path.join(out, "apiproxy/resources/jsc/ExtractPrompt.js"))
        r = py(VALIDATE, out, ok=False)
        self.assertIn("missing policy 'EV-ModelResponse'", r.stdout)
        self.assertIn("ExtractPrompt.js", r.stdout)

    def test_swallowed_enforcer(self):
        out = self._ai()
        f = self._pol(out, "LTQ-TokenEnforce")
        self._sub(f, 'continueOnError="false"', 'continueOnError="true"')
        r = py(VALIDATE, out, ok=False)
        self.assertIn("never enforced", r.stdout)

    def test_hardcoded_secret(self):
        out = self._ai()
        f = self._pol(out, "AM-RemoveAuthorization")
        self._sub(f, "<Remove>", '<Set><Headers><Header name="x-key">AIza' + "A" * 35 + "</Header></Headers></Set><Remove>")
        r = py(VALIDATE, out, ok=False)
        self.assertIn("hardcoded Google API key", r.stdout)

    def test_semantic_cache_distance_measure(self):
        out = self.p("ai_sc")
        py(AI, "--out", out, "--project", "p", "--cache-region", "us-central1",
           "--index-endpoint-host", "idx.vdb.vertexai.goog", "--index-endpoint-id", "1",
           "--deployed-index-id", "d", "--index-id", "2")
        f = self._pol(out, "SCL-Semantic-Cache-Lookup")
        self._sub(f, "<Threshold>0.95</Threshold>",
                  "<Threshold>0.15</Threshold><DistanceMeasureType>COSINE_DISTANCE</DistanceMeasureType>")
        self.validate(out)
        self._sub(f, "COSINE_DISTANCE", "MANHATTAN_DISTANCE")
        r = py(VALIDATE, out, ok=False)
        self.assertIn("invalid <DistanceMeasureType>", r.stdout)

    def test_sse_eventflow_violations(self):
        out = self.p("ai_sse")
        py(AI, "--out", out, "--project", "p", "--token-quota", "--armor-region", "us-central1")
        st = os.path.join(out, "apiproxy/targets/gemini-vertex-stream-target.xml")
        # 1. Wrong content-type, missing response.streaming.enabled, and disallowed AssignMessage in EventFlow
        self._sub(st, 'content-type="text/event-stream"', 'content-type="application/json"')
        self._sub(st, '<Property name="response.streaming.enabled">true</Property>', "")
        self._sub(st, "<Step>\n        <Name>JS-StreamMetrics</Name>",
                  "<Step><Name>AM-RemoveAuthorization</Name></Step>\n      <Step>\n        <Name>JS-StreamMetrics</Name>")
        # 2. LTQ in EventFlow with want-array=true + SMR reading response.content + SUP with ContinuousScan
        self._sub(self._pol(out, "LTQ-TokenCountSSE"), "response.event.current.data,false", "response.event.current.data,true")
        self._sub(self._pol(out, "SMR-SanitizeModelResponseSSE"), "response.event.current.data", "response.content")
        self._sub(self._pol(out, "SUP-UserPrompt"), "</SanitizeUserPrompt>",
                  "  <ContinuousScan>true</ContinuousScan>\n</SanitizeUserPrompt>")
        # 3. Policy outside EventFlow referencing response.event.current.data
        self._sub(self._pol(out, "LTQ-TokenCount"), "response.content", "response.event.current.data")
        r = py(VALIDATE, out, "--strict", ok=False)
        self.assertIn('content-type="text/event-stream"', r.stdout)
        self.assertIn("response.streaming.enabled", r.stdout)
        self.assertIn("not allowed in <EventFlow>", r.stdout)
        self.assertIn("pass false for want-array", r.stdout)
        self.assertIn("reading response.event.current.data", r.stdout)
        self.assertIn("supported only on SanitizeModelResponse", r.stdout)
        self.assertIn("outside <EventFlow>", r.stdout)

    def test_ide_gateway_and_product_bugs(self):
        out = self.p("ai_ide")
        py(AI, "--out", out, "--project", "p", "--token-quota", "--analytics")
        # 1. Escaped double quotes inside <Condition> JavaRegex (causes expressions.parser.RegexRequired on Apigee X)
        st = os.path.join(out, "apiproxy/targets/gemini-vertex-stream-target.xml")
        self._sub(st, 'flow.stream_done = "true"',
                  'response.event.current.data JavaRegex "(?s).*(\\"finishReason\\").*"')
        # 2. EventFlow JS setting flow.stream_done="true" without resetting flow.stream_done="false"
        js = os.path.join(out, "apiproxy/resources/jsc/StreamMetrics.js")
        self._sub(js, 'context.setVariable("flow.stream_done", "false");\n', "")
        # 3. Unguarded DataCapture in ProxyEndpoint PostFlow/Response when EventFlow is used
        px = os.path.join(out, "apiproxy/proxies/default.xml")
        self._sub(px, '<Name>DC-ModelAnalytics</Name>\n        <Condition>request.verb = "POST" and response.status.code = 200 and flow.is_streaming != "true"</Condition>',
                  '<Name>DC-ModelAnalytics</Name>\n        <Condition>request.verb = "POST" and response.status.code = 200</Condition>')
        # 4. API product with >1 entity in llmOperations AND mismatched operationGroup vs llmOperationGroup apiSource
        prod_path = os.path.join(out, "api_product.json")
        prod = json.load(open(prod_path))
        prod["llmOperationGroup"]["operationConfigs"][0]["llmOperations"].append(
            {"resource": "/models/gemini-3.5-pro:generateContent", "methods": ["POST"], "model": "gemini-3.5-pro"}
        )
        prod["operationGroup"] = {"operationConfigs": [
            {"apiSource": "other-proxy-without-llm", "operations": [{"resource": "/v1/models", "methods": ["GET"]}]}
        ]}
        json.dump(prod, open(prod_path, "w"))
        r = py(VALIDATE, out, "--strict", ok=False)
        self.assertIn("expressions.parser.RegexRequired", r.stdout)
        self.assertIn("without resetting flow.stream_done='false'", r.stdout)
        self.assertIn("DataCapture 'DC-ModelAnalytics' in PostFlow/Response lacks a streaming guard", r.stdout)
        self.assertIn("Operations must contain exactly one entity", r.stdout)
        self.assertIn("do not match llmOperationGroup apiSources", r.stdout)


class ValidatorBestPractices(Base):
    """Checks derived from the official Apigee proxy design best-practices page."""

    def _api(self, **extra):
        out = self.p("api")
        py(API, "--out", out, "--name", "o", "--basepath", "/o", "--target", "https://t", "--cache-ttl", "30")
        return out

    def test_scaffold_follows_cache_guidance(self):
        self.validate(self._api())

    def test_default_route_rule_must_be_last(self):
        out = self._api()
        f = os.path.join(out, "apiproxy/proxies/default.xml")
        txt = open(f).read()
        default = '  <RouteRule name="default">\n    <TargetEndpoint>default</TargetEndpoint>\n  </RouteRule>\n'
        extra = '  <RouteRule name="other">\n    <Condition>request.verb = "HEAD"</Condition>\n  </RouteRule>\n'
        with open(f, "w") as fh:
            fh.write(txt.replace(default, default + extra))
        r = py(VALIDATE, out, ok=False)
        self.assertIn("must be last", r.stdout)

    def test_cache_population_and_python_and_httpclient_and_callout_url(self):
        out = self._api()
        pol = os.path.join(out, "apiproxy/policies")
        f = os.path.join(pol, "RC-ResponseCache.xml")
        txt = open(f).read().replace(' or request.verb != "GET"', "")
        with open(f, "w") as fh:
            fh.write(txt)
        with open(os.path.join(pol, "SC-Bad.xml"), "w") as fh:
            fh.write('<ServiceCallout name="SC-Bad"><Response>r</Response><HTTPTargetConnection>'
                     '<URL>{flow.url}</URL></HTTPTargetConnection></ServiceCallout>')
        os.makedirs(os.path.join(out, "apiproxy/resources/jsc"))
        with open(os.path.join(out, "apiproxy/resources/jsc/unused.js"), "w") as fh:
            fh.write("httpClient.get('https://x');")
        r = py(VALIDATE, out, ok=False)
        self.assertIn("SkipCachePopulation", r.stdout)
        self.assertIn("URL protocol cannot come from a variable", r.stdout)
        self.assertIn("not referenced by any policy", r.stdout)
        self.assertIn("httpClient", r.stdout)

    def test_one_conditional_flow_per_route(self):
        # 1. Separate <Flow> per route (/low, /medium, /high) + version-prefix/action aliases pass --strict
        ok_dir = self.p("ai_separate_flows")
        py(AI, "--out", ok_dir, "--project", "p", "--token-quota", "--openai", "--auto-route")
        py(EDIT, "add-flow", ok_dir, "RouteLow",
           "--condition", '(proxy.pathsuffix MatchesPath "/low") and (request.verb = "POST")',
           "--before", "LLMTokenQuotaFlow")
        py(EDIT, "add-flow", ok_dir, "RouteMedium",
           "--condition", 'proxy.pathsuffix JavaRegex "^(/v1)?/medium:(generateContent|streamGenerateContent)$"',
           "--before", "LLMTokenQuotaFlow")
        py(EDIT, "add-flow", ok_dir, "RouteHigh",
           "--condition", '(proxy.pathsuffix MatchesPath "/high") and (request.verb = "POST")',
           "--before", "LLMTokenQuotaFlow")
        self.validate(ok_dir)

        # 2. Combined <Flow> with `or` across /low, /medium, /high fails --strict
        or_dir = self.p("ai_combined_or")
        py(AI, "--out", or_dir, "--project", "p")
        py(EDIT, "add-flow", or_dir, "TieredRoutes",
           "--condition", '(proxy.pathsuffix MatchesPath "/low") or (proxy.pathsuffix MatchesPath "/medium") or (proxy.pathsuffix MatchesPath "/high")')
        r1 = py(VALIDATE, or_dir, "--strict", ok=False)
        self.assertIn("combines multiple distinct paths", r1.stdout)
        self.assertIn("separate conditional <Flow>", r1.stdout)

        # 3. Combined <Flow> with JavaRegex alternation (both grouped and top-level) fails --strict
        rx_dir = self.p("ai_combined_regex")
        py(AI, "--out", rx_dir, "--project", "p")
        py(EDIT, "add-flow", rx_dir, "TieredRegex",
           "--condition", 'proxy.pathsuffix JavaRegex "^/(low|medium|high)$"')
        py(EDIT, "add-flow", rx_dir, "TieredTopPipe",
           "--condition", 'proxy.pathsuffix JavaRegex "^/low$|^/medium$|^/high$"')
        r2 = py(VALIDATE, rx_dir, "--strict", ok=False)
        self.assertIn("TieredRegex", r2.stdout)
        self.assertIn("TieredTopPipe", r2.stdout)
        self.assertIn("matches multiple routes via regex alternation", r2.stdout)

        # 4. Single <Flow> dispatching across /low, /medium, /high via Step conditions fails --strict
        step_dir = self.p("ai_step_branch")
        py(AI, "--out", step_dir, "--project", "p")
        py(EDIT, "add-flow", step_dir, "TieredSteps", "--condition", 'request.verb = "POST"')
        py(EDIT, "attach", step_dir, "AM-InitCacheStatus", "--flow", "TieredSteps", "--phase", "Request",
           "--condition", 'proxy.pathsuffix MatchesPath "/low"')
        py(EDIT, "attach", step_dir, "AM-InitCacheStatus", "--flow", "TieredSteps", "--phase", "Request",
           "--condition", 'proxy.pathsuffix MatchesPath "/medium"')
        py(EDIT, "attach", step_dir, "AM-InitCacheStatus", "--flow", "TieredSteps", "--phase", "Request",
           "--condition", 'proxy.pathsuffix MatchesPath "/high"')
        r3 = py(VALIDATE, step_dir, "--strict", ok=False)
        self.assertIn("branches across multiple paths", r3.stdout)
        self.assertIn("separate conditional <Flow>", r3.stdout)

    def test_product_double_wildcard_flagged(self):
        # 1. Explicit named paths + single-segment /* for dynamic IDs pass --strict
        ok_api = self.p("api_paths")
        py(API, "--out", ok_api, "--name", "items-v1", "--basepath", "/items/v1",
           "--target", "https://t", "--paths", "/items,/items/*")
        self.validate(ok_api)
        prod = json.load(open(os.path.join(ok_api, "api_product.json")))
        self.assertEqual([o["resource"] for o in prod["operationGroup"]["operationConfigs"][0]["operations"]],
                         ["/items", "/items/*"])

        # 2. Recursive wildcard /** in operationGroup or llmOperationGroup fails --strict
        bad_og = self.p("bad_og.json")
        json.dump({
            "name": "bad-og",
            "environments": ["dev"],
            "operationGroup": {"operationConfigs": [{
                "apiSource": "items-v1",
                "operations": [{"resource": "/**", "methods": ["GET", "POST"]}],
            }]},
        }, open(bad_og, "w"))
        r1 = py(VALIDATE, bad_og, "--strict", ok=False)
        self.assertIn("recursive wildcard '**'", r1.stdout)

        bad_llm = self.p("bad_llm.json")
        json.dump({
            "name": "bad-llm",
            "environments": ["dev"],
            "llmOperationGroup": {"operationConfigs": [{
                "apiSource": "ai-gw",
                "llmOperations": [{"resource": "/**", "methods": ["POST"], "model": "gemini-3.6-flash"}],
            }]},
        }, open(bad_llm, "w"))
        r2 = py(VALIDATE, bad_llm, "--strict", ok=False)
        self.assertIn("recursive wildcard '**'", r2.stdout)

    def test_proxy_operation_mode_llm_response_and_sse_lifecycle(self):
        # 1. AI gateway scaffold emits <ProxyOperationMode defaultFormat="...">LLM</ProxyOperationMode>,
        #    PostClientFlow SSE lifecycle vars, and optional <KeepAlive> + <ErrorEvent> (passing --strict even with 4 Steps)
        ai_dir = self.p("ai_pom_sse")
        py(AI, "--out", ai_dir, "--project", "p", "--openai", "--token-quota", "--analytics",
           "--armor-region", "us-central1", "--sse-keepalive", "15", "--sse-error-event")
        self.validate(ai_dir)
        manifest = open(os.path.join(ai_dir, "apiproxy/ai-gateway-v1.xml")).read()
        self.assertIn('<ProxyOperationMode defaultFormat="OPENAI_CHAT_COMPLETIONS">LLM</ProxyOperationMode>', manifest)
        ml = open(os.path.join(ai_dir, "apiproxy/policies/ML-CloudLogging.xml")).read()
        for v in ("response.event.stream.state", "response.event.stream.content.length",
                  "response.event.processed.count", "response.event.stream.keepalive.count", "llmresponse.source"):
            self.assertIn(v, ml)
        tgt = open(os.path.join(ai_dir, "apiproxy/targets/gemini-vertex-stream-target.xml")).read()
        self.assertIn('<KeepAlive interval="15">: keepalive</KeepAlive>', tgt)
        self.assertIn("<ErrorEvent>", tgt)

        # Gemini-only defaults to GEMINI_GENERATE_CONTENT; --no-proxy-operation-mode omits element
        ai_gem = self.p("ai_gem")
        py(AI, "--out", ai_gem, "--project", "p")
        self.validate(ai_gem)
        self.assertIn('<ProxyOperationMode defaultFormat="GEMINI_GENERATE_CONTENT">LLM</ProxyOperationMode>',
                      open(os.path.join(ai_gem, "apiproxy/ai-gateway-v1.xml")).read())
        ai_no_pom = self.p("ai_no_pom")
        py(AI, "--out", ai_no_pom, "--project", "p", "--no-proxy-operation-mode")
        self.validate(ai_no_pom)
        self.assertNotIn("ProxyOperationMode", open(os.path.join(ai_no_pom, "apiproxy/ai-gateway-v1.xml")).read())

        # 2. MCP gateway scaffold emits <ProxyOperationMode>MCP</ProxyOperationMode> and allows server/discover
        mcp_dir = self.p("mcp_pom")
        py(MCP, "--out", mcp_dir, "--name", "orders-mcp", "--basepath", "/orders/mcp",
           "--target", "https://orders.run.app/mcp", "--tools", "getOrder")
        self.validate(mcp_dir)
        self.assertIn("<ProxyOperationMode>MCP</ProxyOperationMode>",
                      open(os.path.join(mcp_dir, "apiproxy/orders-mcp.xml")).read())
        self.assertIn('server/discover',
                      open(os.path.join(mcp_dir, "apiproxy/proxies/default.xml")).read())

        # 3. Validator rejects bad <ProxyOperationMode>, bad <LLMResponse>, inline RaiseFault <LLMResponse>,
        #    and misplaced/invalid <KeepAlive> / <ErrorEvent>
        bad_dir = self.p("bad_pom")
        py(AI, "--out", bad_dir, "--project", "p")
        mf = os.path.join(bad_dir, "apiproxy/ai-gateway-v1.xml")
        mf_txt = open(mf).read()
        with open(mf, "w") as fh:
            fh.write(mf_txt.replace(
                '<ProxyOperationMode defaultFormat="GEMINI_GENERATE_CONTENT">LLM</ProxyOperationMode>',
                '<ProxyOperationMode defaultFormat="BOGUS_FMT">MVP</ProxyOperationMode>',
            ))
        rf_path = os.path.join(bad_dir, "apiproxy/policies/RF-BadInline.xml")
        with open(rf_path, "w") as fh:
            fh.write(
                '<RaiseFault name="RF-BadInline"><FaultResponse><LLMResponse><Message>x</Message></LLMResponse></FaultResponse></RaiseFault>'
            )
        am_path = os.path.join(bad_dir, "apiproxy/policies/AM-BadLLMResp.xml")
        with open(am_path, "w") as fh:
            fh.write(
                '<AssignMessage name="AM-BadLLMResp"><AssignTo type="response"/>'
                '<LLMResponse><FinishReason>bogus</FinishReason><StatusCode>999</StatusCode></LLMResponse></AssignMessage>'
            )
        t_path = os.path.join(bad_dir, "apiproxy/targets/gemini-vertex-stream-target.xml")
        t_txt = open(t_path).read()
        with open(t_path, "w") as fh:
            fh.write(t_txt.replace(
                "<EventFlow name=\"EventFlow\" content-type=\"text/event-stream\">\n    <Response>",
                "<EventFlow name=\"EventFlow\" content-type=\"text/event-stream\">\n    <Response>\n      <KeepAlive interval=\"0\">bad</KeepAlive>",
                1,
            ))
        t_buf = os.path.join(bad_dir, "apiproxy/targets/gemini-vertex-target.xml")
        t_buf_txt = open(t_buf).read()
        with open(t_buf, "w") as fh:
            fh.write(t_buf_txt.replace(
                "<Response/>", "<Response><ErrorEvent>misplaced</ErrorEvent></Response>", 1
            ))
        r = py(VALIDATE, bad_dir, ok=False)
        self.assertIn("unsupported value 'MVP'", r.stdout)
        self.assertIn("only supported for LLM mode", r.stdout)
        self.assertIn("inline <LLMResponse>", r.stdout)
        self.assertIn("missing required <Message>", r.stdout)
        self.assertIn("FinishReason", r.stdout)
        self.assertIn("HTTP status code", r.stdout)
        self.assertIn("positive integer interval", r.stdout)
        self.assertIn("<ErrorEvent> is only valid inside <EventFlow><Response>", r.stdout)

    def test_sharded_rate_card_compiler_and_product_limits(self):
        # 1. compile_rate_card.py compiles canonical rate_card.json into pre-flattened <2KB shards
        ai_dir = self.p("ai_shards")
        py(AI, "--out", ai_dir, "--project", "p", "--cost", "--claude", "--auto-route", "--fallback-model", "gemini-3.6-flash")
        self.validate(ai_dir)
        shards_out = self.p("compiled_shards.json")
        compiler = os.path.join(ROOT, "skills/apigee-ai-gateway/scripts/compile_rate_card.py")
        py(compiler, "--input", os.path.join(ai_dir, "rate_card.json"), "--output", shards_out)
        shards = json.load(open(shards_out))
        self.assertIn("rate__defaults", shards)
        self.assertIn("provider__google", shards)
        self.assertIn("model__gemini-3.6-flash", shards)
        # Pre-flattened model shard carries regionalMultiplier & no explicit cacheWrite markup on Gemini
        gem_shard = json.loads(shards["model__gemini-3.6-flash"])
        self.assertEqual(gem_shard["regionalMultiplier"], 1.1)
        self.assertEqual(gem_shard["cacheWriteInput"], gem_shard["input"])
        # ProxyEndpoint loads JS-PrepRateLookup + KVM-GetModelRates in PostFlow/Request (and refreshes on fallback)
        proxy_xml = open(os.path.join(ai_dir, "apiproxy/proxies/default.xml")).read()
        self.assertIn("<Name>JS-PrepRateLookup</Name>", proxy_xml)
        self.assertIn("flow.fallback_used = \"true\"", proxy_xml)

        # 2. Validator enforces Apigee X's 18-attribute API product limit
        too_many_attrs = self.p("too_many_attrs.json")
        with open(too_many_attrs, "w") as fh:
            json.dump({
                "name": "too-many",
                "environments": ["dev"],
                "attributes": [{"name": f"attr.{i}", "value": "v"} for i in range(19)],
                "operationGroup": {"operationConfigs": [{
                    "apiSource": "items-v1",
                    "operations": [{"resource": "/items", "methods": ["GET"]}],
                }]},
            }, fh)
        r_attr = py(VALIDATE, too_many_attrs, ok=False)
        self.assertIn("hard limit of 18 attributes", r_attr.stdout)

        # 3. Validator warns if KVM-GetModelRates is placed in PreFlow/Request when /auto exists
        pf_dir = self.p("preflow_kvm")
        py(AI, "--out", pf_dir, "--project", "p", "--cost", "--auto-route")
        pf_xml_path = os.path.join(pf_dir, "apiproxy/proxies/default.xml")
        pf_txt = open(pf_xml_path).read()
        with open(pf_xml_path, "w") as fh:
            fh.write(pf_txt.replace(
                "    </Request>\n    <Response/>",
                "      <Step>\n        <Name>KVM-GetModelRates</Name>\n      </Step>\n    </Request>\n    <Response/>",
                1,
            ))
        r_pf = py(VALIDATE, pf_dir, "--strict", ok=False)
        self.assertIn("PreFlow/Request before /auto or /v1/embeddings resolves the final model", r_pf.stdout)

    def test_decision_callout_validation(self):
        # 1. Valid DecisionCallout (noul + choice + score + ExpirySettings + CacheScope) passes --strict
        ok_dir = self.p("dc_ok")
        py(AI, "--out", ok_dir, "--project", "p")
        ok_pol = self.p("DEC-RouteAndGuard.xml")
        with open(ok_pol, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<DecisionCallout continueOnError="false" enabled="true" name="DEC-RouteAndGuard">
  <DisplayName>AI Decision</DisplayName>
  <IgnoreUnresolvedVariables>false</IgnoreUnresolvedVariables>
  <GeminiDecision>
    <Endpoint>projects/my-proj/locations/global/models/gemini-decision-2</Endpoint>
    <ServiceUrl>https://aiplatform.googleapis.com</ServiceUrl>
  </GeminiDecision>
  <DecisionInputSource name="prompt">{flow.userPrompt}</DecisionInputSource>
  <Questions>
    <Question id="safe" type="noul">
      <Instructions>Is the prompt safe?</Instructions>
      <Criteria><True>Safe.</True><False>Unsafe.</False></Criteria>
      <MinimumConfidence>0.8</MinimumConfidence>
    </Question>
    <Question id="tier" type="choice">
      <Instructions>Pick model tier.</Instructions>
      <Options>
        <Option id="pro">Complex.</Option>
        <Option id="flash">Simple.</Option>
      </Options>
    </Question>
    <Question id="risk" type="score">
      <Instructions>Rate risk.</Instructions>
      <Criteria><Level>Low.</Level><Level>High.</Level></Criteria>
    </Question>
  </Questions>
  <MinimumConfidence>0.7</MinimumConfidence>
  <OnUndecided>Continue</OnUndecided>
  <ExpirySettings><TimeoutInSeconds ref="flow.ttl">300</TimeoutInSeconds></ExpirySettings>
  <CacheScope>Exclusive</CacheScope>
</DecisionCallout>
""")
        py(EDIT, "add-policy", ok_dir, ok_pol)
        py(EDIT, "attach", ok_dir, "DEC-RouteAndGuard", "--after", "VA-VerifyAPIKey")
        self.validate(ok_dir)

        # 2. Invalid DecisionCallout catches deployment-time errors + gemini-decision-exp warning
        bad_dir = self.p("dc_bad")
        py(AI, "--out", bad_dir, "--project", "p")
        bad_pol = self.p("DEC-Bad.xml")
        with open(bad_pol, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<DecisionCallout continueOnError="false" enabled="true" name="DEC-Bad">
  <GeminiDecision>
    <Endpoint>projects/my-proj/locations/us/models/gemini-decision-exp</Endpoint>
    <ServiceUrl>https://example.com?foo=1</ServiceUrl>
  </GeminiDecision>
  <DecisionInputSource name="p1">{flow.userPrompt}</DecisionInputSource>
  <DecisionInputSource name="p1"></DecisionInputSource>
  <Questions>
    <Question id="q1" type="choice">
      <Instructions>Pick.</Instructions>
      <Criteria><True>bad</True></Criteria>
      <Options><Option id="a,b">Only one</Option></Options>
      <MinimumConfidence>1.5</MinimumConfidence>
    </Question>
    <Question id="q1" type="score">
      <Criteria><Level>Only one</Level></Criteria>
    </Question>
  </Questions>
  <MinimumConfidence>1.0</MinimumConfidence>
  <OnUndecided>Stop</OnUndecided>
  <ExpirySettings><TimeoutInSeconds>{flow.ttl}</TimeoutInSeconds></ExpirySettings>
  <CacheScope>Org</CacheScope>
</DecisionCallout>
""")
        py(EDIT, "add-policy", bad_dir, bad_pol)
        py(EDIT, "attach", bad_dir, "DEC-Bad", "--after", "VA-VerifyAPIKey")
        r = py(VALIDATE, bad_dir, ok=False)
        for expected in (
            "gemini-decision-exp",
            "unsupported multi-region location 'us'",
            "cannot contain query strings",
            "disallowed host",
            "duplicate <DecisionInputSource> name 'p1'",
            "empty template",
            "cannot define <Criteria>",
            "requires 2 to 255 <Option>",
            "invalid <Option> id 'a,b'",
            "duplicate <Question> id 'q1'",
            "missing required <Instructions>",
            "requires 2 to 255 <Level>",
            "must be a decimal in [0.0, 1.0]",
            "set strictly < 1.0",
            "<OnUndecided> 'Stop' is invalid",
            "cannot use {variable} template syntax",
            "<CacheScope> 'Org' is invalid",
        ):
            self.assertIn(expected, r.stdout)


class SecurityHardening(Base):
    """Checks/options derived from 'Best practices for securing applications and APIs using Apigee'."""

    def test_backend_mtls_and_xml_threat(self):
        out = self.p("s")
        py(API, "--out", out, "--name", "s", "--basepath", "/s", "--target", "https://b.example.com",
           "--xml-threat", "--target-truststore", "ref://backend-ts", "--target-mtls", "ref://client-ks:client")
        self.validate(out)
        t = open(os.path.join(out, "apiproxy/targets/default.xml")).read()
        self.assertIn("<KeyStore>ref://client-ks</KeyStore>", t)
        self.assertIn("<KeyAlias>client</KeyAlias>", t)
        self.assertTrue(os.path.isfile(os.path.join(out, "apiproxy/policies/XTP-XMLThreatProtection.xml")))

    def test_plaintext_and_insecure_tls_flagged(self):
        out = self.p("p")
        py(API, "--out", out, "--name", "p", "--basepath", "/p", "--target", "http://public.example.com")
        f = os.path.join(out, "apiproxy/targets/default.xml")
        txt = open(f).read().replace("</URL>", "</URL>\n    <SSLInfo><Enabled>true</Enabled><ClientAuthEnabled>true</ClientAuthEnabled>"
                                      "<IgnoreValidationErrors>true</IgnoreValidationErrors></SSLInfo>")
        with open(f, "w") as fh:
            fh.write(txt)
        r = py(VALIDATE, out, ok=False)
        self.assertIn("plaintext HTTP", r.stdout)
        self.assertIn("IgnoreValidationErrors", r.stdout)
        self.assertIn("needs <KeyStore> and <KeyAlias>", r.stdout)

    def test_internal_http_backend_allowed(self):
        out = self.p("i")
        py(API, "--out", out, "--name", "i", "--basepath", "/i", "--target", "http://10.0.0.5:8080")
        self.validate(out)

    def test_auth_mediation_validation(self):
        # 1. Valid Ingress (with catch-all + ProtectedResourceMetadata) + Egress (in TargetEndpoint)
        #    also proves Ingress AuthMediation satisfies caller auth without VerifyAPIKey!
        ok_dir = self.p("am_ok")
        py(API, "--out", ok_dir, "--name", "am-ok", "--basepath", "/orders", "--target", "https://backend.example.com",
           "--auth", "none")
        ing_pol = self.p("AMED-VerifyCaller.xml")
        with open(ing_pol, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<AuthMediation continueOnError="false" enabled="true" name="AMED-VerifyCaller">
  <Ingress name="partner">
    <Condition>proxy.pathsuffix MatchesPath "/partner/*"</Condition>
    <AuthProvider>projects/my-proj/locations/global/authProviders/partner-idp</AuthProvider>
    <Source>request.header.x-partner-token</Source>
  </Ingress>
  <Ingress name="corp">
    <AuthProvider>projects/my-proj/locations/global/authProviders/corp-okta</AuthProvider>
    <RequiredScopes>orders.read</RequiredScopes>
  </Ingress>
  <ProtectedResourceMetadata enabled="true">
    <ResourceName>Orders API</ResourceName>
    <ScopesSupported><Scope>orders.read</Scope></ScopesSupported>
  </ProtectedResourceMetadata>
</AuthMediation>
""")
        eg_pol = self.p("AMED-BackendCred.xml")
        with open(eg_pol, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<AuthMediation continueOnError="false" enabled="true" name="AMED-BackendCred">
  <Egress>
    <AuthProvider>projects/my-proj/locations/global/authProviders/backend-oauth</AuthProvider>
  </Egress>
</AuthMediation>
""")
        py(EDIT, "add-policy", ok_dir, ing_pol)
        py(EDIT, "add-policy", ok_dir, eg_pol)
        py(EDIT, "attach", ok_dir, "AMED-VerifyCaller", "--flow", "PreFlow", "--phase", "Request")
        py(EDIT, "attach", ok_dir, "AMED-BackendCred", "--endpoint", "targets/default.xml",
           "--flow", "PreFlow", "--phase", "Request")
        self.validate(ok_dir)

        # 2. Invalid AuthMediation: both forms, missing AuthProvider, rule after catch-all,
        #    ProtectedResourceMetadata on Egress, unsupported elements, and wrong endpoint placement
        bad_dir = self.p("am_bad")
        py(API, "--out", bad_dir, "--name", "am-bad", "--basepath", "/bad", "--target", "https://backend.example.com",
           "--auth", "none")
        bad_ing = self.p("AMED-BadIngress.xml")
        with open(bad_ing, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<AuthMediation version="1" name="AMED-BadIngress">
  <Description>not allowed</Description>
  <Ingress name="r1">
    <AuthProvider>projects/my-proj/locations/global/authProviders/corp</AuthProvider>
  </Ingress>
  <Ingress name="r1">
    <Condition>proxy.pathsuffix MatchesPath "/partner/*"</Condition>
  </Ingress>
</AuthMediation>
""")
        bad_eg = self.p("AMED-BadEgress.xml")
        with open(bad_eg, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<AuthMediation name="AMED-BadEgress">
  <Egress/>
  <ProtectedResourceMetadata enabled="true"/>
</AuthMediation>
""")
        py(EDIT, "add-policy", bad_dir, bad_ing)
        py(EDIT, "add-policy", bad_dir, bad_eg)
        py(EDIT, "attach", bad_dir, "AMED-BadIngress", "--endpoint", "targets/default.xml",
           "--flow", "PreFlow", "--phase", "Request")
        py(EDIT, "attach", bad_dir, "AMED-BadEgress", "--flow", "PreFlow", "--phase", "Request")
        r = py(VALIDATE, bad_dir, ok=False)
        for expected in (
            "unsupported 'version' attribute",
            "unsupported <Description>",
            "duplicate <Ingress> name 'r1'",
            "missing required <AuthProvider>",
            "after an unconditional catch-all rule",
            "only valid on Ingress policies",
            "(<Ingress>) is attached to a TargetEndpoint",
            "(<Egress>) is attached to a ProxyEndpoint",
        ):
            self.assertIn(expected, r.stdout)

        # 3. Ingress without unconditional catch-all emits security warning
        warn_dir = self.p("am_warn")
        py(API, "--out", warn_dir, "--name", "am-warn", "--basepath", "/w", "--target", "https://backend.example.com",
           "--auth", "none")
        warn_pol = self.p("AMED-NoCatchAll.xml")
        with open(warn_pol, "w") as fh:
            fh.write("""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<AuthMediation name="AMED-NoCatchAll">
  <Ingress name="partner">
    <Condition>proxy.pathsuffix MatchesPath "/partner/*"</Condition>
    <AuthProvider>projects/my-proj/locations/global/authProviders/partner-idp</AuthProvider>
  </Ingress>
</AuthMediation>
""")
        py(EDIT, "add-policy", warn_dir, warn_pol)
        py(EDIT, "attach", warn_dir, "AMED-NoCatchAll", "--flow", "PreFlow", "--phase", "Request")
        r_warn = py(VALIDATE, warn_dir, "--strict", ok=False)
        self.assertIn("no unconditional catch-all <Ingress> rule", r_warn.stdout)


class BundleEdit(Base):
    def test_update_existing_proxy_locally(self):
        out = self.p("orders")
        py(API, "--out", out, "--name", "orders-v1", "--basepath", "/orders/v1", "--target", "https://t")
        pol = self.p("SA-Burst.xml")
        open(pol, "w").write('<SpikeArrest name="SA-Burst"><Rate>5ps</Rate></SpikeArrest>')
        py(EDIT, "add-policy", out, pol)
        py(EDIT, "attach", out, "SA-Burst", "--flow", "PreFlow", "--phase", "Request",
           "--after", "VA-VerifyAPIKey", "--condition", 'request.verb = "POST"')
        py(EDIT, "add-flow", out, "Admin", "--condition", 'proxy.pathsuffix MatchesPath "/admin/**"', "--first")
        py(EDIT, "set-basepath", out, "/orders/v2")
        py(EDIT, "set-target-url", out, "https://new-backend")
        self.validate(out)
        o = py(EDIT, "outline", out).stdout
        self.assertIn("SA-Burst", o)
        self.assertIn("basepath=/orders/v2", o)
        self.assertLess(o.index("VA-VerifyAPIKey"), o.index("SA-Burst"))
        py(EDIT, "remove-policy", out, "SA-Burst")
        self.validate(out)
        self.assertNotIn("SA-Burst", open(os.path.join(out, "apiproxy/orders-v1.xml")).read())

    def test_eventflow_attach_outline_detach(self):
        out = self.p("ai_edit")
        py(AI, "--out", out, "--project", "p")
        pol = self.p("ML-EventAudit.xml")
        open(pol, "w").write('<MessageLogging name="ML-EventAudit"><CloudLogging>'
                             '<LogName>projects/{organization.name}/logs/sse</LogName>'
                             '<Message contentType="text/plain">{response.event.current.count}</Message>'
                             '<ResourceType>api</ResourceType></CloudLogging></MessageLogging>')
        py(EDIT, "add-policy", out, pol)
        py(EDIT, "attach", out, "ML-EventAudit", "--endpoint", "targets/gemini-vertex-stream-target.xml",
           "--flow", "EventFlow", "--phase", "Response", "--after", "JS-StreamMetrics")
        self.validate(out)
        o = py(EDIT, "outline", out).stdout
        self.assertIn("EventFlow (content-type=text/event-stream).Response", o)
        self.assertIn("ML-EventAudit", o)
        py(EDIT, "remove-policy", out, "ML-EventAudit")
        self.validate(out)


class Lifecycle(Base):
    def setUp(self):
        super().setUp()
        import mock_apigee
        self.srv, self.state = mock_apigee.start()
        self.env = dict(os.environ, APIGEE_TOKEN="test", APIGEE_ORG="org1",
                        APIGEE_API_BASE=f"http://127.0.0.1:{self.srv.server_port}")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def ctl(self, *a, **kw):
        return py(CTL, *a, env=self.env, **kw)

    def test_create_update_diff_rollback(self):
        out = self.p("orders")
        py(API, "--out", out, "--name", "orders-v1", "--basepath", "/orders/v1", "--target", "https://t")
        self.ctl("update", out, "--env", "dev")
        self.assertEqual(self.state.deployments[("apis", "dev", "orders-v1")], "1")

        # export what is deployed, change it, diff, redeploy
        ex = self.p("export")
        self.ctl("export", "orders-v1", "--env", "dev", "--out", ex)
        py(EDIT, "set-target-url", ex, "https://v2")
        d = self.ctl("diff", ex, "--env", "dev").stdout
        self.assertIn("+    <URL>https://v2</URL>", d)
        self.ctl("update", ex, "--env", "dev")
        self.assertEqual(self.state.deployments[("apis", "dev", "orders-v1")], "2")

        self.ctl("rollback", "orders-v1", "--env", "dev")
        self.assertEqual(self.state.deployments[("apis", "dev", "orders-v1")], "1")
        self.assertIn("orders-v1", self.ctl("list").stdout)

    def test_invalid_bundle_is_not_imported(self):
        out = self.p("bad")
        py(API, "--out", out, "--name", "bad", "--basepath", "/bad", "--target", "https://t")
        os.remove(os.path.join(out, "apiproxy/policies/SA-SpikeArrest.xml"))
        self.ctl("import", out, ok=False)
        self.assertEqual(self.state.bundles["apis"], {})

    def test_shared_flow_and_config(self):
        sf = self.p("sf")
        py(SF, "--out", sf, "--name", "sf-sec", "--features", "apikey,spikearrest")
        self.ctl("update", sf, "--env", "dev")
        self.assertEqual(self.state.deployments[("sharedflows", "dev", "sf-sec")], "1")
        self.ctl("flowhook-attach", "PreProxyFlowHook", "sf-sec", "--env", "dev")

        out = self.p("api")
        py(API, "--out", out, "--name", "o", "--basepath", "/o", "--target", "https://t")
        self.ctl("product-apply", os.path.join(out, "api_product.json"), "--env", "dev")
        self.ctl("product-apply", os.path.join(out, "api_product.json"), "--env", "dev")  # idempotent update
        self.assertEqual(self.state.products["o-standard"]["environments"], ["dev"])
        self.ctl("kvm-put", "creds", "router-key", "-", "--env", "dev", stdin="s3cr3t\n")
        self.assertEqual(self.state.kvms[("dev", "creds")]["router-key"], "s3cr3t")
        mask = self.p("mask.json")
        with open(mask, "w") as fh:
            json.dump({"requestJSONPaths": ["$.password"], "variables": ["request.header.authorization"]}, fh)
        self.ctl("debugmask-apply", mask, "--env", "dev")
        self.assertEqual(self.state.debugmasks["dev"]["requestJSONPaths"], ["$.password"])
        with open(mask, "w") as fh:
            json.dump({"bogus": []}, fh)
        self.ctl("debugmask-apply", mask, "--env", "dev", ok=False)


class Provisioning(Base):
    """apigee-x-provisioning wrapper (fake terraform) and Terraform module tests (real terraform, mocked providers)."""

    def _run(self, *args, ok=True, stdin=None):
        env = dict(os.environ, TERRAFORM=os.path.join(ROOT, "tests", "fake_terraform.py"), FAKE_TF_LOG=self.p("tf.log"))
        return py(PROVISION, *args, "--workdir", self.p("infra"), env=env, ok=ok, stdin=stdin)

    def test_defaults_payg_intermediate_analytics(self):
        self._run("apply", "--project", "my-proj", "--region", "us-central1", "--auto-approve")
        v = json.load(open(self.p("infra", "terraform.tfvars.json")))
        self.assertEqual(v["billing_type"], "PAYG")
        self.assertEqual(v["environments"], {"dev": {}})          # module defaults: INTERMEDIATE + analytics
        self.assertEqual(v["routing"], "external")
        self.assertNotIn("use_cmek", v)                           # GMEK default
        self.assertNotIn("network_mode", v)                       # PSC default
        self.assertNotIn("control_plane_location", v)             # without Data Residency default
        self.assertNotIn("envgroup_hostnames", v)                 # nip.io default
        log = open(self.p("tf.log")).read()
        self.assertIn("init -input=false", log)
        self.assertIn("plan -input=false -out=tfplan", log)
        self.assertIn("apply -input=false tfplan", log)
        self.assertIn("APIGEE_ORG=my-proj", open(self.p("infra", "apigee-x.env")).read())
        self.assertTrue(os.path.isfile(self.p("infra", "main.tf")))
        self.assertTrue(os.path.isfile(self.p("infra", "enterprise.tf")))

    def test_interactive_wizard_defaults_and_export(self):
        # Press Enter on every optional prompt -> accepts PAYG, INTERMEDIATE+Analytics, PSC, GMEK, no DR, external, nip.io, Google cert
        answers = "\n".join([
            "wiz-proj",      # 1. project
            "asia-south1",   # 2. primary region
            "",              #    additional regions (none)
            "",              # 3. billing (default PAYG)
            "",              # 4. environments (default dev:INTERMEDIATE)
            "",              # 5. network_mode (default PSC)
            "",              #    existing VPC (auto-create)
            "",              # 6. encryption (default GMEK)
            "",              # 7. data residency (default n)
            "",              # 8. routing (default external)
            "",              # 9. domain (default nip.io)
            "",              # 10. cert_mode (default google_managed)
            "",              # 11. enterprise options (default n)
            "export",        # action -> export standalone HCL package
        ]) + "\n"
        self._run("wizard", stdin=answers)
        tfvars_hcl = open(self.p("infra", "terraform.tfvars")).read()
        self.assertIn('project_id = "wiz-proj"', tfvars_hcl)
        self.assertIn('region = "asia-south1"', tfvars_hcl)
        self.assertIn('billing_type = "PAYG"', tfvars_hcl)
        self.assertIn('type = "INTERMEDIATE"', tfvars_hcl)
        self.assertTrue(os.path.isfile(self.p("infra", "routing.tf")))

    def test_env_specs_hostnames_and_enterprise_options(self):
        self._run(
            "plan", "--project", "p", "--region", "europe-west1",
            "--additional-region", "europe-west4",
            "--network-mode", "VPC_PEERING",
            "--env", "dev",
            "--env", "test:BASE:noanalytics@nonprod",
            "--env", "prod:COMPREHENSIVE",
            "--hostname", "prod-group=api.example.com",
            "--dns-zone", "example-zone",
            "--cloud-armor", "--http-redirect", "--nat-ips", "--cmek",
            "--addon", "api_security",
            "--southbound-psc", "orders=projects/bp/regions/europe-west1/serviceAttachments/sa",
            "--peered-dns", "corp=corp.internal",
            "--state-bucket", "tf-state",
        )
        v = json.load(open(self.p("infra", "terraform.tfvars.json")))
        self.assertEqual(v["network_mode"], "VPC_PEERING")
        self.assertEqual(v["additional_regions"], {"europe-west4": {}})
        self.assertEqual(v["environments"]["test"], {"type": "BASE", "analytics": False, "envgroup": "nonprod"})
        self.assertEqual(v["environments"]["prod"], {"type": "COMPREHENSIVE"})
        self.assertEqual(v["envgroup_hostnames"], {"prod-group": ["api.example.com"]})
        self.assertEqual(v["dns_managed_zone"], "example-zone")
        self.assertTrue(v["enable_cloud_armor"])
        self.assertTrue(v["enable_http_redirect"])
        self.assertTrue(v["enable_nat_ips"])
        self.assertTrue(v["use_cmek"])
        self.assertEqual(v["addons"], {"api_security": True})
        self.assertEqual(v["peered_dns_zones"], {"corp": {"domain": "corp.internal."}})
        self.assertIn("orders", v["southbound_psc_endpoints"])
        self.assertIn('bucket = "tf-state"', open(self.p("infra", "backend.tf")).read())
        self.assertNotIn("apply", open(self.p("tf.log")).read())

    def test_rejects_bad_input_evaluation_and_destroy(self):
        self._run("plan", "--project", "p", "--region", "r", "--billing", "EVALUATION", ok=False)
        self._run("plan", "--project", "p", "--region", "r", "--env", "dev:HUGE", ok=False)
        self._run("plan", "--project", "p", "--region", "r", "--routing", "internal", ok=False)
        self._run("plan", "--project", "p", "--region", "r", "--routing", "external-regional", ok=False)
        self._run("plan", "--project", "p", "--region", "r", "--control-plane-location", "us", ok=False)
        self._run("plan", "--project", "p", "--region", "r", "--peered-dns", "z=corp.internal", ok=False)
        self._run("destroy", ok=False)

    @unittest.skipUnless(shutil.which(os.environ.get("TERRAFORM", "terraform")), "terraform not installed")
    def test_terraform_module(self):
        tf = shutil.which(os.environ.get("TERRAFORM", "terraform"))
        work = self.p("mod")
        shutil.copytree(TF_MODULE, work)
        run(tf, f"-chdir={work}", "init", "-backend=false", "-input=false")
        run(tf, f"-chdir={work}", "validate")
        run(tf, f"-chdir={work}", "test")


class ConsumerAndConfigManagement(Base):
    """Developers, apps, keys, products, KVMs (all scopes) and target servers via apigee_ctl.py (mock API)."""

    def setUp(self):
        super().setUp()
        import mock_apigee
        self.srv, self.state = mock_apigee.start()
        self.env = dict(os.environ, APIGEE_TOKEN="test", APIGEE_ORG="org1", APIGEE_ENV="dev",
                        APIGEE_API_BASE=f"http://127.0.0.1:{self.srv.server_port}")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def ctl(self, *a, **kw):
        return py(CTL, *a, env=self.env, **kw)

    def test_developer_app_key_lifecycle(self):
        out = self.p("api")
        py(API, "--out", out, "--name", "o", "--basepath", "/o", "--target", "https://t")
        self.ctl("product-apply", os.path.join(out, "api_product.json"))
        self.assertIn("o-standard", self.ctl("product-list").stdout)

        r = self.ctl("app-create", "jane@example.com", "jane-app", "--product", "o-standard",
                     "--create-developer", "--credentials-out", self.p("creds.json"))
        self.assertIn("Created developer jane@example.com", r.stdout)
        self.assertIn("key=KEY0001abcdefgh", r.stdout)
        self.assertNotIn("SECRET0001xyz", r.stdout)                       # secret masked
        self.assertEqual(oct(os.stat(self.p("creds.json")).st_mode & 0o777), "0o600")
        self.assertEqual(json.load(open(self.p("creds.json")))["consumerSecret"], "SECRET0001xyz")

        # idempotent re-run adds a missing product to the existing key instead of creating a second app
        self.state.products["o-premium"] = {"name": "o-premium"}
        r = self.ctl("app-create", "jane@example.com", "jane-app", "--product", "o-standard", "--product", "o-premium")
        self.assertIn("Added o-premium", r.stdout)
        self.assertEqual(len(self.state.apps), 1)
        self.assertIn("o-premium", self.ctl("app-list", "jane@example.com").stdout)
        self.assertIn("SECRET0001xyz", self.ctl("app-get", "jane@example.com", "jane-app", "--show-secret").stdout)

        self.ctl("key-revoke", "jane@example.com", "jane-app", "KEY0001abcdefgh", "--product", "o-premium")
        cred = self.state.apps[("jane@example.com", "jane-app")]["credentials"][0]
        self.assertEqual({p["apiproduct"]: p["status"] for p in cred["apiProducts"]}["o-premium"], "revoked")
        self.ctl("key-revoke", "jane@example.com", "jane-app", "KEY0001abcdefgh")
        self.assertEqual(self.state.apps[("jane@example.com", "jane-app")]["credentials"][0]["status"], "revoked")

        self.assertIn("jane@example.com", self.ctl("developer-list").stdout)
        self.ctl("app-delete", "jane@example.com", "jane-app", ok=False)    # needs --yes
        self.ctl("app-delete", "jane@example.com", "jane-app", "--yes")
        self.ctl("developer-delete", "jane@example.com", "--yes")
        self.ctl("product-delete", "o-standard", "--yes")
        self.assertEqual(self.state.developers, {})
        self.assertNotIn("o-standard", self.state.products)

    def test_kvm_scopes_and_masking(self):
        self.ctl("kvm-put", "cfg", "api-key", "-", stdin="supersecretvalue\n")          # env scope (APIGEE_ENV)
        self.ctl("kvm-put", "global", "flag", "on", "--org-scope")
        self.ctl("kvm-put", "local", "limit", "5", "--proxy", "orders-v1")
        self.assertEqual(self.state.kvms[("dev", "cfg")]["api-key"], "supersecretvalue")
        self.assertIn(("_org", "global"), self.state.kvms)
        self.assertIn(("proxy:orders-v1", "local"), self.state.kvms)
        listing = self.ctl("kvm-entries", "cfg").stdout
        self.assertIn("api-key", listing)
        self.assertNotIn("supersecretvalue", listing)
        self.assertIn("supersecretvalue", self.ctl("kvm-get", "cfg", "api-key", "--show").stdout)
        self.assertIn("cfg", self.ctl("kvm-list").stdout)
        self.ctl("kvm-delete-entry", "cfg", "api-key", ok=False)
        self.ctl("kvm-delete-entry", "cfg", "api-key", "--yes")
        self.ctl("kvm-delete", "global", "--org-scope", "--yes")
        self.assertNotIn(("_org", "global"), self.state.kvms)

    def test_target_servers(self):
        ts = self.p("ts.json")
        with open(ts, "w") as f:
            json.dump({"name": "orders-backend", "host": "orders.internal", "port": 443, "isEnabled": True,
                       "sSLInfo": {"enabled": True}}, f)
        self.ctl("targetserver-apply", ts)
        self.assertIn("orders-backend", self.ctl("targetserver-list").stdout)
        self.assertIn("orders.internal", self.ctl("targetserver-get", "orders-backend").stdout)
        self.ctl("targetserver-delete", "orders-backend", ok=False)
        self.ctl("targetserver-delete", "orders-backend", "--yes")
        self.assertEqual(self.state.targetservers, {})

    def test_product_apply_validates_llm_operations(self):
        bad1 = self.p("bad_multi_ops.json")
        json.dump({
            "name": "bad-multi",
            "environments": ["dev"],
            "llmOperationGroup": {"operationConfigs": [{
                "apiSource": "ai-gw",
                "llmOperations": [
                    {"resource": "/**", "methods": ["POST"], "model": "gemini-3.6-flash"},
                    {"resource": "/**", "methods": ["POST"], "model": "claude-haiku-5-5"},
                ],
            }]},
        }, open(bad1, "w"))
        r1 = self.ctl("product-apply", bad1, ok=False)
        self.assertIn("exactly 1 entity", r1.stderr)

        bad2 = self.p("bad_mismatch.json")
        json.dump({
            "name": "bad-mismatch",
            "environments": ["dev"],
            "operationGroup": {"operationConfigs": [
                {"apiSource": "ai-gw", "operations": [{"resource": "/**", "methods": ["POST"]}]},
                {"apiSource": "extra-gw", "operations": [{"resource": "/**", "methods": ["POST"]}]},
            ]},
            "llmOperationGroup": {"operationConfigs": [{
                "apiSource": "ai-gw",
                "llmOperations": [{"resource": "/**", "methods": ["POST"], "model": "gemini-3.6-flash"}],
            }]},
        }, open(bad2, "w"))
        r2 = self.ctl("product-apply", bad2, ok=False)
        self.assertIn("do not match llmOperationGroup", r2.stderr)


class DeployScript(Base):
    def test_package_only(self):
        out = self.p("o")
        py(API, "--out", out, "--name", "o", "--basepath", "/o", "--target", "https://t")
        z = self.p("o.zip")
        run("bash", DEPLOY, out, "--package-only", "--out", z)
        import zipfile
        self.assertIn("apiproxy/o.xml", zipfile.ZipFile(z).namelist())


class InstallScript(Base):
    def test_install_modes(self):
        inst = os.path.join(ROOT, "install.sh")
        home = self.p("home")
        os.makedirs(home, exist_ok=True)
        run("bash", inst, env={"HOME": home})
        self.assertTrue(os.path.islink(os.path.join(home, ".gemini/config/plugins/apigee-skills")))
        run("bash", inst, ok=False, env={"HOME": home})
        run("bash", inst, "--copy", "--force", env={"HOME": home})
        self.assertTrue(os.path.isfile(os.path.join(home, ".gemini/config/plugins/apigee-skills/plugin.json")))

        proj = self.p("proj")
        run("bash", inst, "--project", proj)
        self.assertTrue(os.path.isfile(os.path.join(proj, ".agents/skills/apigee-proxy-builder/SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(proj, ".agents/rules/apigee_proxy_standards.md")))
        self.assertTrue(os.path.isfile(os.path.join(proj, ".agents/agents/apigee-architect.md")))

        claude = self.p("claude")
        run("bash", inst, "--claude", claude)
        self.assertTrue(os.path.isfile(os.path.join(claude, ".claude/skills/apigee-ai-gateway/SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(claude, ".claude/rules/security_and_governance.md")))
        ca = open(os.path.join(claude, ".claude/agents/apigee-architect.md")).read()
        self.assertIn("name: apigee-architect", ca)
        self.assertNotIn("mainAgent:", ca)

        copilot = self.p("copilot")
        run("bash", inst, "--copilot", copilot)
        self.assertTrue(os.path.isfile(os.path.join(copilot, ".github/skills/apigee-mcp-gateway/SKILL.md")))
        self.assertTrue(os.path.isfile(
            os.path.join(copilot, ".github/instructions/apigee_proxy_standards.instructions.md")))
        cpa = open(os.path.join(copilot, ".github/agents/apigee-architect.agent.md")).read()
        self.assertIn("name: apigee-architect", cpa)
        self.assertNotIn("tools:", cpa)

        run("bash", inst, "--copilot", home, env={"HOME": home})
        self.assertTrue(os.path.isfile(os.path.join(home, ".copilot/skills/apigee-proxy-builder/SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(home, ".copilot/agents/apigee-gateway-tester.agent.md")))

        gem = self.p("gemini")
        run("bash", inst, "--gemini", gem)
        self.assertTrue(os.path.isfile(os.path.join(gem, ".gemini/skills/apigee-proxy-lifecycle/SKILL.md")))

        codex = self.p("codex")
        run("bash", inst, "--codex", codex)
        self.assertTrue(os.path.isfile(os.path.join(codex, ".agents/skills/apigee-x-provisioning/SKILL.md")))

        raw = self.p("raw")
        run("bash", inst, "--target", raw)
        self.assertTrue(os.path.isfile(os.path.join(raw, "apigee-proxy-builder/SKILL.md")))
        self.assertEqual(len([d for d in os.listdir(raw) if os.path.isdir(os.path.join(raw, d))]), 5)

    def test_install_link_auto_update_and_pull_resync(self):
        import platform
        # Build an isolated bare remote + local checkout so we can test git pull + IDE target resync offline
        bare = self.p("remote.git")
        work = self.p("work")
        clone = self.p("local-checkout")
        home = self.p("home")
        state_dir = os.path.join(home, ".config/apigee-skills")
        os.makedirs(home, exist_ok=True)

        run("git", "init", "--bare", bare)
        run("git", "init", "-b", "main", work)
        run("git", "-C", work, "config", "user.name", "Test")
        run("git", "-C", work, "config", "user.email", "test@example.com")
        shutil.copy2(os.path.join(ROOT, "install.sh"), os.path.join(work, "install.sh"))
        os.makedirs(os.path.join(work, "scripts"), exist_ok=True)
        shutil.copy2(os.path.join(ROOT, "scripts/update_skills.sh"), os.path.join(work, "scripts/update_skills.sh"))
        os.makedirs(os.path.join(work, "skills/apigee-proxy-builder"), exist_ok=True)
        with open(os.path.join(work, "skills/apigee-proxy-builder/SKILL.md"), "w") as f:
            f.write("---\nname: apigee-proxy-builder\n---\nv1\n")
        os.makedirs(os.path.join(work, "rules"), exist_ok=True)
        with open(os.path.join(work, "rules/apigee_proxy_standards.md"), "w") as f:
            f.write("# v1\n")
        os.makedirs(os.path.join(work, "agents"), exist_ok=True)
        with open(os.path.join(work, "agents/apigee-architect.md"), "w") as f:
            f.write("---\nname: apigee-architect\nmainAgent: false\n---\nAgent v1\n")
        run("git", "-C", work, "add", ".")
        run("git", "-C", work, "commit", "-m", "v1")
        run("git", "-C", work, "remote", "add", "origin", bare)
        run("git", "-C", work, "push", "-u", "origin", "main")
        run("git", "clone", "-b", "main", bare, clone)

        env = {
            "HOME": home,
            "PATH": os.environ.get("PATH", ""),
            "APIGEE_SKILLS_STATE_DIR": state_dir,
            "APIGEE_SKILLS_NO_SCHEDULER_EXEC": "1",
        }
        # Install Claude Code with --link + --auto-update (skills/rules symlinked, portable agent generated)
        run("bash", os.path.join(clone, "install.sh"), "--claude", home, "--link", "--auto-update",
            "--update-hour", "8", env=env)
        skill_dst = os.path.join(home, ".claude/skills/apigee-proxy-builder")
        agent_dst = os.path.join(home, ".claude/agents/apigee-architect.md")
        self.assertTrue(os.path.islink(skill_dst))
        self.assertTrue(os.path.isfile(agent_dst))
        self.assertIn("Agent v1", open(agent_dst).read())
        self.assertNotIn("mainAgent:", open(agent_dst).read())
        if platform.system() == "Darwin":
            plist = os.path.join(home, "Library/LaunchAgents/com.apigee-skills.autoupdate.plist")
            self.assertTrue(os.path.isfile(plist))
            self.assertIn("<integer>8</integer>", open(plist).read())
        else:
            cron_file = os.path.join(state_dir, "autoupdate.cron")
            self.assertTrue(os.path.isfile(cron_file))
            self.assertIn("30 8 * * *", open(cron_file).read())

        # Push v2 to remote and verify update_skills.sh pulls + refreshes both symlinked skill and portable agent
        with open(os.path.join(work, "skills/apigee-proxy-builder/SKILL.md"), "w") as f:
            f.write("---\nname: apigee-proxy-builder\n---\nv2\n")
        with open(os.path.join(work, "agents/apigee-architect.md"), "w") as f:
            f.write("---\nname: apigee-architect\nmainAgent: false\n---\nAgent v2\n")
        run("git", "-C", work, "add", ".")
        run("git", "-C", work, "commit", "-m", "v2")
        run("git", "-C", work, "push", "origin", "main")

        run("bash", os.path.join(clone, "scripts/update_skills.sh"), "--repo", clone, env=env)
        self.assertIn("v2", open(os.path.join(skill_dst, "SKILL.md")).read())
        self.assertIn("Agent v2", open(agent_dst).read())

        # Dirty working tree must NOT be clobbered by auto-update
        with open(os.path.join(clone, "rules/apigee_proxy_standards.md"), "w") as f:
            f.write("# local edit\n")
        with open(os.path.join(work, "skills/apigee-proxy-builder/SKILL.md"), "w") as f:
            f.write("---\nname: apigee-proxy-builder\n---\nv3\n")
        run("git", "-C", work, "add", ".")
        run("git", "-C", work, "commit", "-m", "v3")
        run("git", "-C", work, "push", "origin", "main")
        r_dirty = run("bash", os.path.join(clone, "scripts/update_skills.sh"), "--repo", clone, env=env)
        self.assertIn("local modifications", r_dirty.stdout)
        self.assertIn("v2", open(os.path.join(skill_dst, "SKILL.md")).read())

        # Disable auto-update cleans up scheduler artifact
        run("bash", os.path.join(clone, "install.sh"), "--disable-auto-update", env=env)
        if platform.system() == "Darwin":
            self.assertFalse(os.path.exists(os.path.join(home, "Library/LaunchAgents/com.apigee-skills.autoupdate.plist")))
        else:
            self.assertFalse(os.path.exists(os.path.join(state_dir, "autoupdate.cron")))


class ReleaseNotesSync(Base):
    def test_sync_release_notes_and_scheduler_setup(self):
        sync = os.path.join(ROOT, "scripts/sync_release_notes.py")
        sched = os.path.join(ROOT, "scripts/setup_cloud_scheduler.sh")
        feed = self.p("feed.xml")
        with open(feed, "w") as f:
            f.write("""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>November 01, 2026</title>
    <id>tag:google.com,2016:apigee-release-notes#November_01_2026</id>
    <updated>2026-11-01T00:00:00-07:00</updated>
    <content type="html"><![CDATA[
      <h2 class="release-note-product-title">Apigee X</h2>
      <p>Released 1-18-0-apigee-8 with LLMTokenQuota and SemanticCacheLookup enhancements.</p>
      <h2 class="release-note-product-title">Apigee Edge for Private Cloud</h2>
      <p>Legacy Edge patch.</p>
    ]]></content>
  </entry>
</feed>""")
        state_file = self.p("state.json")
        with open(state_file, "w") as f:
            json.dump({"last_synced_date": "2026-10-22"}, f)
        r = py(sync, "--state-file", state_file, "--feed-url", feed, "--json", "--mark-synced")
        rep = json.loads(r.stdout)
        self.assertEqual(rep["new_entries_count"], 1)
        self.assertEqual(rep["relevant_entries_count"], 1)
        self.assertIn("apigee-ai-gateway", rep["entries"][0]["affected_skills"])
        self.assertEqual(rep["entries"][0]["versions"], ["1-18-0-apigee-8"])
        self.assertEqual(json.load(open(state_file))["last_synced_date"], "2026-11-01")

        # Second check after mark-synced sees 0 new entries
        r2 = py(sync, "--state-file", state_file, "--feed-url", feed, "--json")
        self.assertEqual(json.loads(r2.stdout)["new_entries_count"], 0)

        # Verify setup_cloud_scheduler.sh --dry-run (default daily, PR push mode, main push mode, and validation)
        dr = run("bash", sched, "--project", "my-gcp-project", "--region", "us-central1", "--dry-run")
        self.assertIn("gcloud scheduler jobs create http apigee-release-notes-sync", dr.stdout)
        self.assertIn("Asia/Kolkata", dr.stdout)
        self.assertIn("serviceAccounts/apigee-skills-sync@my-gcp-project.iam.gserviceaccount.com", dr.stdout)

        dr_pr = run("bash", sched, "--project", "my-gcp-project", "--region", "us-central1",
                    "--github-secret", "my-gh-pat", "--push-mode", "pr", "--dry-run")
        self.assertIn("secretmanager.googleapis.com", dr_pr.stdout)
        self.assertIn("roles/secretmanager.secretAccessor", dr_pr.stdout)
        self.assertIn("availableSecrets", dr_pr.stdout)
        self.assertIn("GITHUB_TOKEN", dr_pr.stdout)
        self.assertIn("/pulls", dr_pr.stdout)

        dr_main = run("bash", sched, "--project", "my-gcp-project", "--region", "us-central1",
                      "--github-secret", "my-gh-pat", "--push-mode", "main", "--dry-run")
        self.assertIn("push origin HEAD:main", dr_main.stdout)

        run("bash", sched, "--project", "my-gcp-project", "--push-mode", "main", "--dry-run", ok=False)


class PlainEnglishAdvisor(Base):
    def test_describe_and_recommended_scaffolds_validate(self):
        cases = [
            ("api", ["--describe", "React web app calling our Cloud Run orders service with caching", "--oas", SPEC]),
            ("ai", ["--describe", "Team using Claude Code and Copilot with safety checks, cost tracking and smart auto-route", "--project", "p"]),
            ("mcp", ["--describe", "Expose our Cloud Run MCP tool server to agents with refund limits"]),
            ("shared-flow", ["--describe", "Reusable security shared rule across all APIs"]),
        ]
        for expected_kind, flags in cases:
            out = self.p(f"adv-{expected_kind}")
            r_txt = py(RECOMMEND, *flags, "--out", out)
            self.assertIn("What it does:", r_txt.stdout)
            self.assertIn("Plain-English Key Terms", r_txt.stdout)
            r_json = py(RECOMMEND, *flags, "--out", out, "--json")
            plan = json.loads(r_json.stdout)
            self.assertEqual(plan["kind"], expected_kind)
            self.assertTrue(plan["recommended"])
            self.assertTrue(plan["glossary"])
            # Execute the exact scaffold command recommended by the advisor and strictly validate the bundle
            py(*plan["scaffold_cmd"][1:])
            self.validate(out)

    def test_wizard_defaults(self):
        r = py(RECOMMEND, "wizard", "--json", stdin="\n" * 10)
        # Strip interactive prompt prefix before JSON object
        idx = r.stdout.index("{")
        plan = json.loads(r.stdout[idx:])
        self.assertEqual(plan["kind"], "api")
        self.assertTrue(any("Cloud Run" in item["capability"] for item in plan["recommended"]))


if __name__ == "__main__":
    unittest.main(verbosity=2, warnings="ignore")
