import asyncio
import json
import logging
import time
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import httpx

from .config import ASSETS, SOL, TOKEN, TOKEN22
from .evidence import Call, redact_url, refs, utc

CG = "https://api.coingecko.com/api/v3"
PRO = "https://pro-api.coingecko.com/api/v3"
GT = "https://api.geckoterminal.com/api/v2"
JUP = "https://api.jup.ag/swap/v1"
RAY = "https://transaction-v1.raydium.io"
LOG = logging.getLogger(__name__)


def num(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def positive(value):
    result = num(value)
    return result if result and result > 0 else None


class Gateway:
    def __init__(self, settings, client=None):
        self.settings = settings
        self.client = client or httpx.AsyncClient(proxy=settings.proxy, timeout=12, follow_redirects=False,
                                                 headers={"User-Agent": "SolGuardAI/1.0", "Accept": "application/json"})
        self.cache = OrderedDict()
        self.locks = [asyncio.Lock() for _ in range(64)]
        self.host_locks = {}
        self.last = {}
        self.gated = {}

    async def fetch(self, provider, method, url, *, params=None, payload=None, headers=None, ttl=0,
                    public_request=None):
        key = json.dumps([method, url, params, payload], sort_keys=True)
        async with self.locks[hash(key) % len(self.locks)]:
            now = time.monotonic()
            if ttl and key in self.cache:
                expires, call = self.cache[key]
                if now < expires:
                    self.cache.move_to_end(key)
                    return call

            host = urlsplit(url).hostname
            lock = self.host_locks.setdefault(host, asyncio.Lock())
            pace = {"api.geckoterminal.com": 2.15, "api.coingecko.com": 2.15,
                    "pro-api.coingecko.com": 0.22}.get(host, 0.28)
            endpoint = redact_url(httpx.URL(url, params=params) if params else url)
            async with lock:
                if host in self.settings.paused_hosts:
                    return Call(provider, method, endpoint, utc(), None, None, public_request,
                                "Provider paused by configuration. No request sent.")
                if host in self.gated:
                    previous = self.gated[host]
                    return Call(provider, method, endpoint, previous.timestamp, None, None, public_request,
                                f"Provider paused after HTTP {previous.status}. No request sent.")
                for attempt in range(2):
                    await asyncio.sleep(max(0, self.last.get(host, 0) + pace - time.monotonic()))
                    stamp = utc()
                    self.last[host] = time.monotonic()
                    try:
                        response = await self.client.request(method, url, params=params, json=payload, headers=headers)
                        try:
                            raw = response.json()
                        except ValueError:
                            raw = None
                        status = response.status_code
                        error = None if status == 200 and raw is not None else f"HTTP {status} or non-JSON response"
                        if isinstance(raw, dict) and ("error" in raw or raw.get("success") is False):
                            error = "Provider returned an error payload"
                        call = Call(provider, method, endpoint, stamp, status, raw, public_request, error)
                        if status in {401, 403, 407, 429} or (status == 200 and raw is None):
                            self.gated[host] = call
                            LOG.warning("%s paused at %s (HTTP %s)", provider, stamp, status)
                        if status not in {502, 503, 504} or raw is None or attempt:
                            break
                    except httpx.TransportError as exc:
                        call = Call(provider, method, endpoint, stamp, None, None, public_request, type(exc).__name__)
                        if attempt:
                            break
                    await asyncio.sleep(0.8)
            if ttl and not call.error:
                self.cache[key] = (time.monotonic() + ttl, call)
                self.cache.move_to_end(key)
                if len(self.cache) > 512:
                    self.cache.popitem(last=False)
            return call

    async def onchain(self, path, *, params=None, ttl=45):
        if self.settings.coingecko_key:
            return await self.fetch("CoinGecko Pro", "GET", f"{PRO}/onchain/{path}", params=params,
                                    headers={"x-cg-pro-api-key": self.settings.coingecko_key}, ttl=ttl)
        if self.settings.demo_key:
            return await self.fetch("CoinGecko Demo", "GET", f"{CG}/onchain/{path}", params=params,
                                    headers={"x-cg-demo-api-key": self.settings.demo_key}, ttl=ttl)
        return await self.fetch("GeckoTerminal", "GET", f"{GT}/{path}", params=params, ttl=ttl)

    async def market(self, path, params):
        settings = self.settings
        if settings.coingecko_key:
            return await self.fetch("CoinGecko Pro", "GET", f"{PRO}/{path}", params=params,
                                    headers={"x-cg-pro-api-key": settings.coingecko_key}, ttl=300)
        headers = {"x-cg-demo-api-key": settings.demo_key} if settings.demo_key else None
        return await self.fetch("CoinGecko", "GET", f"{CG}/{path}", params=params, headers=headers, ttl=300)

    async def rpc(self, method, params, ttl=0):
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        public = request if method != "simulateTransaction" else {"method": method, "config": params[1]}
        return await self.fetch("Solana mainnet RPC", "POST", self.settings.rpc, payload=request,
                                public_request=public, ttl=ttl)

    async def get_parsed_account_info(self, address, ttl=25):
        return await self.rpc("getAccountInfo", [address, {"encoding": "jsonParsed", "commitment": "confirmed"}], ttl)

    async def prices(self, mints, book):
        prices, sources = {}, {}
        gated = False
        for offset in range(0, len(mints), 25):
            part = mints[offset:offset + 25]
            call = await self.onchain("simple/networks/solana/token_price/" + ",".join(part), ttl=35)
            gated = gated or any(host in self.gated or host in self.settings.paused_hosts for host in
                                 ("api.geckoterminal.com", "api.coingecko.com", "pro-api.coingecko.com"))
            attrs = dict_data(call).get("attributes", {}).get("token_prices", {})
            for mint in part:
                prices[mint] = positive(attrs.get(mint))
                sources[mint] = book.add(call, "Onchain USD price", {"token_prices": {mint: attrs[mint]}}
                                         if mint in attrs else None, f"data.attributes.token_prices.{mint}")
        missing = [mint for mint in mints if not prices.get(mint) and mint in ASSETS]
        if missing and not gated:
            call = await self.market("simple/price", {"ids": ",".join(ASSETS[mint][1] for mint in missing),
                                                      "vs_currencies": "usd", "include_last_updated_at": "true"})
            for mint in missing:
                coin = ASSETS[mint][1]
                fragment = dict_raw(call).get(coin, {})
                updated = fragment.get("last_updated_at")
                value = positive(fragment.get("usd")) if isinstance(updated, (int, float)) and 0 <= time.time() - updated <= 180 else None
                if value:
                    prices[mint] = value
                sources[mint] = refs(sources[mint], book.add(call, "Listed USD reference", {coin: fragment}, coin))
        return prices, sources

    async def mint(self, address, book):
        call = await self.get_parsed_account_info(address)
        state = parse_mint(call)
        value = rpc_value(call)
        state["sources"] = [book.add(call, "Parsed mint account", {"context": rpc_context(call), "value": value},
                                     "result.value.data.parsed.info")]
        return state

    async def quote(self, input_mint, output_mint, amount, slippage):
        params = {"inputMint": input_mint, "outputMint": output_mint, "amount": str(amount), "slippageBps": slippage}
        if self.settings.jupiter_key:
            call = await self.fetch("Jupiter", "GET", f"{JUP}/quote",
                                    params={**params, "restrictIntermediateTokens": "true", "instructionVersion": "V2"},
                                    headers={"x-api-key": self.settings.jupiter_key})
            quote = normalize_quote(call, "Jupiter", params)
            if quote or call.status not in {200, 400, 404} or "api.jup.ag" in self.gated:
                return call, quote, []
            prior = [call]
        else:
            prior = []
        call = await self.fetch("Raydium", "GET", f"{RAY}/compute/swap-base-in", params={**params, "txVersion": "V0"})
        return call, normalize_quote(call, "Raydium", params), prior

    async def transaction(self, quote, account):
        if quote["provider"] == "Jupiter":
            return await self.fetch("Jupiter", "POST", f"{JUP}/swap",
                                    payload={"userPublicKey": account, "quoteResponse": quote["raw"],
                                             "wrapAndUnwrapSol": True, "dynamicComputeUnitLimit": True},
                                    headers={"x-api-key": self.settings.jupiter_key},
                                    public_request={"userPublicKey": account})
        return await self.fetch("Raydium", "POST", f"{RAY}/transaction/swap-base-in",
                                payload={"wallet": account, "txVersion": "V0", "swapResponse": quote["raw"],
                                         "wrapSol": quote["input"] == SOL, "unwrapSol": quote["output"] == SOL,
                                         "computeUnitPriceMicroLamports": "1000"},
                                public_request={"wallet": account, "txVersion": "V0"})


def dict_raw(call):
    return call.raw if isinstance(call.raw, dict) else {}


def dict_data(call):
    data = dict_raw(call).get("data")
    return data if isinstance(data, dict) else {}


def list_data(call):
    data = dict_raw(call).get("data")
    return data if isinstance(data, list) else []


def rpc_value(call):
    return (dict_raw(call).get("result") or {}).get("value")


def rpc_context(call):
    return (dict_raw(call).get("result") or {}).get("context")


def parse_mint(call):
    value = rpc_value(call) or {}
    parsed = (value.get("data") or {}).get("parsed", {}) if isinstance(value.get("data"), dict) else {}
    info = parsed.get("info", {})
    decimals = info.get("decimals")
    known = (not call.error and value.get("owner") in {TOKEN, TOKEN22} and parsed.get("type") == "mint"
             and isinstance(decimals, int) and 0 <= decimals <= 255 and info.get("isInitialized") is True
             and "mintAuthority" in info and "freezeAuthority" in info)
    return {
        "verified": known, "decimals": decimals if known else None, "program": value.get("owner"),
        "mint_authority": info.get("mintAuthority"), "freeze_authority": info.get("freezeAuthority"),
        "extensions": [x.get("extension") for x in (info.get("extensions") or []) if isinstance(x, dict)],
    }


def parse_token_account(value):
    data = value.get("data")
    parsed = data.get("parsed", {}) if isinstance(data, dict) else {}
    if value.get("owner") not in {TOKEN, TOKEN22} or parsed.get("type") != "account":
        return None
    info = parsed.get("info", {})
    amount = info.get("tokenAmount", {})
    if not info.get("mint") or not str(amount.get("amount", "")).isdigit():
        return None
    return {
        "mint": info["mint"], "atomic": int(amount["amount"]), "decimals": amount["decimals"],
        "frozen": info.get("state") == "frozen", "owner": info.get("owner"),
    }


def normalize_quote(call, provider, params):
    raw = dict_raw(call)
    data = raw if provider == "Jupiter" else dict_data(call)
    if provider == "Raydium" and raw.get("success") is not True:
        return None
    try:
        amount = int(data["inAmount"] if provider == "Jupiter" else data["inputAmount"])
        output = int(data["outAmount"] if provider == "Jupiter" else data["outputAmount"])
        minimum = int(data["otherAmountThreshold"])
        if (call.error or data["inputMint"] != params["inputMint"] or data["outputMint"] != params["outputMint"]
                or amount != int(params["amount"]) or not 0 < minimum <= output
                or int(data["slippageBps"]) != params["slippageBps"]
                or data.get("swapMode", data.get("swapType")) not in {"ExactIn", "BaseIn"}):
            return None
        if minimum < output * (10000 - params["slippageBps"]) // 10000:
            return None
        legs = []
        for route in data["routePlan"]:
            leg = route["swapInfo"] if provider == "Jupiter" else route
            legs.append({"pool": leg.get("ammKey") or leg["poolId"], "input": leg["inputMint"],
                         "output": leg["outputMint"], "atomic": leg.get("inAmount") or leg.get("inputAmount"),
                         "label": leg.get("label") or provider})
        if not legs:
            return None
        return {"provider": provider, "input": params["inputMint"], "output": params["outputMint"],
                "input_atomic": str(amount), "output_atomic": str(output), "min_output_atomic": str(minimum),
                "legs": legs, "raw": raw}
    except (KeyError, TypeError, ValueError):
        return None
