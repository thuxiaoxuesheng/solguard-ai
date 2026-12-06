import asyncio
import base64
import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from solders.hash import Hash
from solders.keypair import Keypair
from solders.message import Message
from solders.pubkey import Pubkey
from solders.system_program import TransferParams, transfer
from solders.transaction import Transaction

from backend.actions import decode_unsigned
from backend.agent_loop import Journal, sweep
from backend.app import create_app
from backend.config import ROOT, SOL, TOKEN, TOKEN22, USDC, Settings
from backend.evidence import Call, Evidence, utc
from backend.policy import pool_risk, rebalance_candidate, verdict
from backend.providers import Gateway, parse_mint

WALLET = str(Keypair.from_seed(bytes(range(32))).pubkey())
POOL = str(Pubkey.new_unique())
TOKEN_MINT = str(Pubkey.new_unique())


def rpc(value):
    return {"jsonrpc": "2.0", "id": 1, "result": {"context": {"slot": 10}, "value": value}}


def mint(mint_authority=None, freeze_authority=None, decimals=9, extensions=None):
    return {"owner": TOKEN if not extensions else TOKEN22, "data": {"parsed": {"type": "mint", "info": {
        "decimals": decimals, "isInitialized": True, "mintAuthority": mint_authority,
        "freezeAuthority": freeze_authority, "extensions": extensions or [],
    }}}}


def token_account(asset, amount, program=TOKEN):
    return {"pubkey": str(Pubkey.new_unique()), "account": {"owner": program, "data": {"parsed": {
        "type": "account", "info": {"mint": asset, "state": "initialized", "owner": WALLET,
                                    "tokenAmount": {"amount": str(amount), "decimals": 6}},
    }}}}


def test_risk_points_and_controls():
    book = Evidence()
    state = {"verified": True, "extensions": ["transferHook"], "mint_authority": WALLET,
             "freeze_authority": WALLET, "sources": [book.policy]}
    risk = pool_risk(book, TOKEN_MINT, state, Decimal(1000), Decimal(12000), [book.policy])
    assert risk["decision"] == "BLOCK" and risk["score"] == 100
    assert "TOKEN_2022_CONTROLS" in [item["code"] for item in risk["rules"]]
    assert risk["sources"] == [book.policy]
    assert verdict([]) == "ALLOW"


def test_rebalance_sizes_from_policy_and_preserves_fees():
    row = {"mint": SOL, "spendable_atomic": "100000000", "decimals": 9, "value_usd": Decimal(20),
           "price_usd": Decimal(200)}
    draft = rebalance_candidate([row], Decimal(20), Decimal(0))
    assert draft == {"input_mint": SOL, "amount": "0.055000000"}
    row["spendable_atomic"] = "10000000"
    assert rebalance_candidate([row], Decimal(20), Decimal(0)) is None


def test_parser_requires_actual_mint_program_and_authorities():
    call = Call("RPC", "POST", "https://api.mainnet-beta.solana.com", utc(), 200,
                rpc(mint(WALLET, None, 6, [{"extension": "transferHook"}])))
    result = parse_mint(call)
    assert result["verified"] and result["mint_authority"] == WALLET
    assert result["program"] == TOKEN22 and result["decimals"] == 6
    call.raw["result"]["value"]["data"]["parsed"]["info"].pop("freezeAuthority")
    assert not parse_mint(call)["verified"]
    call.raw = rpc(None)
    assert not parse_mint(call)["verified"]


@pytest.fixture
def upstream(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.providers.asyncio.sleep", no_sleep)
    calls = []
    toggles = {"out": 10_000_000, "reserve": "2000000", "simulation_error": None, "gecko_gate": False}
    payer = Pubkey.from_string(WALLET)
    instruction = transfer(TransferParams(from_pubkey=payer, to_pubkey=Pubkey.new_unique(), lamports=100))
    unsigned = base64.b64encode(bytes(Transaction.new_unsigned(Message.new_with_blockhash(
        [instruction], payer, Hash.from_bytes(bytes(range(32))))))).decode()

    def handler(request):
        calls.append(request)
        path = request.url.path
        if request.url.host == "api.mainnet-beta.solana.com":
            body = json.loads(request.content)
            method, params = body["method"], body["params"]
            if method == "getBalance":
                value = 10_000_000_000
            elif method == "getTokenAccountsByOwner":
                value = [token_account(USDC, 100_000_000)] if params[1]["programId"] == TOKEN else []
            elif method == "simulateTransaction":
                assert params[1]["sigVerify"] is False
                decode_unsigned(params[0], WALLET)
                value = {"err": toggles["simulation_error"], "logs": [], "unitsConsumed": 800}
            elif params[0] == WALLET:
                value = {"owner": "11111111111111111111111111111111", "executable": False, "data": ["", "base64"]}
            elif params[0] == USDC:
                value = mint(WALLET, WALLET, 6)
            else:
                value = mint()
            return httpx.Response(200, json=rpc(value))
        if request.url.host == "api.geckoterminal.com":
            if toggles["gecko_gate"]:
                return httpx.Response(429, headers={"retry-after": "120"}, json={"error": "too many"})
            if "/token_price/" in path:
                return httpx.Response(200, json={"data": {"attributes": {"token_prices": {SOL: "100", USDC: "1"}}}})
            row = {"id": "solana_" + POOL, "attributes": {"address": POOL, "name": "SOL / USDC",
                   "reserve_in_usd": toggles["reserve"], "volume_usd": {"h24": "100000"},
                   "fdv_usd": "999999", "price_change_percentage": {"h24": "2"}},
                   "relationships": {"base_token": {"data": {"id": "solana_" + SOL}}}}
            is_info = path.endswith("/info")
            return httpx.Response(200, json={"data": {"attributes": {"symbol": "SOL"}} if is_info else [row]})
        if request.url.host == "api.coingecko.com":
            raw = {"prices": [[0, 100], [3600000, 103]]} if path.endswith("market_chart") else {"id": "solana", "name": "Solana"}
            return httpx.Response(200, json=raw)
        if path == "/compute/swap-base-in":
            out = toggles["out"]
            return httpx.Response(200, json={"success": True, "data": {
                "inputMint": SOL, "outputMint": USDC, "inputAmount": request.url.params["amount"],
                "outputAmount": str(out), "otherAmountThreshold": str(out * 995 // 1000),
                "swapType": "BaseIn", "slippageBps": 50,
                "routePlan": [{"poolId": POOL, "inputMint": SOL, "outputMint": USDC}],
            }})
        if path == "/transaction/swap-base-in":
            data = json.loads(request.content)
            assert data["wallet"] == WALLET and data["wrapSol"] is True
            return httpx.Response(200, json={"success": True, "data": [{"transaction": unsigned}]})
        raise AssertionError(str(request.url))

    settings = Settings(watch_seconds=0, data_dir=tmp_path)
    gateway = Gateway(settings, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return create_app(settings, gateway), gateway, toggles, calls, unsigned


async def no_sleep(*_):
    return None


def test_live_audit_and_attribution(upstream):
    app, _, _, calls, _ = upstream
    with TestClient(app) as http:
        response = http.post("/api/audit", json={"address": WALLET})
    assert response.status_code == 200
    result = response.json()
    assert Decimal(result["total_usd"]) == Decimal(1100)
    assert result["priced_mints"] == 2 and result["valuation_complete"]
    assert {rule["code"]: rule["severity"] for rule in result["rules"]} == {
        "CONCENTRATION": "WARN", "STABLE_RESERVE": "WARN"}
    assert Decimal(result["proposal"]["amount"]) > 0
    rpc_requests = [json.loads(request.content) for request in calls if request.method == "POST"]
    assert {x["params"][1]["programId"] for x in rpc_requests if x["method"] == "getTokenAccountsByOwner"} == {TOKEN, TOKEN22}
    prices = [item for item in result["evidence"].values() if item["label"] == "Onchain USD price"]
    assert len(prices) == 2 and prices[0]["http_status"] == 200
    assert prices[0]["endpoint"].startswith("https://api.geckoterminal.com/api/v2/simple/networks/solana/")
    assert prices[0]["timestamp"].endswith("Z") and len(prices[0]["response_sha256"]) == 64
    assert all(item in result["evidence"] for item in result["sources"])


@pytest.mark.parametrize(("proceeds", "liquidity", "expected"), [
    (10_000_000, "2000000", "ALLOW"),
    (9_850_000, "2000000", "WARN"),
    (9_600_000, "2000000", "BLOCK"),
    (10_000_000, "9000", "BLOCK"),
])
def test_exact_swap_quote_policy(upstream, proceeds, liquidity, expected):
    app, _, toggles, _, _ = upstream
    toggles.update(out=proceeds, reserve=liquidity)
    with TestClient(app) as http:
        result = http.post("/api/swap", json={"amount": "0.1"}).json()
    assert result["decision"] == expected and result["complete"]
    assert result["provider"] == "Raydium"
    assert result["depth_ratio_pct"] and result["minimum_deviation_bps"] is not None


def test_upstream_gate_is_not_retried_and_blocks(upstream):
    app, _, toggles, calls, _ = upstream
    toggles["gecko_gate"] = True
    with TestClient(app) as http:
        first = http.post("/api/swap", json={"amount": "0.1"}).json()
        second = http.post("/api/swap", json={"amount": "0.1"}).json()
    assert first["decision"] == second["decision"] == "BLOCK"
    assert len([call for call in calls if call.url.host == "api.geckoterminal.com"]) == 1
    assert all(call.url.host != "api.coingecko.com" for call in calls)


def test_blink_headers_serialization_and_simulation(upstream):
    app, _, toggles, _, unsigned = upstream
    with TestClient(app) as http:
        preflight = http.options("/api/actions/rebalance")
        metadata = http.get("/api/actions/rebalance")
        manifest = http.get("/actions.json")
        reversed_trade = http.get(f"/api/actions/rebalance?input_mint={USDC}&output_mint={SOL}&amount=20")
        built = http.post("/api/actions/rebalance?amount=0.1", json={"account": WALLET})
        toggles["simulation_error"] = {"InstructionError": [0, "InsufficientFunds"]}
        rejected = http.post("/api/actions/rebalance?amount=0.1", json={"account": WALLET})
        invalid = http.post(f"/api/actions/rebalance?input_mint={SOL}&output_mint={SOL}", json={"account": WALLET})
    assert preflight.status_code == 204 and preflight.headers["access-control-allow-origin"] == "*"
    assert metadata.json()["links"]["actions"][0]["type"] == "transaction"
    reversed_link = reversed_trade.json()["links"]["actions"][0]
    assert reversed_link["label"] == "Review USDC → SOL"
    assert f"input_mint={USDC}&output_mint={SOL}&amount=20" in reversed_link["href"]
    assert manifest.json()["rules"][0]["apiPath"] == "/api/actions/rebalance"
    assert built.status_code == 200 and built.json()["transaction"] == unsigned
    assert rejected.status_code == 409 and "simulation" in rejected.json()["message"]
    assert invalid.status_code == 422


def test_draft_refuses_warn_before_transaction_builder(upstream):
    app, _, toggles, calls, _ = upstream
    toggles["out"] = 9_850_000
    with TestClient(app) as http:
        response = http.post("/api/draft", json={"account": WALLET, "swap": {"amount": "0.1"}})
    assert response.status_code == 409 and response.json()["receipt"]["decision"] == "WARN"
    assert not any(call.url.path.startswith("/transaction/") for call in calls)


def test_recorded_fallback_has_live_sources_and_zero_network(upstream):
    app, _, _, calls, _ = upstream
    snapshot = ROOT / "data" / "recorded_demo_snapshot.json"
    with TestClient(app) as http:
        assert http.get("/api/replay").status_code == 404
        app.state.journal.path.with_name(snapshot.name).write_bytes(snapshot.read_bytes())
        data = http.get("/api/replay").json()
    assert data["mode"] == "replay" and len(data["scout"]["pools"]) >= 1
    sources = data["audit"]["evidence"].values()
    assert {"Solana mainnet RPC", "CoinGecko"} <= {s["provider"] for s in sources if s["http_status"] == 200}
    assert not calls


def test_watchdog_persists_transitions_and_receipts(upstream, tmp_path):
    app, _, _, _, _ = upstream
    with TestClient(app) as http_client:
        http_client.portal.call(sweep, app.state.guard, app.state.journal, [WALLET])
        result = http_client.get("/api/timeline").json()
    stages = {event["phase"] for event in result["events"]}
    assert {"observed", "fetched_coingecko", "fetched_solana_rpc", "evaluated_policy", "alert"} <= stages
    assert result["evidence"] and Journal(tmp_path / "agent.sqlite").recent()["events"] == result["events"]


def test_missing_unpriced_assets_preserve_provable_zero_reserve():
    from backend.policy import treasury_rules

    book = Evidence()
    holdings = [
        {"mint": SOL, "symbol": "SOL", "value_usd": Decimal(100), "sources": [book.policy]},
        {"mint": TOKEN_MINT, "symbol": "DUST", "value_usd": None, "sources": [book.policy]},
    ]
    rules, concentration, reserve = treasury_rules(book, holdings, Decimal(100), True, [book.policy])
    assert concentration is None and reserve == 0
    assert [rule["code"] for rule in rules] == ["COVERAGE", "STABLE_RESERVE"]


@pytest.mark.parametrize(("settings", "host", "header"), [
    (Settings(coingecko_key="pro-test-key"), "pro-api.coingecko.com", "x-cg-pro-api-key"),
    (Settings(demo_key="demo-test-key"), "api.coingecko.com", "x-cg-demo-api-key"),
])
def test_keyed_coin_gecko_routes_keep_credentials_out_of_evidence(settings, host, header):
    async def check():
        def handler(request):
            assert request.url.host == host and request.headers[header].endswith("-test-key")
            assert "test-key" not in str(request.url)
            return httpx.Response(200, json={"data": []})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            call = await Gateway(settings, client).onchain("networks/solana/new_pools")
            assert call.endpoint == f"https://{host}/api/v3/onchain/networks/solana/new_pools"
            book = Evidence()
            key = book.add(call, "Pool discovery")
            assert "test-key" not in json.dumps(book.sources[key])

    asyncio.run(check())
