#!/usr/bin/env python3
"""Compile a canonical LLM rate_card.json into pre-resolved, O(1) Apigee X KVM shards
(rate_shards.json) and optionally hot-sync shards directly to a live Apigee X environment KVM.

Why shard instead of storing one monolithic rate-card JSON entry?
  Apigee X enforces a 10 KB max value size per KVM entry while supporting millions of entries
  with per-key in-memory L1 caching (<ExpiryTimeInSecs>300</ExpiryTimeInSecs>). Pre-flattening
  provider regional multipliers, service tiers, cache-write multipliers, and per-model region
  overrides into a self-contained ~250-byte `model__<model>` shard lets Apigee Rhino JS execute
  ONE tiny JSON.parse() on the 99% home-provider hit path (~5x faster than monolithic parsing).

Usage:
  python3 compile_rate_card.py --input ./ai-gateway-v1/rate_card.json --output ./ai-gateway-v1/rate_shards.json
  python3 compile_rate_card.py --input ./rate_card.json --sync --org $ORG --env $ENV --kvm ai-gateway-config [--prune]
"""
import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

MAX_SHARD_BYTES = 2048  # Apigee X hard KVM entry limit is 10,240 bytes; enforce <2 KB fast-parse budget
SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def sanitize_id(raw: str) -> str:
    return re.sub(r"[^a-z0-9._-]", "-", raw.strip().lower())


def compact_json(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def compile_shards(catalog: dict) -> dict:
    """Compile canonical rate_card.json (defaults + providers + models) into pre-flattened KVM shards."""
    shards = {}

    defaults = catalog.get("defaults")
    if not isinstance(defaults, dict) or "defaultModel" not in defaults:
        raise ValueError("rate_card.json must contain 'defaults.defaultModel'")

    cw5m_mult = float(defaults.get("cacheWrite5mMultiplier", 1.25))
    cw1h_mult = float(defaults.get("cacheWrite1hMultiplier", 2.0))
    default_svc_tiers = dict(defaults.get("serviceTiers") or {"standard": 1.0})

    def_model = dict(defaults["defaultModel"])
    def_model.setdefault("cachedInput", def_model["input"])
    def_model.setdefault("cacheWriteInput", round(def_model["input"] * cw5m_mult, 6))
    def_model.setdefault("cacheWrite1hInput", round(def_model["input"] * cw1h_mult, 6))
    def_model.setdefault("serviceTiers", default_svc_tiers)
    def_model.setdefault("defaultRegion", "global")
    def_model.setdefault("regionalMultiplier", 1.0)
    shards["rate__defaults"] = compact_json(def_model)

    providers = catalog.get("providers") or {}
    for prov_name, prov_cfg in sorted(providers.items()):
        shards[f"provider__{sanitize_id(prov_name)}"] = compact_json(prov_cfg)

    models = catalog.get("models") or {}
    if not models:
        raise ValueError("rate_card.json must contain a non-empty 'models' map")

    for model_name, model_cfg in sorted(models.items()):
        if not isinstance(model_cfg, dict) or "input" not in model_cfg or "output" not in model_cfg:
            raise ValueError(f"Model '{model_name}' must define numeric 'input' and 'output' rates")

        m_id = sanitize_id(model_name)
        prov_name = sanitize_id(str(model_cfg.get("provider") or "google"))
        prov_cfg = providers.get(prov_name) or {}

        inp = float(model_cfg["input"])
        out = float(model_cfg["output"])

        # Vertex Gemini / OpenAI / Mistral / xAI implicit cache writes are billed at 1.0x input;
        # Anthropic / Bedrock Claude explicit cache_creation writes default to 1.25x (5m) and 2.0x (1h).
        has_explicit_cw_markup = prov_name in ("vertex-anthropic", "anthropic-1p", "bedrock")
        default_cw5 = round(inp * cw5m_mult, 6) if has_explicit_cw_markup else inp
        default_cw1h = round(inp * cw1h_mult, 6) if has_explicit_cw_markup else inp

        merged = {
            "provider": prov_name,
            "tier": model_cfg.get("tier", "medium"),
            "input": inp,
            "cachedInput": float(model_cfg["cachedInput"]) if "cachedInput" in model_cfg else inp,
            "cacheWriteInput": float(model_cfg["cacheWriteInput"]) if "cacheWriteInput" in model_cfg else default_cw5,
            "cacheWrite1hInput": float(model_cfg["cacheWrite1hInput"]) if "cacheWrite1hInput" in model_cfg else default_cw1h,
            "output": out,
        }

        for opt_field, base_val in (
            ("audioInput", inp),
            ("imageInput", inp),
            ("reasoningOutput", out),
            ("audioOutput", out),
            ("imageOutput", out),
        ):
            if opt_field in model_cfg and float(model_cfg[opt_field]) != base_val:
                merged[opt_field] = float(model_cfg[opt_field])

        for fee_field in ("webSearchCostPerQuery", "groundingCostPerQuery", "requestFeeUsd"):
            if fee_field in model_cfg and float(model_cfg[fee_field]) > 0:
                merged["webSearchCostPerQuery" if fee_field != "requestFeeUsd" else "requestFeeUsd"] = float(model_cfg[fee_field])

        def_reg = sanitize_id(str(prov_cfg.get("defaultRegion") or "global"))
        reg_mult = float(prov_cfg.get("regionalMultiplier", 1.0))
        if def_reg != "global":
            merged["defaultRegion"] = def_reg
        if reg_mult != 1.0:
            merged["regionalMultiplier"] = reg_mult
        if isinstance(prov_cfg.get("regionMultipliers"), dict):
            non_trivial = {
                sanitize_id(rk): float(rv)
                for rk, rv in prov_cfg["regionMultipliers"].items()
                if float(rv) != reg_mult or sanitize_id(rk) == def_reg
            }
            if non_trivial:
                merged["regionMultipliers"] = non_trivial

        if isinstance(model_cfg.get("regions"), dict) and model_cfg["regions"]:
            merged["regions"] = {
                sanitize_id(rk): rv for rk, rv in sorted(model_cfg["regions"].items())
            }

        svc = dict(default_svc_tiers)
        if isinstance(prov_cfg.get("serviceTiers"), dict):
            svc.update({sanitize_id(k): float(v) for k, v in prov_cfg["serviceTiers"].items()})
        if isinstance(model_cfg.get("serviceTiers"), dict):
            svc.update({sanitize_id(k): float(v) for k, v in model_cfg["serviceTiers"].items()})
        compact_svc = {k: v for k, v in svc.items() if v != 1.0}
        if compact_svc:
            merged["serviceTiers"] = compact_svc

        if isinstance(model_cfg.get("contextTiers"), list) and model_cfg["contextTiers"]:
            merged["contextTiers"] = sorted(
                model_cfg["contextTiers"],
                key=lambda t: int(t.get("gtTokens") or t.get("gteTokens") or 0),
            )

        if isinstance(model_cfg.get("offPeak"), dict):
            merged["offPeak"] = model_cfg["offPeak"]
        elif isinstance(prov_cfg.get("offPeak"), dict):
            merged["offPeak"] = prov_cfg["offPeak"]

        shards[f"model__{m_id}"] = compact_json(merged)

    for k, v in shards.items():
        if not SAFE_KEY_RE.match(k):
            raise ValueError(f"Invalid Apigee KVM key name '{k}' (must match {SAFE_KEY_RE.pattern})")
        byte_len = len(v.encode("utf-8"))
        if byte_len > MAX_SHARD_BYTES:
            raise ValueError(f"Shard '{k}' is {byte_len} bytes (exceeds {MAX_SHARD_BYTES}-byte fast-parse budget)")

    return shards


def get_gcloud_token() -> str:
    env_tok = os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN") or os.environ.get("APIGEE_TOKEN")
    if env_tok:
        return env_tok.strip()
    for cmd in (
        ["gcloud", "auth", "print-access-token"],
        ["gcloud", "auth", "application-default", "print-access-token"],
    ):
        try:
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True).strip()
            if out:
                return out
        except Exception:
            continue
    raise RuntimeError("Unable to obtain Google Cloud access token via gcloud or GOOGLE_OAUTH_ACCESS_TOKEN")


def api_req(method: str, url: str, token: str, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        return e.code, body


def sync_to_apigee(shards: dict, org: str, env: str, kvm: str, prune_stale: bool = False):
    token = get_gcloud_token()
    base_env_url = f"https://apigee.googleapis.com/v1/organizations/{urllib.parse.quote(org)}/environments/{urllib.parse.quote(env)}"
    entries_url = f"{base_env_url}/keyvaluemaps/{urllib.parse.quote(kvm)}/entries"

    existing = {}
    page_token = ""
    while True:
        qs = "pageSize=100" + (f"&pageToken={urllib.parse.quote(page_token)}" if page_token else "")
        status, data = api_req("GET", f"{entries_url}?{qs}", token)
        if status == 404:
            c_status, c_body = api_req("POST", f"{base_env_url}/keyvaluemaps", token, {"name": kvm, "encrypted": True})
            if c_status not in (200, 201, 409):
                raise RuntimeError(f"Failed creating KVM '{kvm}': HTTP {c_status} {c_body}")
            break
        if status != 200 or not isinstance(data, dict):
            raise RuntimeError(f"Failed listing KVM '{kvm}' entries: HTTP {status} {data}")
        for e in data.get("keyValueEntries") or []:
            if isinstance(e, dict) and "name" in e:
                existing[e["name"]] = e.get("value")
        page_token = data.get("nextPageToken") or ""
        if not page_token:
            break

    def upsert_one(item):
        k, v = item
        if k in existing and existing[k] == v:
            return "unchanged"
        if k not in existing:
            st, _ = api_req("POST", entries_url, token, {"name": k, "value": v})
            if st in (200, 201):
                return "created"
        entry_url = f"{entries_url}/{urllib.parse.quote(k)}"
        st, _ = api_req("PUT", entry_url, token, {"name": k, "value": v})
        if st == 200:
            return "updated"
        api_req("DELETE", entry_url, token)
        st2, body2 = api_req("POST", entries_url, token, {"name": k, "value": v})
        if st2 not in (200, 201):
            raise RuntimeError(f"Failed upserting shard '{k}': HTTP {st2} {body2}")
        return "updated"

    counts = {"created": 0, "updated": 0, "unchanged": 0, "pruned": 0}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for outcome in pool.map(upsert_one, sorted(shards.items())):
            counts[outcome] += 1

    if prune_stale:
        stale_keys = [
            k for k in existing
            if k not in shards and (k.startswith("model__") or k.startswith("provider__") or k == "rate-card")
        ]
        for sk in stale_keys:
            api_req("DELETE", f"{entries_url}/{urllib.parse.quote(sk)}", token)
            counts["pruned"] += 1

    print(
        f"Synced {len(shards)} pre-resolved KVM shards to {org}/{env}/{kvm} "
        f"(created={counts['created']}, updated={counts['updated']}, unchanged={counts['unchanged']}, pruned={counts['pruned']})"
    )


def main():
    ap = argparse.ArgumentParser(description="Compile rate_card.json into pre-resolved Apigee KVM shards.")
    ap.add_argument("--input", required=True, help="Path to canonical rate_card.json")
    ap.add_argument("--output", help="Path to write compiled rate_shards.json (default: sibling rate_shards.json)")
    ap.add_argument("--sync", action="store_true", help="Sync compiled shards to live Apigee X KVM")
    ap.add_argument("--prune", action="store_true", help="Remove obsolete model__/provider__/rate-card entries during --sync")
    ap.add_argument("--org", default=os.environ.get("APIGEE_ORG", ""))
    ap.add_argument("--env", default=os.environ.get("APIGEE_ENV", "dev"))
    ap.add_argument("--kvm", default="ai-gateway-config")
    args = ap.parse_args()

    out_path = args.output or os.path.join(os.path.dirname(os.path.abspath(args.input)), "rate_shards.json")
    with open(args.input, "r", encoding="utf-8") as f:
        catalog = json.load(f)

    shards = compile_shards(catalog)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(shards, f, indent=2, sort_keys=True)
        f.write("\n")

    sizes = [len(v.encode("utf-8")) for v in shards.values()]
    avg_b = int(round(sum(sizes) / len(sizes))) if sizes else 0
    print(
        f"Compiled {len(shards)} pre-resolved shards -> {out_path} "
        f"(avg={avg_b} B, max={max(sizes)} B, total={sum(sizes)} B)"
    )

    if args.sync:
        if not args.org:
            sys.exit("--org (or APIGEE_ORG) is required with --sync")
        sync_to_apigee(shards, args.org, args.env, args.kvm, prune_stale=args.prune)


if __name__ == "__main__":
    main()
