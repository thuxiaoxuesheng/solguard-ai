import base64
import binascii

from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from .config import POLICY
from .evidence import Evidence
from .providers import dict_raw, list_data, rpc_value
from .service import age

ACTION_HEADERS = {"X-Action-Version": "2.4.2",
                  "X-Blockchain-Ids": "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"}
ACTION_CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
               "Access-Control-Allow-Headers": "Content-Type, Authorization, Content-Encoding, Accept-Encoding, X-Accept-Action-Version, X-Accept-Blockchain-Ids",
               "Access-Control-Expose-Headers": "X-Action-Version, X-Blockchain-Ids", **ACTION_HEADERS}


def decode_unsigned(value, account):
    tx = VersionedTransaction.from_bytes(base64.b64decode(value, validate=True))
    tx.sanitize()
    if (tx.message.header.num_required_signatures != 1
            or list(tx.signatures) != [Signature.default()]
            or tx.message.account_keys[0] != Pubkey.from_string(account)
            or not tx.message.instructions):
        raise ValueError("Unexpected fee payer, signatures, or empty transaction")
    return tx


async def build_action(guard, account, swap):
    result, quote = await guard.swap(swap.input_mint, swap.output_mint, swap.amount)
    if result["decision"] != "ALLOW" or not quote or age(result["quote_at"]) > POLICY["quote_ttl_seconds"]:
        return None, result, "Policy requires a fresh ALLOW decision."
    book = Evidence()
    book.sources.update(result["evidence"])
    call = await guard.g.transaction(quote, account)
    result["sources"].append(book.add(call, "Unsigned transaction builder"))
    if quote["provider"] == "Jupiter":
        transaction = dict_raw(call).get("swapTransaction")
    else:
        rows = list_data(call)
        transaction = rows[0].get("transaction") if len(rows) == 1 else None
    result["evidence"] = book.sources
    if call.error or not transaction:
        return None, result, "The router did not return one buildable transaction for this signer."
    try:
        decode_unsigned(transaction, account)
    except (ValueError, binascii.Error, TypeError):
        return None, result, "The router returned a transaction with an unexpected signer or format."
    simulation = await guard.g.rpc("simulateTransaction", [transaction, {
        "encoding": "base64", "sigVerify": False, "commitment": "confirmed",
    }])
    result["sources"].append(book.add(simulation, "Unsigned mainnet simulation"))
    value = rpc_value(simulation)
    if simulation.error or not isinstance(value, dict) or "err" not in value or value["err"] is not None:
        return None, result, "Unsigned mainnet simulation did not pass. Check funding, token accounts and signer."
    if age(result["quote_at"]) > POLICY["quote_ttl_seconds"]:
        return None, result, "The quote expired during transaction preparation."
    return transaction, result, None
