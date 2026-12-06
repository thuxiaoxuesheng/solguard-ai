from decimal import Decimal

from .config import POLICY, SOL, STABLES
from .evidence import refs

ORDER = {"INFO": 0, "WARN": 1, "BLOCK": 2}
RESTRICTIVE_EXTENSIONS = {
    "permanentDelegate", "transferHook", "nonTransferable", "defaultAccountState",
    "pausable", "confidentialTransferMint", "transferFeeConfig",
}


def units(atomic, decimals):
    return Decimal(atomic).scaleb(-decimals)


def rule(book, code, severity, text, sources, *, actual=None, threshold=None):
    return {"code": code, "severity": severity, "text": text, "actual": actual, "threshold": threshold,
            "sources": refs(sources, book.policy)}


def verdict(rules):
    highest = max((ORDER[item["severity"]] for item in rules), default=0)
    return ("ALLOW", "WARN", "BLOCK")[highest]


def token_rules(book, mint, state):
    evidence = state["sources"]
    if not state["verified"]:
        return [rule(book, "MINT_UNVERIFIED", "BLOCK", "Mint controls could not be verified on mainnet.", evidence)]
    rules = []
    for field, code, description in [
        ("mint_authority", "ACTIVE_MINT", "Mint authority can issue additional supply."),
        ("freeze_authority", "ACTIVE_FREEZE", "Freeze authority can lock token accounts."),
    ]:
        if state[field]:
            severity = "INFO" if mint in STABLES else ("BLOCK" if field == "freeze_authority" else "WARN")
            if mint in STABLES:
                description += " The canonical reserve mint has an explicit issuer exception."
            rules.append(rule(book, code, severity, description, evidence, actual=state[field]))
    extensions = sorted(RESTRICTIVE_EXTENSIONS.intersection(state["extensions"]))
    if extensions:
        rules.append(rule(book, "TOKEN_2022_CONTROLS", "BLOCK", "Transfer-affecting Token-2022 extensions require review.",
                          evidence, actual=extensions))
    return rules


def pool_risk(book, mint, state, liquidity, volume, sources):
    rules = token_rules(book, mint, state)
    if liquidity is None or liquidity < POLICY["min_pool_usd"]:
        rules.append(rule(book, "THIN_LIQUIDITY", "WARN", "Pool liquidity is below the market depth floor.",
                          sources, actual=liquidity, threshold=POLICY["min_pool_usd"]))
    if volume is not None and liquidity and volume / liquidity >= POLICY["high_turnover_ratio"]:
        rules.append(rule(book, "HIGH_TURNOVER", "WARN", "Daily volume is at least ten times reported pool liquidity.",
                          sources, actual=volume / liquidity, threshold=POLICY["high_turnover_ratio"]))
    score = min(100, sum(POLICY["risk_points"].get(item["code"], 0) for item in rules if item["severity"] != "INFO"))
    return {"score": score, "decision": verdict(rules), "rules": rules,
            "sources": refs(sources, state["sources"], book.policy)}


def swap_rules(book, *, quote_sources, states, price_sources, depth_sources, deviation, minimum_deviation,
               depth_ratio, minimum_liquidity, fresh):
    result = [item for mint, state in states.items() for item in token_rules(book, mint, state)]
    for code, actual, warning, block, label, evidence in [
        ("PRICE_DEVIATION", max(deviation, minimum_deviation) if deviation is not None else None,
         POLICY["warn_deviation_bps"], POLICY["block_deviation_bps"],
         "Adverse deviation at quoted minimum output (bps)", refs(quote_sources, price_sources)),
        ("ROUTE_DEPTH", depth_ratio, POLICY["warn_depth_pct"], POLICY["block_depth_pct"],
         "Largest route-leg trade size relative to reported pool liquidity (%)", refs(quote_sources, depth_sources, price_sources)),
    ]:
        if actual is None:
            result.append(rule(book, code, "BLOCK", label + " could not be verified.", evidence, threshold=block))
            continue
        severity = "BLOCK" if actual >= block else "WARN" if actual >= warning else "INFO"
        result.append(rule(book, code, severity, label + ".", evidence, actual=actual,
                           threshold=block if severity == "BLOCK" else warning))
    if minimum_liquidity is not None and minimum_liquidity < POLICY["min_pool_usd"]:
        result.append(rule(book, "THIN_LIQUIDITY", "BLOCK", "A routed pool is below the liquidity floor.",
                           depth_sources, actual=minimum_liquidity, threshold=POLICY["min_pool_usd"]))
    if not fresh:
        result.append(rule(book, "STALE_EVIDENCE", "BLOCK", "Quote or market evidence exceeded its age limit.",
                           refs(quote_sources, price_sources, depth_sources)))
    return result


def treasury_rules(book, holdings, total, balances_complete, balance_sources):
    all_sources = refs(balance_sources, [x for row in holdings for x in row["sources"]])
    valuation_complete = balances_complete and all(row["value_usd"] is not None for row in holdings)
    rules = []
    concentration, stable = None, None
    if not total or not valuation_complete:
        rules.append(rule(book, "COVERAGE", "WARN", "Treasury estimates have incomplete coverage or zero priced value.",
                          all_sources))
    if total and valuation_complete:
        largest = max(holdings, key=lambda row: row["value_usd"] or 0)
        concentration = 100 * largest["value_usd"] / total
        rules.append(rule(book, "CONCENTRATION", "WARN" if concentration > POLICY["max_concentration_pct"] else "INFO",
                          f'{largest["symbol"]} concentration in assets held at this address (%).', all_sources,
                          actual=concentration, threshold=POLICY["max_concentration_pct"]))
    stable_rows = [row for row in holdings if row["mint"] in STABLES]
    if total and balances_complete and (valuation_complete or not stable_rows):
        stable = 100 * sum(row["value_usd"] or 0 for row in stable_rows) / total
        detail = "Canonical stablecoin reserve allocation (%)." if stable_rows else "No canonical stablecoin balance at the scanned address."
        rules.append(rule(book, "STABLE_RESERVE", "WARN" if stable < POLICY["min_stable_pct"] else "INFO",
                          detail, all_sources, actual=stable, threshold=POLICY["min_stable_pct"]))
    return rules, concentration, stable


def rebalance_candidate(holdings, total, stable_pct, concentration_verified=True):
    if not total or stable_pct is None:
        return None
    eligible = [row for row in holdings if row["mint"] not in STABLES and row["spendable_atomic"] and row["value_usd"]]
    if not eligible:
        return None
    largest = max(eligible, key=lambda row: row["value_usd"])
    excess = largest["value_usd"] - total * POLICY["max_concentration_pct"] / 100 if concentration_verified else 0
    deficit = total * (POLICY["min_stable_pct"] - stable_pct) / 100
    target = min(Decimal(POLICY["rebalance_tranche_usd"]), max(excess, deficit))
    if target <= 0:
        return None
    amount = min(units(largest["spendable_atomic"], largest["decimals"]), target / largest["price_usd"])
    if largest["mint"] == SOL:
        amount = max(Decimal(0), min(amount, units(largest["spendable_atomic"], 9) - Decimal(str(POLICY["sol_fee_reserve"]))))
    atomic = int(amount.scaleb(largest["decimals"]))
    return {"input_mint": largest["mint"], "amount": str(units(atomic, largest["decimals"]))} if atomic > 0 else None
