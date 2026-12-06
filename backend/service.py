import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal

from solders.pubkey import Pubkey

from .config import ASSETS, POLICY, SOL, TOKEN, TOKEN22, USDC
from .evidence import Evidence, refs, utc
from .policy import pool_risk, rebalance_candidate, rule, swap_rules, token_rules, treasury_rules, units, verdict
from .providers import dict_data, dict_raw, list_data, num, parse_token_account, positive, rpc_context, rpc_value


def age(stamp):
    return (datetime.now(UTC) - datetime.fromisoformat(stamp)).total_seconds()


def response(book, **fields):
    return {"mode": "live", "observed_at": utc(), **fields, "evidence": book.sources}


def pool_attrs(row):
    return row.get("attributes") or {}


def pool_base(row):
    pointer = row.get("relationships", {}).get("base_token", {}).get("data", {}) or {}
    return str(pointer.get("id", "")).removeprefix("solana_")


class Guard:
    def __init__(self, gateway):
        self.g = gateway

    async def market_profile(self, mint, book):
        name, coin = ASSETS.get(mint, (mint[:6], None))
        tasks = [
            self.g.onchain(f"networks/solana/tokens/{mint}/info", ttl=300),
            self.g.onchain(f"networks/solana/tokens/{mint}/pools", params={"page": 1}, ttl=45),
        ]
        if coin:
            tasks += [
                self.g.market(f"coins/{coin}", {"localization": "false", "tickers": "false", "market_data": "true",
                                              "community_data": "false", "developer_data": "false", "sparkline": "false"}),
                self.g.market(f"coins/{coin}/market_chart", {"vs_currency": "usd", "days": 7}),
            ]
        info, pools, *market = await asyncio.gather(*tasks)
        metadata = dict_data(info).get("attributes") or {}
        pool_rows = list_data(pools)
        pool = max(pool_rows, key=lambda item: num(pool_attrs(item).get("reserve_in_usd")) or 0, default={})
        attrs = pool_attrs(pool)
        pool_source = book.add(pools, "Top pool market data", pool or None, f'data[id="{pool.get("id", "")}"]')
        info_source = book.add(info, "Onchain token information")
        details_source, chart_source = None, None
        chart = []
        if market:
            details, history = market
            listed = dict_raw(details)
            details_subset = {k: listed[k] for k in ("id", "name", "symbol", "market_cap_rank", "platforms") if k in listed}
            details_source = book.add(details, "Coin details", details_subset or None)
            chart = dict_raw(history).get("prices") or []
            chart_source = book.add(history, "Seven-day market chart",
                                    {"prices_excerpt": chart[:8] + chart[-8:] if len(chart) > 16 else chart,
                                     "point_count": len(chart)} if chart else None,
                                    "prices (first and last points shown)")
        address = attrs.get("address")
        if not chart and address:
            candles = await self.g.onchain(f"networks/solana/pools/{address}/ohlcv/hour",
                                           params={"aggregate": 4, "limit": 42, "token": mint, "currency": "usd"}, ttl=300)
            rows = (dict_data(candles).get("attributes") or {}).get("ohlcv_list") or []
            chart = [[row[0] * 1000, row[4]] for row in reversed(rows)]
            candle_source = book.add(candles, "Pool OHLCV · seven days", {"ohlcv_list": rows[:12]} if rows else None,
                                     "data.attributes.ohlcv_list (close at index 4)")
            chart_source = refs(chart_source, candle_source)
        return {
            "mint": mint, "name": metadata.get("name") or (details_subset.get("name") if market else None) or name,
            "symbol": (metadata.get("symbol") or name)[:24],
            "liquidity_usd": num(attrs.get("reserve_in_usd")), "volume_24h_usd": num((attrs.get("volume_usd") or {}).get("h24")),
            "fdv_usd": num(attrs.get("fdv_usd")) if pool_base(pool) == mint else None,
            "change_24h_pct": num((attrs.get("price_change_percentage") or {}).get("h24")) if pool_base(pool) == mint else None,
            "pool_address": address, "sparkline": chart, "chart_sources": refs(chart_source),
            "metadata_sources": refs(info_source, details_source), "pool_sources": [pool_source],
        }

    async def audit(self, address, event=None):
        book = Evidence()
        sol, spl, token22, own = await asyncio.gather(
            self.g.rpc("getBalance", [address, {"commitment": "confirmed"}], 15),
            self.g.rpc("getTokenAccountsByOwner", [address, {"programId": TOKEN},
                                                 {"encoding": "jsonParsed", "commitment": "confirmed"}], 15),
            self.g.rpc("getTokenAccountsByOwner", [address, {"programId": TOKEN22},
                                                 {"encoding": "jsonParsed", "commitment": "confirmed"}], 15),
            self.g.get_parsed_account_info(address),
        )
        groups = defaultdict(list)
        account = rpc_value(own) or {}
        own_token = parse_token_account(account)
        complete = not any(call.error for call in (sol, spl, token22, own))
        lamports = rpc_value(sol)
        complete = complete and isinstance(lamports, int) and all(isinstance(rpc_value(x), list) for x in (spl, token22))
        if lamports and not own_token:
            groups[SOL].append((lamports, 9, not account or account.get("owner") != "11111111111111111111111111111111",
                                book.add(sol, "Native SOL balance")))
        balance_sources = [book.add(sol, "Native SOL balance"), book.add(own, "Address account type")]
        if own_token and own_token["atomic"]:
            groups[own_token["mint"]].append((own_token["atomic"], own_token["decimals"], True,
                                              book.add(own, "Direct token-account balance")))
        for program, call in [("SPL Token", spl), ("Token-2022", token22)]:
            rows = rpc_value(call) or []
            balance_sources.append(book.add(call, program + " account scan", {"context": rpc_context(call),
                                                                              "value": rows[:2]} if not call.error else None,
                                            "result.value (up to 2 accounts shown)"))
            for row in rows:
                item = parse_token_account(row["account"])
                if item is None:
                    complete = False
                    continue
                if item["atomic"]:
                    source = book.add(call, program + " token balance", {"context": rpc_context(call), "value": row},
                                      f'result.value[pubkey="{row["pubkey"]}"]')
                    groups[item["mint"]].append((item["atomic"], item["decimals"], item["frozen"], source))
        mints = sorted(groups)
        if event:
            event("fetched_solana_rpc", "Read native SOL, SPL Token and Token-2022 accounts.", balance_sources)
        prices, price_sources = await self.g.prices(mints, book)
        if event:
            event("fetched_coingecko", "Resolved USD prices for observed mints.", refs(*price_sources.values()))
        states = await asyncio.gather(*(self.g.mint(mint, book) for mint in mints))
        holdings = []
        for mint, state in zip(mints, states):
            entries = groups[mint]
            decimals = entries[0][1]
            atomic = sum(item[0] for item in entries)
            spendable = sum(item[0] for item in entries if not item[2])
            price = prices.get(mint)
            amount = units(atomic, decimals)
            sources = refs([item[3] for item in entries], price_sources.get(mint), state["sources"])
            holdings.append({"mint": mint, "symbol": ASSETS.get(mint, (mint[:5] + "…", ""))[0],
                             "atomic": str(atomic), "spendable_atomic": str(spendable) if spendable else None,
                             "decimals": decimals, "amount": amount, "price_usd": price,
                             "value_usd": amount * price if price else None, "authority": state, "sources": sources,
                             "rules": token_rules(book, mint, state)})
        holdings.sort(key=lambda row: row["value_usd"] or 0, reverse=True)
        priced = sum(row["value_usd"] is not None for row in holdings)
        total = sum((row["value_usd"] or Decimal(0) for row in holdings), Decimal(0))
        for row in holdings:
            row["weight_pct"] = (100 * row["value_usd"] / total) if row["value_usd"] is not None and total else None
        rules, concentration, stable = treasury_rules(book, holdings, total, complete, balance_sources)
        signer = bool(account.get("owner") == "11111111111111111111111111111111" and not account.get("executable"))
        can_sign = signer and Pubkey.from_string(address).is_on_curve()
        suggested = rebalance_candidate(holdings, total, stable, concentration is not None) if not own_token else None
        if suggested:
            suggested = {**suggested, "output_mint": USDC, "sources": refs(*[item["sources"] for item in rules]),
                         "signer_review_required": True, "governance_review_required": not can_sign}
        profile = await self.market_profile(holdings[0]["mint"] if holdings else SOL, book)
        return response(book, address=address, direct_token_account=bool(own_token), system_account=signer, direct_signer=can_sign,
                        complete=complete, valuation_complete=complete and priced == len(holdings),
                        priced_mints=priced, total_mints=len(holdings), total_usd=total, concentration_pct=concentration,
                        stable_pct=stable, holdings=holdings, rules=rules, market=profile,
                        decision=verdict([*rules, *(item for row in holdings for item in row["rules"])]),
                        proposal=suggested, sources=refs(balance_sources, *[row["sources"] for row in holdings], book.policy))

    async def scout(self, event=None):
        book = Evidence()
        trending, new = await asyncio.gather(
            self.g.onchain("networks/solana/trending_pools", params={"page": 1}, ttl=60),
            self.g.onchain("networks/solana/new_pools", params={"page": 1}, ttl=60),
        )
        scan_sources = [book.add(call, label, {"data": list_data(call)[:2]} if list_data(call) else None,
                                 "data (first two pools shown)")
                        for call, label in [(trending, "Trending Solana pools"), (new, "New Solana pools")]]
        if event:
            event("fetched_coingecko", "Discovered trending and newly indexed Solana pools.", scan_sources)
        selected = {}
        for index in range(max(len(list_data(trending)), len(list_data(new)))):
            for label, call in [("Trending", trending), ("New", new)]:
                rows = list_data(call)
                if index >= len(rows) or len(selected) >= POLICY["scout_limit"]:
                    continue
                row = rows[index]
                attrs = pool_attrs(row)
                mint = pool_base(row)
                liquidity = positive(attrs.get("reserve_in_usd"))
                if mint and attrs.get("address") and liquidity and POLICY["scout_min_pool_usd"] <= liquidity <= POLICY["max_scout_pool_usd"]:
                    address = attrs["address"]
                    if address not in selected:
                        selected[address] = (label, call, row, mint)
        mint_ids = list(dict.fromkeys(item[3] for item in selected.values()))
        states = dict(zip(mint_ids, await asyncio.gather(*(self.g.mint(mint, book) for mint in mint_ids))))
        if event:
            event("fetched_solana_rpc", "Verified mint controls for the shortlisted pools.",
                  refs(*[state["sources"] for state in states.values()]))
        results = []
        for address, (label, call, row, mint) in selected.items():
            attrs = pool_attrs(row)
            source = book.add(call, label + " pool observation", row, f'data[id="{row["id"]}"]')
            liquidity = positive(attrs.get("reserve_in_usd"))
            volume = num((attrs.get("volume_usd") or {}).get("h24"))
            risk = pool_risk(book, mint, states[mint], liquidity, volume, [source])
            results.append({"address": address, "mint": mint, "name": attrs.get("name", address[:8]),
                            "discovery": label, "liquidity_usd": liquidity, "volume_24h_usd": volume,
                            "fdv_usd": num(attrs.get("fdv_usd")), "price_usd": positive(attrs.get("base_token_price_usd")),
                            "change_24h_pct": num((attrs.get("price_change_percentage") or {}).get("h24")),
                            "created_at": attrs.get("pool_created_at"), "authority": states[mint], "risk": risk,
                            "sources": [source]})
        return response(book, pools=results, sources=refs(scan_sources, book.policy),
                        complete=not trending.error and not new.error)

    async def swap(self, input_mint, output_mint, amount):
        book = Evidence()
        mints = sorted([input_mint, output_mint])
        mint_reads = asyncio.gather(*(self.g.mint(mint, book) for mint in mints))
        price_read = asyncio.create_task(self.g.prices(mints, book))
        states = dict(zip(mints, await mint_reads))
        input_state, output_state = states[input_mint], states[output_mint]
        quote_sources, depth_sources, leg_metrics = [], [], []
        quote, quote_call = None, None
        decimal_places = input_state["decimals"]
        atomic = amount.scaleb(decimal_places) if decimal_places is not None else None
        if atomic is not None and 0 < atomic <= 2**64 - 1 and atomic == atomic.to_integral_value():
            quote_call, quote, prior = await self.g.quote(input_mint, output_mint, int(atomic), POLICY["slippage_bps"])
            quote_sources = [book.add(quote_call, "Exact-input executable DEX quote")]
            quote_sources.extend(book.add(call, "Prior quote attempt") for call in prior)
        prices, price_ids = await price_read
        price_sources = refs(*price_ids.values())
        baseline = prices.get(output_mint)
        in_price = prices.get(input_mint)
        notional = amount * in_price if in_price else None
        out, minimum, effective, deviation, minimum_deviation = None, None, None, None, None
        depth_ratio, minimum_liquidity = None, None
        if quote and output_state["decimals"] is not None:
            out = units(quote["output_atomic"], output_state["decimals"])
            minimum = units(quote["min_output_atomic"], output_state["decimals"])
            effective = notional / out if notional else None
            if baseline and notional:
                deviation = (1 - out * baseline / notional) * 10000
                minimum_deviation = (1 - minimum * baseline / notional) * 10000
            leg_metrics, depth_sources = await self.route_depth(quote, notional, book, states, prices)
            if leg_metrics and all(leg["trade_to_pool_pct"] is not None for leg in leg_metrics):
                depth_ratio = max(leg["trade_to_pool_pct"] for leg in leg_metrics)
                minimum_liquidity = min(leg["liquidity_usd"] for leg in leg_metrics)
        fresh = bool(quote_call and age(quote_call.timestamp) <= POLICY["quote_ttl_seconds"]
                     and all(age(book.sources[key]["timestamp"]) <= POLICY["market_ttl_seconds"] for key in
                             refs(price_sources, depth_sources, *[state["sources"] for state in states.values()])))
        rules = swap_rules(book, quote_sources=quote_sources, states=states, price_sources=price_sources,
                           depth_sources=depth_sources, deviation=deviation, minimum_deviation=minimum_deviation,
                           depth_ratio=depth_ratio, minimum_liquidity=minimum_liquidity, fresh=fresh)
        if not quote:
            detail = "An executable route could not be validated."
            if atomic is not None and (atomic != atomic.to_integral_value() or not 0 < atomic <= 2**64 - 1):
                detail = "The input amount must fit the mint precision and unsigned 64-bit range."
            rules.insert(0, rule(book, "NO_QUOTE", "BLOCK", detail, refs(quote_sources, input_state["sources"])))
        result = response(book, input_mint=input_mint, output_mint=output_mint, amount=amount, notional_usd=notional,
                          decision=verdict(rules), rules=rules, provider=quote["provider"] if quote else None,
                          quote_at=quote_call.timestamp if quote_call else None, market_reference_usd=baseline,
                          complete=bool(quote and baseline and in_price and depth_ratio is not None and fresh and
                                        all(state["verified"] for state in states.values())),
                          output_amount=out, minimum_output=minimum, effective_output_usd=effective,
                          deviation_bps=deviation, minimum_deviation_bps=minimum_deviation, depth_ratio_pct=depth_ratio,
                          minimum_liquidity_usd=minimum_liquidity, route=leg_metrics, authorities=states,
                          metric_sources={"quote": quote_sources, "reference": price_sources,
                                          "deviation": refs(quote_sources, price_sources),
                                          "depth": refs(quote_sources, price_sources, depth_sources)},
                          sources=refs(quote_sources, price_sources, depth_sources,
                                       *[state["sources"] for state in states.values()], book.policy))
        return result, quote

    async def route_depth(self, quote, notional, book, states, prices):
        keys = list(dict.fromkeys(leg["pool"] for leg in quote["legs"]))
        call = await self.g.onchain("networks/solana/pools/multi/" + ",".join(keys), ttl=35)
        indexed = {pool_attrs(item).get("address"): item for item in list_data(call)}
        metrics, sources = [], []
        for leg in quote["legs"]:
            row = indexed.get(leg["pool"], {})
            source = book.add(call, "Routed pool liquidity", row or None, f'data[address="{leg["pool"]}"]')
            attrs = pool_attrs(row)
            liquidity = positive(attrs.get("reserve_in_usd"))
            leg_atomic = positive(leg["atomic"])
            state = states.get(leg["input"], {})
            leg_price = prices.get(leg["input"])
            use_fallback = not (leg_atomic and state.get("decimals") is not None and leg_price)
            leg_notional = notional if use_fallback else units(leg_atomic, state["decimals"]) * leg_price
            metrics.append({**leg, "liquidity_usd": liquidity, "notional_usd": leg_notional,
                            "estimate": "Full input USD proxy" if use_fallback else "Quoted leg input × USD reference",
                            "trade_to_pool_pct": leg_notional / liquidity * 100 if leg_notional and liquidity else None,
                            "sources": [source]})
            sources.append(source)
        return metrics, sources
