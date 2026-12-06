import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .config import POLICY


def utc():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def excerpt(data, limit=5200):
    rendered = json.dumps(data, indent=2, ensure_ascii=False)
    if len(rendered) <= limit:
        return data
    return {"raw_prefix": rendered[:limit], "truncated": True, "raw_characters": len(rendered)}


@dataclass
class Call:
    provider: str
    method: str
    endpoint: str
    timestamp: str
    status: int | None
    raw: Any
    request: Any = None
    error: str | None = None


class Evidence:
    def __init__(self):
        self.sources = {}
        self.policy = self.add(Call("SolGuard policy", "GET", "/api/policy", utc(), 200, POLICY), "Policy parameters")

    def add(self, call, label, raw=None, selector=None):
        fragment = call.raw if raw is None else raw
        item = {
            "provider": call.provider, "method": call.method, "endpoint": call.endpoint,
            "timestamp": call.timestamp, "http_status": call.status, "label": label,
            "selector": selector, "error": call.error, "request": call.request,
            "excerpt": excerpt(fragment), "response_sha256": digest(call.raw),
        }
        key = digest(item)[:20]
        self.sources[key] = item
        return key


def refs(*parts):
    return list(dict.fromkeys(x for part in parts for x in (part if isinstance(part, (list, tuple)) else [part]) if x))


def redact_url(url):
    from urllib.parse import urlsplit, urlunsplit
    parsed = urlsplit(str(url))
    if parsed.hostname not in {"api.mainnet-beta.solana.com", "solana-rpc.publicnode.com",
                                "api.coingecko.com", "pro-api.coingecko.com", "api.geckoterminal.com",
                                "api.jup.ag", "transaction-v1.raydium.io"}:
        return f"{parsed.scheme}://{parsed.hostname}/[configured endpoint]"
    query = re.sub(r"(?i)((?:api[_-]?key|token|secret|authorization)=)[^&]+", r"\1[redacted]", parsed.query)
    return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, query, ""))
