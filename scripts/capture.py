"""Record real provider receipts. Resume completed sections against the same network settings."""
import argparse
import asyncio
import json
from decimal import Decimal

from backend.agent_loop import Journal, dumps, sweep
from backend.config import PRESETS, SOL, USDC, Settings
from backend.evidence import utc
from backend.providers import Gateway
from backend.service import Guard


def save(path, payload):
    temp = path.with_suffix(".tmp")
    temp.write_text(dumps(payload, indent=2) + "\n")
    temp.replace(path)


async def capture(fresh):
    settings = Settings.load()
    gateway = Gateway(settings)
    guard = Guard(gateway)
    local = settings.data_dir.parent / ".local"
    local.mkdir(exist_ok=True)
    checkpoint = local / "capture.checkpoint.json"
    capture_db = local / "capture.sqlite"
    address = PRESETS[0]["address"]
    jobs = {
        "audit": lambda: guard.audit(address),
        "scout": guard.scout,
        "swap": lambda: guard.swap(SOL, USDC, Decimal("1")),
        "large_swap": lambda: guard.swap(SOL, USDC, Decimal("100000")),
    }
    payload = json.loads(checkpoint.read_text()) if checkpoint.is_file() and not fresh else {
        "schema": 1, "mode": "replay", "started_at": utc(),
    }
    try:
        for name, job in jobs.items():
            if name in payload:
                print(f"Resume {name}", flush=True)
                continue
            print(f"Capture {name}", flush=True)
            value = await job()
            if isinstance(value, tuple):
                value = value[0]
            if gateway.gated:
                raise RuntimeError("Upstream gate encountered. Capture paused at checkpoint.")
            providers = {v["provider"] for v in value["evidence"].values() if v["http_status"] == 200}
            required = "Solana mainnet RPC" in providers and bool(providers & {"CoinGecko", "GeckoTerminal", "CoinGecko Pro", "CoinGecko Demo"})
            if not required:
                raise RuntimeError(f"{name} did not capture both market and chain evidence.")
            if (name == "audit" and not value["holdings"]) or (name == "scout" and not value["pools"]):
                raise RuntimeError(f"{name} returned an empty result.")
            if name in {"swap", "large_swap"} and not value["provider"]:
                raise RuntimeError(f"{name} has no executable quote.")
            payload[name] = {**value, "mode": "replay"}
            save(checkpoint, payload)
            print(f"Saved {name} | {len(value['evidence'])} evidence records | {value.get('decision', len(value.get('pools', [])))}",
                  flush=True)
        journal = Journal(capture_db)
        await sweep(guard, journal, [address])
        if gateway.gated:
            raise RuntimeError("Upstream gate encountered during watchdog sweep.")
        payload["timeline"] = {**journal.recent(), "mode": "replay"}
        payload["captured_at"] = utc()
        output = settings.data_dir / "recorded_demo_snapshot.json"
        save(output, payload)
        print(f"Saved {output.name} | {output.stat().st_size} bytes | {payload['captured_at']}", flush=True)
    finally:
        await gateway.client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fresh", action="store_true")
    asyncio.run(capture(parser.parse_args().fresh))
