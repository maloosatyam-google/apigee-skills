#!/usr/bin/env python3
"""Standalone Apigee X bundle validator for API proxies AND shared flows (stdlib only).

Usage:
  python3 validate_bundle.py <proxy-or-sharedflow-dir | apiproxy/ | sharedflowbundle/ | bundle.zip | product.json> [--product FILE] [--strict] [--json]

Checks:
  * every XML file is well-formed; policy `name` attribute matches its file name
  * root manifest exists; <Policies>/<Resources>/<ProxyEndpoints>/<TargetEndpoints>/<SharedFlows> match files
  * every <Step><Name> refers to an existing policy; every policy is attached somewhere
  * every RouteRule <TargetEndpoint> exists; duplicate BasePaths across ProxyEndpoints
  * jsc:// / oas:// / py:// / xsl:// / java:// / properties:// resources referenced by policies exist
  * security hygiene:
      - (API proxies) no authentication policy attached anywhere -> warning
      - literal secrets in policies / JS (Google API keys, bearer tokens, private keys, password values)
      - KVM <InitialEntries> with literal values -> warning (seed KVMs out of band)
  * best practices:
      - bundle size <= 15 MB, default RouteRule unique and last, unused resources, httpClient in JS,
        PythonScript, ResponseCache SkipCachePopulation & CacheResource, ServiceCallout URL protocol
      - one conditional <Flow> per distinct route/endpoint (warns when a single <Flow> collapses multiple
        distinct proxy.pathsuffix routes via `or`, JavaRegex alternation, or path-branching Step conditions)
  * AI/MCP-policy & API product sanity:
      - conditions containing escaped quotes `\"` inside string/JavaRegex literals -> error (Apigee X
        rejects them at deploy time with `expressions.parser.RegexRequired`)
      - LLMTokenQuota / Quota pairs that share <SharedName> agree on Identifier, LLMModelSource,
        Allow/Interval/TimeUnit, and include exactly one EnforceOnly and one CountOnly/Weight side
      - LLMTokenQuota CountOnly policies have <LLMTokenUsageSource>
      - SanitizeUserPrompt / SanitizeModelResponse have <ModelArmor><TemplateName>
      - SemanticCacheLookup has Embeddings + SimilaritySearch; Populate has SimilaritySearch
      - DataCapture `default` attributes are not message templates ("{...}" is recorded literally)
      - conditions reference parsepayload.<name>.* only for an existing ParsePayload policy
      - Quota/LLMTokenQuota with continueOnError="true" + EnforceOnly need a Step condition that checks
        ratelimit.<name>.failed / exceed.count (otherwise the limit is never enforced)
      - SSE / <EventFlow> sanity: content-type="text/event-stream", <= 4 policies in <Response> only,
        7-policy allowlist (DataCapture/Javascript/LLMTokenQuota/MessageLogging/PublishMessage/RaiseFault/
        SanitizeModelResponse), response.streaming.enabled=true on TargetEndpoint, response.event.current.data
        sources (not response.content) for LLMTokenQuota / SanitizeModelResponse in <EventFlow>, per-chunk
        reset of flow.stream_done="false" in EventFlow JS, and streaming guards on PostFlow DataCapture
      - API product JSON (api_product*.json / products/*.json / --product): single-entity llmOperations per
        operationConfig, matching apiSource sets when operationGroup and llmOperationGroup coexist, and warning
        on over-broad recursive wildcard `/**` resources (use explicit named paths; `/*` only for dynamic IDs)
Exit code 0 = no errors (warnings allowed unless --strict).
"""
import json
import os
import re
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

ERRORS, WARNINGS = [], []
AUTH_TAGS = {"VerifyAPIKey", "OAuthV2", "VerifyJWT", "VerifyJWS", "VerifyIAM",
             "SAMLAssertion", "ValidateSAMLAssertion", "BasicAuthentication", "HMAC", "AccessControl"}
EVENTFLOW_ALLOWED_TAGS = {
    "DataCapture", "Javascript", "LLMTokenQuota", "MessageLogging",
    "PublishMessage", "RaiseFault", "SanitizeModelResponse",
}
SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z_\-]{35}"), "Google API key"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-]{20,}"), "Google OAuth access token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |)PRIVATE KEY-----"), "private key"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9_\-\.=]{24,}"), "literal bearer token"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}"), "API secret key"),
    (re.compile(r"<(Password|ClientSecret|Secret)>\s*[^{<\s][^<]*</\1>", re.I), "literal password/secret element"),
]


def err(msg):
    ERRORS.append(msg)


def warn(msg):
    WARNINGS.append(msg)


_PARSED = {}


def parse(path):
    """Parse once; report each malformed file a single time."""
    if path not in _PARSED:
        try:
            _PARSED[path] = ET.parse(path).getroot()
        except ET.ParseError as e:
            err(f"XML parse error in {path}: {e}")
            _PARSED[path] = None
    return _PARSED[path]


def text(el, tag):
    if el is None:
        return None
    found = el.find(tag)
    return found.text.strip() if found is not None and found.text else None


def locate_bundle(arg):
    """Return (root_dir, kind) where kind is 'apiproxy' or 'sharedflowbundle'."""
    if arg.endswith(".zip"):
        tmp = tempfile.mkdtemp(prefix="bundle-")
        with zipfile.ZipFile(arg) as z:
            z.extractall(tmp)
        arg = tmp
    base = os.path.basename(os.path.normpath(arg))
    if base in ("apiproxy", "sharedflowbundle"):
        return arg, base
    for kind in ("apiproxy", "sharedflowbundle"):
        cand = os.path.join(arg, kind)
        if os.path.isdir(cand):
            return cand, kind
    sys.exit(f"Cannot find apiproxy/ or sharedflowbundle/ under {arg}")


def main():
    raw_argv = sys.argv[1:]
    strict, as_json = False, False
    extra_products, args = [], []
    i = 0
    while i < len(raw_argv):
        a = raw_argv[i]
        if a == "--strict":
            strict = True
        elif a == "--json":
            as_json = True
        elif a == "--product" and i + 1 < len(raw_argv):
            i += 1
            extra_products.append(raw_argv[i])
        elif not a.startswith("--"):
            args.append(a)
        i += 1
    if not args and not extra_products:
        sys.exit(__doc__)
    if not args or (args[0].endswith(".json") and os.path.isfile(args[0])):
        for pf in args + extra_products:
            validate_product_file(pf)
        return report(strict, as_json)
    root_dir, kind = locate_bundle(args[0])

    # ---- well-formedness of every XML
    for d, _, files in os.walk(root_dir):
        for f in files:
            if f.endswith(".xml"):
                parse(os.path.join(d, f))

    manifests = [f for f in os.listdir(root_dir) if f.endswith(".xml")]
    if len(manifests) != 1:
        err(f"expected exactly one root manifest XML in {kind}/, found {manifests}")
        return report(strict, as_json)
    manifest = parse(os.path.join(root_dir, manifests[0]))
    expected_root = "APIProxy" if kind == "apiproxy" else "SharedFlowBundle"
    if manifest is not None and manifest.tag != expected_root:
        err(f"root manifest {manifests[0]} has <{manifest.tag}>, expected <{expected_root}>")

    pol_dir = os.path.join(root_dir, "policies")
    policies = {}
    if os.path.isdir(pol_dir):
        for f in sorted(os.listdir(pol_dir)):
            if f.endswith(".xml"):
                el = parse(os.path.join(pol_dir, f))
                if el is not None:
                    name = el.get("name")
                    if name != f[:-4]:
                        err(f"policies/{f}: name attribute '{name}' does not match file name")
                    policies[name] = el

    # ---- manifest lists (optional in Apigee, but if present they must agree)
    res_dir = os.path.join(root_dir, "resources")
    proxy_op_mode = None
    proxy_default_fmt = None
    if manifest is not None:
        pom_el = manifest.find("ProxyOperationMode")
        if pom_el is not None:
            proxy_op_mode = (pom_el.text or "").strip()
            proxy_default_fmt = (pom_el.get("defaultFormat") or "").strip()
            valid_modes = {"LLM", "MCP"}
            valid_fmts = {
                "OPENAI_CHAT_COMPLETIONS",
                "GEMINI_GENERATE_CONTENT",
                "GEMINI_CHAT_COMPLETIONS",
                "ANTHROPIC_MESSAGES",
            }
            if proxy_op_mode not in valid_modes:
                err(f"manifest <ProxyOperationMode> has unsupported value '{proxy_op_mode}' "
                    f"(Apigee rejects import with HTTP 400; allowed: {', '.join(sorted(valid_modes))})")
            if proxy_default_fmt:
                if proxy_op_mode != "LLM":
                    err(f"manifest <ProxyOperationMode> defaultFormat='{proxy_default_fmt}' is only supported for LLM mode")
                elif proxy_default_fmt not in valid_fmts:
                    err(f"manifest <ProxyOperationMode> has unsupported defaultFormat '{proxy_default_fmt}' "
                        f"(allowed: {', '.join(sorted(valid_fmts))})")
        listed = [p.text.strip() for p in manifest.findall("./Policies/Policy") if p.text]
        if listed:
            for p in set(listed) - set(policies):
                err(f"manifest lists policy '{p}' with no policies/{p}.xml")
            for p in set(policies) - set(listed):
                warn(f"policy '{p}' exists but is not listed in the manifest <Policies>")
        listed_res = [r.text.strip() for r in manifest.findall("./Resources/Resource") if r.text]
        for r in listed_res:
            m = re.match(r"(\w+)://(.+)", r)
            if m and not os.path.isfile(os.path.join(res_dir, m.group(1), m.group(2))):
                err(f"manifest lists resource '{r}' but resources/{m.group(1)}/{m.group(2)} is missing")
        if listed_res and os.path.isdir(res_dir):
            for sub in os.listdir(res_dir):
                sd = os.path.join(res_dir, sub)
                if os.path.isdir(sd):
                    for f in os.listdir(sd):
                        if not f.startswith(".") and f"{sub}://{f}" not in listed_res:
                            warn(f"resources/{sub}/{f} is not listed in the manifest <Resources>")

    # ---- endpoints / shared flows
    endpoints = []
    targets = set()
    subdirs = ("proxies", "targets") if kind == "apiproxy" else ("sharedflows",)
    for sub in subdirs:
        d = os.path.join(root_dir, sub)
        if not os.path.isdir(d):
            if sub in ("proxies", "sharedflows"):
                err(f"missing {sub}/ directory")
            continue
        for f in sorted(os.listdir(d)):
            if f.endswith(".xml"):
                el = parse(os.path.join(d, f))
                if el is not None:
                    endpoints.append((f"{sub}/{f}", el))
                    if sub == "targets":
                        targets.add(el.get("name"))

    attached = set()
    all_conditions = []
    basepaths = {}
    for label, ep in endpoints:
        for step in ep.iter("Step"):
            n = text(step, "Name")
            if n:
                attached.add(n)
                if n not in policies:
                    err(f"{label}: Step references missing policy '{n}'")
            c = text(step, "Condition")
            if c:
                all_conditions.append((label, n, c))
        for c in ep.iter("Condition"):
            if c.text:
                all_conditions.append((label, None, c.text))
        for rr in ep.iter("RouteRule"):
            t = text(rr, "TargetEndpoint")
            if t and t not in targets:
                err(f"{label}: RouteRule '{rr.get('name')}' targets missing TargetEndpoint '{t}'")
        bp = text(ep.find("HTTPProxyConnection"), "BasePath") if ep.tag == "ProxyEndpoint" else None
        if bp:
            if bp in basepaths:
                err(f"{label}: BasePath '{bp}' duplicates {basepaths[bp]}")
            basepaths[bp] = label
        if ep.tag == "ProxyEndpoint" and ep.find("RouteRule") is None:
            warn(f"{label}: ProxyEndpoint has no RouteRule (requests will never reach a target)")
    for p in set(policies) - attached:
        warn(f"policy '{p}' is not attached to any Step")

    # ---- resources referenced by policies
    for name, el in policies.items():
        blob = ET.tostring(el, encoding="unicode")
        for scheme, ref in re.findall(r"\b(jsc|oas|py|xsl|java|properties)://([^<\s\"]+)", blob):
            if not os.path.isfile(os.path.join(res_dir, scheme, ref)):
                err(f"policy '{name}' references {scheme}://{ref} but resources/{scheme}/{ref} is missing")

    security_checks(root_dir, kind, policies, attached, endpoints=endpoints)
    best_practice_checks(root_dir, policies, endpoints)
    ai_checks(policies, all_conditions, proxy_op_mode=proxy_op_mode,
              proxy_default_fmt=proxy_default_fmt, endpoints=endpoints)
    sse_checks(root_dir, policies, endpoints)
    product_checks(args[0], root_dir, extra_products)
    return report(strict, as_json)


VERSION_PREFIX_RE = re.compile(r"^/?v\d+(?:(?:alpha|beta)\d*)?$", re.I)
STREAM_ACTION_PAIR = {"generatecontent", "streamgeneratecontent", "rawpredict", "streamrawpredict"}
PATH_MATCH_RE = re.compile(
    r"(\bnot\s+|!\s*)?\bproxy\.pathsuffix\s+"
    r"(==|=(?!=)|MatchesPath|~/|Matches|~(?!~)|StartsWith|=\||JavaRegex|~~|EqualsCaseInsensitive|Equals)\s+"
    r'"([^"]+)"',
    re.I,
)


def _strip_negated_clauses(cond):
    """Remove negated parenthesized groups like !(...) or not (...) so exclusion guards aren't treated as route matches."""
    out = []
    i, n = 0, len(cond)
    while i < n:
        m = re.match(r"(?:!|\bnot\b)\s*\(", cond[i:], re.I)
        if m:
            j = i + m.end()
            depth = 1
            while j < n and depth > 0:
                if cond[j] == "(":
                    depth += 1
                elif cond[j] == ")":
                    depth -= 1
                j += 1
            i = j
        else:
            out.append(cond[i])
            i += 1
    return "".join(out)


def _norm_route_path(p):
    """Strip an optional leading API version prefix (/v1, /v1beta, /v2) so /v1/models and /models count as one route."""
    s = re.sub(r"^/v\d+(?:(?:alpha|beta)\d*)?(?=/|$)", "", p.strip(), flags=re.I)
    return s or "/"


def _split_top_level_pipes(pattern):
    parts, cur, depth, esc = [], [], 0, False
    for ch in pattern:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            cur.append(ch)
            esc = True
        elif ch == "(":
            depth += 1
            cur.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "|" and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _regex_multi_routes(pattern):
    """Return non-version-prefix alternation branches inside a path regex, e.g. ^/(low|medium|high)$."""
    top = [p.strip() for p in _split_top_level_pipes(pattern) if p.strip()]
    if len(top) >= 2 and not all(VERSION_PREFIX_RE.match(p.strip("^$")) for p in top):
        return top
    for grp in re.findall(r"\((?:\?:)?([^()]+)\)", pattern):
        if "|" not in grp:
            continue
        parts = [p.strip() for p in grp.split("|") if p.strip()]
        if len(parts) < 2:
            continue
        if all(VERSION_PREFIX_RE.match(p) for p in parts):
            continue
        if all(p.lstrip(":").lower() in STREAM_ACTION_PAIR for p in parts):
            continue
        return parts
    return None


def _positive_pathsuffix_matches(cond):
    stripped = _strip_negated_clauses(cond or "")
    return [(op.lower(), val) for neg, op, val in PATH_MATCH_RE.findall(stripped) if not neg]


def best_practice_checks(root_dir, policies, endpoints):
    """Checks from the official 'Best practices for API proxy design and development' page."""
    # Bundle size limit: 15 MB (compressed bundle)
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for d, _, files in os.walk(root_dir):
            for f in files:
                z.write(os.path.join(d, f), os.path.relpath(os.path.join(d, f), root_dir))
    size_mb = len(buf.getvalue()) / (1024 * 1024)
    if size_mb > 15:
        err(f"bundle is {size_mb:.1f} MB zipped - Apigee rejects bundles over 15 MB")

    # RouteRules: with several, exactly one unconditioned default and it must be last
    # Conditional Flows: one <Flow> per distinct route/endpoint (do not combine multiple routes into one <Flow>)
    for label, ep in endpoints:
        rrs = ep.findall("RouteRule")
        if len(rrs) > 1:
            defaults = [i for i, rr in enumerate(rrs) if not text(rr, "Condition")]
            if len(defaults) != 1:
                err(f"{label}: {len(rrs)} RouteRules need exactly one default (no <Condition>), found {len(defaults)}")
            elif defaults[0] != len(rrs) - 1:
                err(f"{label}: default RouteRule '{rrs[defaults[0]].get('name')}' must be last "
                    f"(RouteRules are evaluated top-down; later rules are unreachable)")
        for flow in ep.findall("./Flows/Flow"):
            fname = flow.get("name") or "(unnamed)"
            fcond = text(flow, "Condition") or ""
            matches = _positive_pathsuffix_matches(fcond)
            distinct = {_norm_route_path(val) for _, val in matches}
            flagged = False
            if len(distinct) > 1:
                warn(f"{label}: Flow '{fname}' combines multiple distinct paths ({', '.join(sorted(distinct))}) "
                     f"in one <Flow> - create a separate conditional <Flow> for each route/endpoint")
                flagged = True
            else:
                for op, val in matches:
                    if op in ("javaregex", "~~"):
                        branches = _regex_multi_routes(val)
                        if branches:
                            warn(f"{label}: Flow '{fname}' matches multiple routes via regex alternation "
                                 f"({', '.join(branches)}) in one <Flow> - create a separate conditional <Flow> "
                                 f"for each route/endpoint")
                            flagged = True
                            break
            if not flagged:
                step_paths = set()
                for st in flow.iter("Step"):
                    scond = text(st, "Condition") or ""
                    for _, val in _positive_pathsuffix_matches(scond):
                        step_paths.add(_norm_route_path(val))
                if len(step_paths) > 1:
                    warn(f"{label}: Flow '{fname}' branches across multiple paths ({', '.join(sorted(step_paths))}) "
                         f"in Step conditions - create a separate conditional <Flow> for each route/endpoint")

    # Resource files nobody references (slow import/deploy)
    res_dir = os.path.join(root_dir, "resources")
    blob = " ".join(ET.tostring(el, encoding="unicode") for el in policies.values())
    if os.path.isdir(res_dir):
        for sub in os.listdir(res_dir):
            sd = os.path.join(res_dir, sub)
            if not os.path.isdir(sd):
                continue
            for f in os.listdir(sd):
                if not f.startswith(".") and f"{sub}://{f}" not in blob:
                    warn(f"resources/{sub}/{f} is not referenced by any policy - remove unused resources")
            if sub == "jsc":
                for f in os.listdir(sd):
                    p = os.path.join(sd, f)
                    if os.path.isfile(p) and "httpClient" in open(p, encoding="utf-8", errors="ignore").read():
                        warn(f"resources/jsc/{f} makes HTTP calls (httpClient) - use a ServiceCallout policy instead")

    by_type = {}
    for n, el in policies.items():
        by_type.setdefault(el.tag, []).append((n, el))
    for n, el in by_type.get("Script", []):   # PythonScript policies are <Script> with a py:// resource
        if "py://" in (text(el, "ResourceURL") or ""):
            warn(f"'{n}' is a PythonScript policy - prefer JavaScript (Python is interpreted and slower)")

    caches = by_type.get("ResponseCache", [])
    for n, el in caches:
        skip = text(el, "SkipCachePopulation") or ""
        if "response.status.code" not in skip or "request.verb" not in skip:
            warn(f"ResponseCache '{n}': <SkipCachePopulation> should skip non-200 and non-GET responses, e.g. "
                 f"response.status.code != 200 or request.verb != \"GET\"")
    if len(caches) > 1:
        resources = [text(el, "CacheResource") for _, el in caches]
        if len(set(resources)) != len(resources):
            warn("several ResponseCache policies share a <CacheResource> (or have none) - give each its own")

    for n, el in by_type.get("ServiceCallout", []):
        url = text(el, "./HTTPTargetConnection/URL") or ""
        if url.startswith("{"):
            err(f"ServiceCallout '{n}': the URL protocol cannot come from a variable ({url}) - use https://{{host}}{{path}}")


def security_checks(root_dir, kind, policies, attached, endpoints=None):
    if kind == "apiproxy":
        auth = [
            n for n, el in policies.items()
            if n in attached and (
                el.tag in AUTH_TAGS
                or (el.tag == "AuthMediation" and el.find("Ingress") is not None)
            )
        ]
        if not auth:
            warn("no authentication policy (VerifyAPIKey/OAuthV2/VerifyJWT/VerifyIAM/AuthMediation/...) is attached - "
                 "the proxy is open to anyone (fine only for intentionally public APIs)")

    # AuthMediation policy structural & placement checks
    ep_attachments = {}
    for label, ep in (endpoints or []):
        for st in ep.iter("Step"):
            sname = text(st, "Name")
            if sname:
                ep_attachments.setdefault(sname, set()).add(ep.tag)
    for n, el in policies.items():
        if el.tag != "AuthMediation":
            continue
        if el.get("version") is not None:
            err(f"AuthMediation '{n}' sets unsupported 'version' attribute (rejected at deployment)")
        for bad_child in ("Description", "Properties", "FaultRules"):
            if el.find(bad_child) is not None:
                err(f"AuthMediation '{n}' uses unsupported <{bad_child}> element (rejected at deployment)")
        ingresses = el.findall("Ingress")
        egresses = el.findall("Egress")
        prms = el.findall("ProtectedResourceMetadata")
        if ingresses and egresses:
            err(f"AuthMediation '{n}' cannot define both <Ingress> and <Egress> - use separate policies")
        elif not ingresses and not egresses:
            err(f"AuthMediation '{n}' must define either 1-10 <Ingress> rules or 1 <Egress> element")
        if len(ingresses) > 10:
            err(f"AuthMediation '{n}' defines {len(ingresses)} <Ingress> rules (maximum is 10)")
        if len(egresses) > 1:
            err(f"AuthMediation '{n}' defines {len(egresses)} <Egress> elements (maximum is 1)")
        if len(prms) > 1:
            err(f"AuthMediation '{n}' defines {len(prms)} <ProtectedResourceMetadata> elements (maximum is 1)")
        if prms and egresses and not ingresses:
            err(f"AuthMediation '{n}' <ProtectedResourceMetadata> is only valid on Ingress policies, not Egress")
        seen_unconditional = False
        seen_rnames = set()
        for idx, ing in enumerate(ingresses, 1):
            rname = (ing.get("name") or "").strip()
            if rname:
                if rname in seen_rnames:
                    err(f"AuthMediation '{n}' has duplicate <Ingress> name '{rname}'")
                seen_rnames.add(rname)
            if not text(ing, "AuthProvider"):
                err(f"AuthMediation '{n}' <Ingress> rule #{idx} is missing required <AuthProvider>")
            cond = text(ing, "Condition")
            if seen_unconditional:
                err(f"AuthMediation '{n}' <Ingress> rule #{idx} appears after an unconditional catch-all rule "
                    f"(unreachable; rejected at deployment)")
            elif not cond:
                seen_unconditional = True
        if ingresses and not seen_unconditional:
            warn(f"AuthMediation '{n}' has no unconditional catch-all <Ingress> rule - unmatched requests "
                 f"pass through unverified without setting identity.*")
        for eg in egresses:
            if not text(eg, "AuthProvider"):
                err(f"AuthMediation '{n}' <Egress> is missing required <AuthProvider>")
        attached_eps = ep_attachments.get(n, set())
        if ingresses and not egresses and "TargetEndpoint" in attached_eps:
            err(f"AuthMediation '{n}' (<Ingress>) is attached to a TargetEndpoint - attach to ProxyEndpoint Request flow")
        if egresses and not ingresses and "ProxyEndpoint" in attached_eps:
            err(f"AuthMediation '{n}' (<Egress>) is attached to a ProxyEndpoint - attach to TargetEndpoint Request flow")
    for d, _, files in os.walk(root_dir):
        for f in files:
            if not f.endswith((".xml", ".js", ".py", ".properties", ".json")):
                continue
            path = os.path.join(d, f)
            try:
                content = open(path, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            rel = os.path.relpath(path, root_dir)
            for rx, label in SECRET_PATTERNS:
                if rx.search(content):
                    err(f"{rel}: looks like a hardcoded {label} - move it to an encrypted KVM or Secret Manager")
    for n, el in policies.items():
        if el.tag == "KeyValueMapOperations":
            ie = el.find("InitialEntries")
            if ie is not None and len(list(ie)):
                warn(f"KVM policy '{n}' seeds <InitialEntries> from the bundle - seed KVMs out of band instead")

    # Transport security for TargetEndpoints and ServiceCallouts (backend TLS / mTLS)
    internal = re.compile(r"^http://(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|[^/]*\.(internal|local|svc|cluster\.local)\b)")
    for d, _, files in os.walk(root_dir):
        for f in files:
            if not f.endswith(".xml") or os.path.basename(d) not in ("targets", "policies"):
                continue
            el = parse(os.path.join(d, f))
            if el is None:
                continue
            rel = os.path.relpath(os.path.join(d, f), root_dir)
            for conn in el.iter("HTTPTargetConnection"):
                url = text(conn, "URL") or ""
                if url.startswith("http://") and not internal.match(url):
                    warn(f"{rel}: backend URL {url} is plaintext HTTP - use HTTPS (and mTLS for sensitive backends)")
                ssl = conn.find("SSLInfo")
                if ssl is None:
                    continue
                if (text(ssl, "IgnoreValidationErrors") or "").lower() == "true":
                    warn(f"{rel}: SSLInfo IgnoreValidationErrors=true disables backend certificate validation")
                if (text(ssl, "ClientAuthEnabled") or "").lower() == "true" and not (text(ssl, "KeyStore") and text(ssl, "KeyAlias")):
                    err(f"{rel}: SSLInfo ClientAuthEnabled=true (mTLS) needs <KeyStore> and <KeyAlias>")


def ai_checks(policies, conditions, proxy_op_mode=None, proxy_default_fmt=None, endpoints=None):
    by_type = {}
    for n, el in policies.items():
        by_type.setdefault(el.tag, []).append((n, el))

    # Shared-counter pairs (Quota + LLMTokenQuota)
    groups = {}
    for tag in ("Quota", "LLMTokenQuota"):
        for n, el in by_type.get(tag, []):
            sn = text(el, "SharedName")
            if sn:
                groups.setdefault((tag, sn), []).append((n, el))
    for (tag, sn), members in groups.items():
        if len(members) < 2:
            continue

        def sig(el):
            allow = el.find("Allow")
            return (
                (el.find("Identifier").get("ref") if el.find("Identifier") is not None else None),
                text(el, "LLMModelSource"),
                (allow.get("countRef"), allow.get("count")) if allow is not None else None,
                (el.find("Interval").get("ref") if el.find("Interval") is not None else None),
                (el.find("TimeUnit").get("ref") if el.find("TimeUnit") is not None else None),
                el.get("type"),
            )
        sigs = {n: sig(el) for n, el in members}
        if len(set(sigs.values())) > 1:
            err(f"{tag} SharedName '{sn}': members disagree on Identifier/LLMModelSource/Allow/Interval/TimeUnit/type {sigs} "
                f"- the enforcer would read a counter nobody writes")
        enforce = [n for n, el in members if (text(el, "EnforceOnly") or "").lower() == "true"]
        count = [n for n, el in members if (text(el, "CountOnly") or "").lower() == "true" or el.find("Weight") is not None]
        if not enforce:
            warn(f"{tag} SharedName '{sn}': no EnforceOnly member")
        if not count:
            warn(f"{tag} SharedName '{sn}': no CountOnly/Weight member")
        for n, el in members:
            if (text(el, "EnforceOnly") or "").lower() != "true" and el.find("Weight") is None \
                    and (text(el, "CountOnly") or "").lower() != "true" and tag == "Quota":
                warn(f"Quota '{n}' shares '{sn}' without EnforceOnly/Weight - it silently adds weight 1 per call")

    for n, el in by_type.get("LLMTokenQuota", []):
        if (text(el, "CountOnly") or "").lower() == "true" and text(el, "LLMTokenUsageSource") is None:
            warn(f"LLMTokenQuota '{n}' is CountOnly without <LLMTokenUsageSource> (default is Gemini usageMetadata)")

    # Swallowed enforcers need an explicit RaiseFault
    cond_blob = " ".join(c for _, _, c in conditions)
    for tag in ("Quota", "LLMTokenQuota"):
        for n, el in by_type.get(tag, []):
            if el.get("continueOnError") == "true" and (text(el, "EnforceOnly") or "").lower() == "true":
                if f"ratelimit.{n}." not in cond_blob:
                    err(f"{tag} '{n}' is EnforceOnly with continueOnError=true but no Step condition checks "
                        f"ratelimit.{n}.failed/exceed.count - the limit is never enforced")

    for tag in ("SanitizeUserPrompt", "SanitizeModelResponse"):
        for n, el in by_type.get(tag, []):
            if el.find("./ModelArmor/TemplateName") is None:
                err(f"{tag} '{n}' missing <ModelArmor><TemplateName>")
            if el.find("Source") is not None:
                err(f"{tag} '{n}' has <Source> - not a valid element (use UserPromptSource / LLMResponseSource)")
            if tag == "SanitizeUserPrompt" and el.find("ContinuousScan") is not None:
                err(f"SanitizeUserPrompt '{n}' has <ContinuousScan> - supported only on SanitizeModelResponse in <EventFlow>")

    valid_measures = {"DOT_PRODUCT_DISTANCE", "COSINE_DISTANCE", "SQUARED_L2_DISTANCE", "L1_DISTANCE"}
    for n, el in by_type.get("SemanticCacheLookup", []):
        if el.find("./Embeddings/VertexAI/URL") is None or el.find("./SimilaritySearch/VertexAI") is None:
            err(f"SemanticCacheLookup '{n}' needs <Embeddings><VertexAI><URL> and <SimilaritySearch><VertexAI>")
        if el.find("CacheConfig") is not None:
            err(f"SemanticCacheLookup '{n}' uses <CacheConfig> - not valid Apigee X syntax")
        dm = text(el, "./SimilaritySearch/VertexAI/DistanceMeasureType")
        if dm and dm not in valid_measures and not dm.startswith("{"):
            err(f"SemanticCacheLookup '{n}' has invalid <DistanceMeasureType> '{dm}' "
                f"(must be one of {', '.join(sorted(valid_measures))})")
    for n, el in by_type.get("SemanticCachePopulate", []):
        if el.find("./SimilaritySearch/VertexAI/URL") is None:
            err(f"SemanticCachePopulate '{n}' needs <SimilaritySearch><VertexAI><URL> (…:upsertDatapoints)")

    dc_id_re = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
    dc_host_re = re.compile(r"^https://(aiplatform\.googleapis\.com|[a-z][a-z0-9]*(-[a-z0-9]+)+-aiplatform\.googleapis\.com|aiplatform\.[a-z][a-z0-9]*(-[a-z0-9]+)+\.rep\.googleapis\.com)(/|$)")
    valid_qtypes = {"noul", "choice", "score"}
    valid_scopes = {"Exclusive", "Proxy", "Target", "Global"}
    for n, el in by_type.get("DecisionCallout", []):
        gd = el.find("GeminiDecision")
        ep_val = text(gd, "Endpoint") if gd is not None else None
        if gd is None or not ep_val:
            err(f"DecisionCallout '{n}' is missing required <GeminiDecision><Endpoint>")
        else:
            if "gemini-decision-exp" in ep_val:
                warn(f"DecisionCallout '{n}' <Endpoint> references allowlist-only 'gemini-decision-exp' - "
                     f"specify 'gemini-decision-2' explicitly during Preview")
            loc_m = re.search(r"/locations/([^/{}\s]+)", ep_val)
            if loc_m:
                loc = loc_m.group(1)
                if loc != "global" and not re.match(r"^[a-z][a-z0-9]*(-[a-z0-9]+)+$", loc):
                    err(f"DecisionCallout '{n}' <Endpoint> uses unsupported multi-region location '{loc}' "
                        f"(use literal 'locations/global' during Preview; non-global locations must be hyphenated)")
            if ep_val.startswith("https://") and "{" not in ep_val.split("/", 3)[2] and not dc_host_re.match(ep_val):
                err(f"DecisionCallout '{n}' <Endpoint> targets disallowed host '{ep_val}' "
                    f"(only HTTPS Gemini platform aiplatform.googleapis.com hosts are permitted)")
        surl = text(gd, "ServiceUrl") if gd is not None else None
        if surl:
            if "?" in surl or "#" in surl:
                err(f"DecisionCallout '{n}' <ServiceUrl> cannot contain query strings (?) or fragments (#)")
            if "{" not in surl and not dc_host_re.match(surl):
                err(f"DecisionCallout '{n}' <ServiceUrl> targets disallowed host '{surl}'")

        inputs = el.findall("DecisionInputSource")
        if len(inputs) > 8:
            err(f"DecisionCallout '{n}' configures {len(inputs)} <DecisionInputSource> elements (maximum is 8)")
        if inputs:
            has_named = any(inp.get("name") is not None for inp in inputs)
            if len(inputs) > 1 or has_named:
                seen_in = set()
                for inp in inputs:
                    iname = (inp.get("name") or "").strip()
                    if not iname or not dc_id_re.match(iname):
                        err(f"DecisionCallout '{n}' <DecisionInputSource> name '{iname}' must match [A-Za-z0-9_-]{{1,64}}")
                    elif iname in seen_in:
                        err(f"DecisionCallout '{n}' has duplicate <DecisionInputSource> name '{iname}'")
                    seen_in.add(iname)
                    if not (inp.text or "").strip():
                        err(f"DecisionCallout '{n}' named <DecisionInputSource name='{iname}'> has an empty template")

        def check_min_conf(val, ctx_label):
            if val is None or val.startswith("{"):
                return
            try:
                f = float(val)
                if not (0.0 <= f <= 1.0):
                    raise ValueError
                if f == 1.0:
                    warn(f"DecisionCallout '{n}' {ctx_label} <MinimumConfidence> is 1.0 - "
                         f"set strictly < 1.0 so high-confidence predictions are not marked undecided")
            except ValueError:
                err(f"DecisionCallout '{n}' {ctx_label} <MinimumConfidence> '{val}' must be a decimal in [0.0, 1.0]")

        check_min_conf(text(el, "MinimumConfidence"), "policy")
        on_und = text(el, "OnUndecided")
        if on_und and on_und not in ("Continue", "Fault"):
            err(f"DecisionCallout '{n}' <OnUndecided> '{on_und}' is invalid (must be 'Continue' or 'Fault')")

        exp_el = el.find("ExpirySettings")
        if exp_el is not None:
            tis_el = exp_el.find("TimeoutInSeconds")
            if tis_el is not None:
                tis_txt = (tis_el.text or "").strip()
                if "{" in tis_txt:
                    err(f"DecisionCallout '{n}' <TimeoutInSeconds> cannot use {{variable}} template syntax - use ref=\"...\"")
                elif tis_txt:
                    try:
                        ti = int(tis_txt)
                        if not (0 <= ti <= 2592000):
                            raise ValueError
                    except ValueError:
                        err(f"DecisionCallout '{n}' <TimeoutInSeconds> '{tis_txt}' must be an integer between 0 and 2592000")
        cscope = text(el, "CacheScope")
        if cscope and cscope not in valid_scopes:
            err(f"DecisionCallout '{n}' <CacheScope> '{cscope}' is invalid (allowed: {', '.join(sorted(valid_scopes))})")

        qs_el = el.find("Questions")
        q_list = qs_el.findall("Question") if qs_el is not None else []
        if not q_list:
            err(f"DecisionCallout '{n}' is missing required <Questions> with at least 1 <Question>")
        elif len(q_list) > 100:
            err(f"DecisionCallout '{n}' defines {len(q_list)} <Question> elements (maximum is 100)")
        seen_qids = set()
        for q in q_list:
            qid = (q.get("id") or "").strip()
            qtype = (q.get("type") or "").strip()
            if not qid or not dc_id_re.match(qid):
                err(f"DecisionCallout '{n}' <Question> id '{qid}' must match [A-Za-z0-9_-]{{1,64}}")
            elif qid in seen_qids:
                err(f"DecisionCallout '{n}' has duplicate <Question> id '{qid}'")
            seen_qids.add(qid)
            if qtype not in valid_qtypes:
                err(f"DecisionCallout '{n}' <Question id='{qid}'> has invalid type '{qtype}' (allowed: choice, noul, score)")
            if not text(q, "Instructions"):
                err(f"DecisionCallout '{n}' <Question id='{qid}'> is missing required <Instructions>")
            check_min_conf(text(q, "MinimumConfidence"), f"question '{qid}'")
            opts_el = q.find("Options")
            crit_el = q.find("Criteria")
            if qtype == "noul":
                if opts_el is not None or (crit_el is not None and crit_el.find("Level") is not None):
                    err(f"DecisionCallout '{n}' noul question '{qid}' cannot define <Options> or <Level>")
            elif qtype == "choice":
                if crit_el is not None:
                    err(f"DecisionCallout '{n}' choice question '{qid}' cannot define <Criteria>")
                opts = opts_el.findall("Option") if opts_el is not None else []
                if not (2 <= len(opts) <= 255):
                    err(f"DecisionCallout '{n}' choice question '{qid}' requires 2 to 255 <Option> elements (found {len(opts)})")
                seen_oids = set()
                for opt in opts:
                    oid = (opt.get("id") or "").strip()
                    if not oid or "," in oid or len(oid) > 128:
                        err(f"DecisionCallout '{n}' choice question '{qid}' has invalid <Option> id '{oid}'")
                    elif oid.lower() in seen_oids:
                        err(f"DecisionCallout '{n}' choice question '{qid}' has duplicate <Option> id '{oid}'")
                    seen_oids.add(oid.lower())
            elif qtype == "score":
                if opts_el is not None or (crit_el is not None and (crit_el.find("True") is not None or crit_el.find("False") is not None)):
                    err(f"DecisionCallout '{n}' score question '{qid}' cannot define <Options>, <True>, or <False>")
                levels = crit_el.findall("Level") if crit_el is not None else []
                if not (2 <= len(levels) <= 255):
                    err(f"DecisionCallout '{n}' score question '{qid}' requires 2 to 255 <Level> elements in <Criteria> (found {len(levels)})")
                elif any(not (lv.text or "").strip() for lv in levels):
                    err(f"DecisionCallout '{n}' score question '{qid}' has an empty <Level> element")

    for tag in ("GenerateJWT", "GenerateJWS"):
        for n, el in by_type.get(tag, []):
            for hdr in el.findall("./AdditionalHeaders/Header"):
                if (hdr.get("name") or "").lower() == "b64":
                    err(f"{tag} '{n}' sets 'b64' via <AdditionalHeaders> (rejected in Apigee X 1-18-0-apigee-7+; "
                        f"use <UnencodedPayload> in GenerateJWS)")

    for n, el in by_type.get("DataCapture", []):
        for c in el.iter("Collect"):
            d = c.get("default") or ""
            if "{" in d:
                err(f"DataCapture '{n}': default=\"{d}\" is recorded literally (not a message template)")

    valid_finish_reasons = {"stop", "max_tokens", "safety", "tool_call", "other"}
    for n, el in by_type.get("AssignMessage", []):
        lr = el.find("LLMResponse")
        if lr is not None:
            if not text(lr, "Message"):
                err(f"AssignMessage '{n}' <LLMResponse> is missing required <Message> element")
            fr = text(lr, "FinishReason")
            if fr and fr not in valid_finish_reasons and not fr.startswith("{"):
                err(f"AssignMessage '{n}' <LLMResponse><FinishReason> '{fr}' is invalid "
                    f"(allowed: {', '.join(sorted(valid_finish_reasons))})")
            sc = text(lr, "StatusCode")
            if sc and not sc.startswith("{"):
                try:
                    sc_int = int(sc)
                    if not (100 <= sc_int <= 599):
                        raise ValueError
                except ValueError:
                    err(f"AssignMessage '{n}' <LLMResponse><StatusCode> '{sc}' must be an HTTP status code (100-599)")
            if proxy_op_mode != "LLM":
                warn(f"AssignMessage '{n}' uses <LLMResponse>, which only takes effect when <APIProxy> declares "
                     f"<ProxyOperationMode>LLM</ProxyOperationMode>")
    for n, el in by_type.get("RaiseFault", []):
        if el.find(".//LLMResponse") is not None:
            err(f"RaiseFault '{n}' contains inline <LLMResponse> - author a named AssignMessage with <LLMResponse> "
                f"and reference it from a <FaultRule> instead")

    if endpoints:
        has_router_or_emb = any(
            ep.tag == "ProxyEndpoint" and (
                ep.find(".//Step[Name='SC-ModelRouter']") is not None
                or any(fl.get("name") in ("AutoRoutingFlow", "OpenAIAutoRoutingFlow", "EmbeddingsFlow")
                       for fl in ep.findall("./Flows/Flow"))
            )
            for _, ep in endpoints
        )
        if has_router_or_emb:
            for label, ep in endpoints:
                if ep.tag != "ProxyEndpoint":
                    continue
                for st in ep.findall("./PreFlow/Request/Step"):
                    n = text(st, "Name")
                    if n in policies and policies[n].tag == "KeyValueMapOperations":
                        blob = ET.tostring(policies[n], encoding="unicode")
                        if any(k in blob for k in ("model_rates_json", "kvm_key_model", "rate_shard_model", "rate-card")):
                            warn(f"{label}: KVM '{n}' loads model pricing in PreFlow/Request before /auto or /v1/embeddings resolves the final model - "
                                 f"move JS-PrepRateLookup + {n} to ProxyEndpoint/PostFlow/Request")

    if proxy_op_mode == "LLM" and not proxy_default_fmt and endpoints:
        known_hosts = ("api.openai.com", "aiplatform.googleapis.com", "generativelanguage.googleapis.com")
        for label, ep in endpoints:
            if ep.tag != "TargetEndpoint":
                continue
            url = text(ep, "./HTTPTargetConnection/URL") or ""
            if url and not any(h in url for h in known_hosts):
                warn(f"{label}: <ProxyOperationMode>LLM</ProxyOperationMode> without defaultFormat targets '{url}' - "
                     f"Apigee rejects deployment when a static target URL does not match a known provider; set defaultFormat")

    pp_names = {n for n, _ in by_type.get("ParsePayload", [])}
    seen_escaped = set()
    for label, step, c in conditions:
        s = c.strip()
        if '\\"' in s and (label, s) not in seen_escaped:
            seen_escaped.add((label, s))
            err(f"{label}: condition {s!r} contains escaped quote '\\\"' - Apigee X condition parser "
                f"rejects escaped quotes inside string/JavaRegex literals (expressions.parser.RegexRequired)")
        for ref in set(re.findall(r"parsepayload\.([A-Za-z0-9_-]+)\.", c)):
            if ref not in pp_names:
                err(f"{label}: condition references parsepayload.{ref}.* but no ParsePayload policy '{ref}' exists")


def sse_checks(root_dir, policies, endpoints):
    """Server-Sent Events (<EventFlow content-type='text/event-stream'>) rules from Apigee X docs."""
    in_ef, outside_ef = set(), set()
    targets_with_ef = set()
    has_any_ef = False
    for label, ep in endpoints:
        efs = ep.findall("EventFlow")
        ef_ids = {id(s) for ef in efs for s in ef.iter("Step")}
        for s in ep.iter("Step"):
            if id(s) not in ef_ids:
                n = text(s, "Name")
                if n:
                    outside_ef.add(n)
        if not efs:
            for bad_tag in ("KeepAlive", "ErrorEvent"):
                if ep.find(f".//{bad_tag}") is not None:
                    err(f"{label}: <{bad_tag}> is only valid inside <EventFlow><Response>")
            continue
        has_any_ef = True
        if ep.tag == "TargetEndpoint":
            targets_with_ef.add(ep.get("name"))
            props = {p.get("name"): (p.text or "").strip().lower()
                     for p in ep.findall("./HTTPTargetConnection/Properties/Property")}
            if props.get("response.streaming.enabled") != "true":
                warn(f"{label}: TargetEndpoint defines <EventFlow> without "
                     f"<Property name=\"response.streaming.enabled\">true</Property>")
        if len(efs) > 1:
            err(f"{label}: defines {len(efs)} <EventFlow> stanzas - Apigee executes only the last one and ignores earlier ones")
        for ef in efs:
            ct = (ef.get("content-type") or "").strip()
            if ct != "text/event-stream":
                err(f"{label}: <EventFlow> must set content-type=\"text/event-stream\" (got {ct!r})")
            req_el = ef.find("Request")
            if req_el is not None and req_el.findall("Step"):
                err(f"{label}: <EventFlow> only executes policies in <Response>, found Step(s) in <Request>")
            if req_el is not None:
                for bad_tag in ("KeepAlive", "ErrorEvent"):
                    if req_el.find(f".//{bad_tag}") is not None:
                        err(f"{label}: <{bad_tag}> is only valid inside <EventFlow><Response>, not <Request>")
            resp_el = ef.find("Response")
            if resp_el is not None:
                for ka in resp_el.findall("KeepAlive"):
                    iv = (ka.get("interval") or "").strip()
                    try:
                        if int(iv) <= 0:
                            raise ValueError
                    except ValueError:
                        err(f"{label}: <EventFlow><Response><KeepAlive> requires a positive integer interval attribute (got {iv!r})")
            ef_steps = resp_el.findall("Step") if resp_el is not None else []
            if len(ef_steps) > 4:
                err(f"{label}: <EventFlow> allows at most 4 policies in <Response>, found {len(ef_steps)}")
            seen_ltq_or_dc = []
            for st in ef_steps:
                n = text(st, "Name")
                if not n or n not in policies:
                    continue
                in_ef.add(n)
                pel = policies[n]
                if pel.tag not in EVENTFLOW_ALLOWED_TAGS:
                    err(f"{label}: policy '{n}' (<{pel.tag}>) is not allowed in <EventFlow> "
                        f"(allowed: {', '.join(sorted(EVENTFLOW_ALLOWED_TAGS))})")
                if pel.tag in ("LLMTokenQuota", "DataCapture"):
                    seen_ltq_or_dc.append(n)
                elif pel.tag == "SanitizeModelResponse" and seen_ltq_or_dc:
                    warn(f"{label}: SanitizeModelResponse '{n}' in <EventFlow> runs after {', '.join(seen_ltq_or_dc)} - "
                         f"place SanitizeModelResponse before LLMTokenQuota/DataCapture so they only process checked events")
                if pel.tag == "Javascript":
                    res_url = text(pel, "ResourceURL") or ""
                    if res_url.startswith("jsc://"):
                        js_path = os.path.join(root_dir, "resources", "jsc", res_url[6:])
                        if os.path.isfile(js_path):
                            js_src = open(js_path, encoding="utf-8", errors="ignore").read()
                            sets_true = re.search(
                                r"""setVariable\s*\(\s*['"]flow\.stream_done['"]\s*,\s*(['"]true['"]|true)\s*\)""",
                                js_src,
                            )
                            resets_false = re.search(
                                r"""setVariable\s*\(\s*['"]flow\.stream_done['"]\s*,\s*(['"]false['"]|false)\s*\)""",
                                js_src,
                            )
                            if sets_true and not resets_false:
                                warn(f"{label}: Javascript '{n}' ({res_url}) sets flow.stream_done='true' without "
                                     f"resetting flow.stream_done='false' on each SSE chunk - trailing events like "
                                     f"'data: [DONE]' will trigger downstream EventFlow policies twice")
                if pel.tag == "LLMTokenQuota":
                    usage_src = text(pel, "LLMTokenUsageSource") or ""
                    model_src = text(pel, "LLMModelSource") or ""
                    if not usage_src or "response.content" in usage_src or "response.content" in model_src:
                        err(f"{label}: LLMTokenQuota '{n}' in <EventFlow> reads response.content (empty during SSE) - "
                            f"set <LLMTokenUsageSource> to read response.event.current.data")
                    for src_label, src_val in (("LLMTokenUsageSource", usage_src), ("LLMModelSource", model_src)):
                        if re.search(r"jsonPath\s*\([^)]*response\.event\.current\.data\s*,\s*true\s*\)", src_val):
                            err(f"{label}: LLMTokenQuota '{n}' <{src_label}> uses jsonPath(..., response.event.current.data, true) - "
                                f"pass false for want-array in <EventFlow> so a single value is returned")
                if pel.tag == "SanitizeModelResponse":
                    llm_src = text(pel, "LLMResponseSource") or text(pel, "ModelResponseSource") or ""
                    if not llm_src or "response.content" in llm_src:
                        err(f"{label}: SanitizeModelResponse '{n}' in <EventFlow> must set <LLMResponseSource> "
                            f"reading response.event.current.data (response.content is empty during SSE)")

    for label, ep in endpoints:
        if ep.tag == "ProxyEndpoint":
            if ep.find("EventFlow") is not None:
                routed_ef = [text(rr, "TargetEndpoint") for rr in ep.findall("RouteRule")
                             if text(rr, "TargetEndpoint") in targets_with_ef]
                if routed_ef:
                    warn(f"{label}: ProxyEndpoint and TargetEndpoint(s) {routed_ef} both define <EventFlow> - "
                         f"Apigee executes only the TargetEndpoint EventFlow")
            if has_any_ef:
                for st in ep.findall("./PostFlow/Response/Step"):
                    n = text(st, "Name")
                    if n in policies and policies[n].tag == "DataCapture":
                        cond = text(st, "Condition") or ""
                        if not re.search(r"stream", cond, re.I):
                            warn(f"{label}: DataCapture '{n}' in PostFlow/Response lacks a streaming guard "
                                 f"(e.g. flow.is_streaming != \"true\") - on SSE streams PostFlow/Response runs "
                                 f"on 200 OK headers before token counts exist")

    for n in sorted(outside_ef - in_ef):
        if n in policies and "response.event.current." in ET.tostring(policies[n], encoding="unicode"):
            err(f"policy '{n}' references response.event.current.* outside <EventFlow> "
                f"(only populated inside <EventFlow>)")


def validate_product_dict(prod, label):
    """Validate Apigee X API product rules (18-attribute limit, llmOperations cardinality, operationGroup alignment & least-privilege paths)."""
    attrs = prod.get("attributes") or []
    if len(attrs) > 18:
        err(f"{label}: defines {len(attrs)} custom attributes - Apigee X enforces a hard limit of 18 attributes "
            f"per API product; consolidate related knobs into a single JSON attribute (e.g. finops.policy)")
    llm_cfgs = (prod.get("llmOperationGroup") or {}).get("operationConfigs") or []
    for idx, cfg in enumerate(llm_cfgs):
        ops = cfg.get("llmOperations") or []
        if len(ops) != 1:
            err(f"{label}: llmOperationGroup.operationConfigs[{idx}] has {len(ops)} llmOperations - "
                f"Apigee X requires exactly 1 entity per operationConfig "
                f"(HTTP 400 'Operations must contain exactly one entity')")
        for op in ops:
            res = (op or {}).get("resource") or ""
            if "**" in res:
                warn(f"{label}: llmOperationGroup.operationConfigs[{idx}] resource '{res}' uses recursive wildcard '**' "
                     f"(over-broad anti-pattern) - list explicit named paths instead, and use single-segment '/*' "
                     f"only for dynamic path IDs (e.g. '/orders/*')")
    og_cfgs = (prod.get("operationGroup") or {}).get("operationConfigs") or []
    for idx, cfg in enumerate(og_cfgs):
        for op in (cfg.get("operations") or []):
            res = (op or {}).get("resource") or ""
            if "**" in res:
                warn(f"{label}: operationGroup.operationConfigs[{idx}] resource '{res}' uses recursive wildcard '**' "
                     f"(over-broad anti-pattern) - list explicit named paths instead, and use single-segment '/*' "
                     f"only for dynamic path IDs (e.g. '/orders/*')")
    for res in (prod.get("apiResources") or []):
        if isinstance(res, str) and "**" in res:
            warn(f"{label}: apiResources entry '{res}' uses recursive wildcard '**' (over-broad anti-pattern) - "
                 f"list explicit named paths instead, and use single-segment '/*' only for dynamic path IDs")
    if og_cfgs and llm_cfgs:
        og_sources = {c.get("apiSource") for c in og_cfgs if c.get("apiSource")}
        llm_sources = {c.get("apiSource") for c in llm_cfgs if c.get("apiSource")}
        if og_sources != llm_sources:
            err(f"{label}: operationGroup apiSources {sorted(og_sources)} do not match "
                f"llmOperationGroup apiSources {sorted(llm_sources)} - VerifyAPIKey/LLMTokenQuota fail "
                f"at runtime with HTTP 500 InvalidAPICallAsNoApiProductMatchFound")


def validate_product_file(path):
    try:
        prod = json.loads(open(path, encoding="utf-8").read())
    except Exception as e:
        err(f"JSON parse error in {path}: {e}")
        return
    if isinstance(prod, dict):
        validate_product_dict(prod, os.path.basename(path))


def product_checks(arg, root_dir, extra_products):
    seen = set()
    candidates = list(extra_products or [])
    if arg and not arg.endswith(".zip"):
        parent = os.path.dirname(os.path.normpath(root_dir))
        if os.path.isdir(parent):
            for fn in sorted(os.listdir(parent)):
                if re.match(r"^api_product.*\.json$", fn):
                    candidates.append(os.path.join(parent, fn))
            prod_dir = os.path.join(parent, "products")
            if os.path.isdir(prod_dir):
                for fn in sorted(os.listdir(prod_dir)):
                    if fn.endswith(".json"):
                        candidates.append(os.path.join(prod_dir, fn))
    for path in candidates:
        ap = os.path.abspath(path)
        if ap not in seen and os.path.isfile(ap):
            seen.add(ap)
            validate_product_file(ap)


def report(strict=False, as_json=False):
    ok = not ERRORS and not (strict and WARNINGS)
    if as_json:
        print(json.dumps({"ok": ok, "errors": ERRORS, "warnings": WARNINGS}, indent=2))
    else:
        for w in WARNINGS:
            print(f"WARN  {w}")
        for e in ERRORS:
            print(f"ERROR {e}")
        print(f"\n{'PASS' if ok else 'FAIL'}: {len(ERRORS)} error(s), {len(WARNINGS)} warning(s)")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
