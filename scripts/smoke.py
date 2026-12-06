"""Verify the localhost service and optionally an independent unsigned mainnet transaction."""
import argparse
import asyncio
import json
from decimal import Decimal

import httpx
from solders.pubkey import Pubkey

from backend.actions import decode_unsigned
from backend.config import PRESETS, ROOT, SOL, USDC, Settings
from scripts.capture import save
from backend.providers import Gateway, list_data, rpc_value


async def local(url, record_paused_swap=False):
    async with httpx.AsyncClient(base_url=url, timeout=80, trust_env=False) as client:
        for path in ("/", "/api/health", "/api/config", "/api/policy", "/api/replay", "/api/timeline",
                     "/docs", "/actions.json", "/api/actions/rebalance"):
            response = await client.get(path)
            response.raise_for_status()
            print(f"GET {path} {response.status_code} · {len(response.content)} bytes", flush=True)
        options = await client.options("/api/actions/rebalance")
        assert options.status_code == 204 and options.headers["access-control-allow-origin"] == "*"
        audit = await client.post("/api/audit", json={"address": PRESETS[0]["address"]})
        audit.raise_for_status()
        body = audit.json()
        rpc_sources = [x for x in body["evidence"].values() if x["provider"] == "Solana mainnet RPC"]
        assert body["holdings"] and rpc_sources and all(x["http_status"] == 200 for x in rpc_sources)
        print(f'POST /api/audit 200 · {len(body["holdings"])} mints · {len(rpc_sources)} live RPC receipts', flush=True)
        guard = await client.post("/api/swap", json={"amount": "0.01"})
        guard.raise_for_status()
        result = guard.json()
        print(f'POST /api/swap 200 · {result["provider"]} · {result["decision"]} · {len(result["evidence"])} receipts', flush=True)
        if record_paused_swap:
            assert result["provider"] and result["decision"] == "BLOCK" and not result["complete"]
            assert any("paused by configuration" in (source["error"] or "") for source in result["evidence"].values())
            path = ROOT / "data" / "recorded_demo_snapshot.json"
            snapshot = json.loads(path.read_text())
            if not snapshot.get("swap", {}).get("complete"):
                snapshot["swap"] = {**result, "mode": "replay"}
                snapshot["captured_at"] = result["observed_at"]
                snapshot["missing_sections"] = [name for name in ("large_swap",) if name not in snapshot]
                snapshot["capture_note"] = (
                    "GeckoTerminal returned HTTP 429 after treasury and pool capture. "
                    "The recorded swap uses a later live Raydium quote and mainnet mint reads, "
                    "with GeckoTerminal paused. The policy blocked the incomplete quote."
                )
                save(path, snapshot)
                print("Saved the genuine fail-closed quote in the replay.", flush=True)
        payer = "11111111111111111111111111111111"
        action = await client.post("/api/actions/rebalance?amount=0.01", json={"account": payer})
        assert action.status_code in {409, 422}
        print(f"POST /api/actions/rebalance {action.status_code} · signer or live policy rejected", flush=True)


def rpc_list(call):
    return (call.raw or {}).get("result") or []


async def public_payer(gateway):
    rows = await gateway.rpc("getSignaturesForAddress", [PRESETS[0]["address"], {"limit": 5}])
    for item in rpc_list(rows):
        tx = await gateway.rpc("getTransaction", [item["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        result = (tx.raw or {}).get("result") or {}
        keys = result.get("transaction", {}).get("message", {}).get("accountKeys", [])
        if not keys:
            continue
        payer = keys[0]["pubkey"]
        owner = rpc_value(await gateway.get_parsed_account_info(payer)) or {}
        if (Pubkey.from_string(payer).is_on_curve() and owner.get("owner") == "11111111111111111111111111111111"
                and owner.get("lamports", 0) > 150_000_000):
            return payer
    raise RuntimeError("No funded on-curve public payer in the sampled transaction history.")


async def unsigned():
    """Exercise Raydium and RPC independently of market-provider access."""
    gateway = Gateway(Settings.load())
    try:
        payer = await public_payer(gateway)
        quote_call, quote, _ = await gateway.quote(SOL, USDC, 10_000_000, 50)
        assert quote and quote_call.status == 200
        print(f'{quote["provider"]} quote 200 · {quote["output_atomic"]} USDC atoms · {len(quote["legs"])} legs', flush=True)
        builder = await gateway.transaction(quote, payer)
        rows = list_data(builder)
        if not rows and (builder.raw or {}).get("swapTransaction"):
            rows = [{"transaction": builder.raw["swapTransaction"]}]
        assert builder.status == 200 and len(rows) == 1, f"Builder status {builder.status}, rows {len(rows)}"
        encoded = rows[0]["transaction"]
        tx = decode_unsigned(encoded, payer)
        simulated = await gateway.rpc("simulateTransaction",
                                      [encoded, {"encoding": "base64", "sigVerify": False, "commitment": "confirmed"}])
        value = rpc_value(simulated) or {}
        print(f'Unsigned {type(tx.message).__name__} · {len(bytes(tx))} bytes · signer {payer}', flush=True)
        print(json.dumps({"simulation_http": simulated.status, "err": value.get("err"),
                          "units_consumed": value.get("unitsConsumed")}), flush=True)
        assert simulated.status == 200 and "err" in value and value["err"] is None
    finally:
        await gateway.client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8787")
    parser.add_argument("--unsigned", action="store_true")
    parser.add_argument("--record-paused-swap", action="store_true")
    args = parser.parse_args()
    asyncio.run(unsigned() if args.unsigned else local(args.url, args.record_paused_swap))
