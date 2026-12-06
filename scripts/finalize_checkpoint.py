"""Publish completed capture sections without making any network requests."""
import argparse
import json

from backend.agent_loop import dumps
from backend.config import ROOT
from backend.evidence import refs, utc
from scripts.capture import save


def finalize(reason):
    checkpoint = ROOT / ".local" / "capture.checkpoint.json"
    data = json.loads(checkpoint.read_text())
    timeline = []
    evidence = {}
    for name in ("audit", "scout"):
        result = data[name]
        evidence.update(result["evidence"])
        subject = result.get("address", "Solana pool scout")
        calls = [(key, item) for key, item in result["evidence"].items() if item["provider"] != "SolGuard policy"]
        timestamps = [item["timestamp"] for _, item in calls]
        phases = [(min(timestamps), "observed", "Start of recorded observation.", [])]
        for name_, stage, label in [
            ("Solana mainnet RPC", "fetched_solana_rpc", "Mainnet RPC responses captured."),
            ("GeckoTerminal", "fetched_coingecko", "GeckoTerminal market responses captured."),
        ]:
            matching = [(key, item) for key, item in calls if item["provider"] == name_]
            if matching:
                phases.append((max(item["timestamp"] for _, item in matching), stage, label, [key for key, _ in matching]))
        phases.append((result["observed_at"], "evaluated_policy", "Recorded policy decisions produced.", result["sources"]))
        flagged = [pool for pool in result.get("pools", []) if pool["risk"]["decision"] != "ALLOW"]
        if result.get("decision") in {"WARN", "BLOCK"} or flagged:
            detail = f"{len(flagged)} pools flagged." if flagged else f'{result["decision"]} treasury policy decision.'
            phases.append((result["observed_at"], "alert", detail, refs(result["sources"], *[p["risk"]["sources"] for p in flagged])))
        for stamp, phase, detail, sources in sorted(phases, key=lambda phase: phase[0]):
            timeline.append({"id": len(timeline) + 1, "subject": subject, "phase": phase,
                             "timestamp": stamp, "detail": detail, "sources": sources})
    data["timeline"] = {"mode": "replay", "events": list(reversed(timeline)), "evidence": evidence,
                        "derived_from_receipts": True}
    data["captured_at"] = max(data[name]["observed_at"] for name in ("audit", "scout"))
    data["published_at"] = utc()
    data["capture_note"] = reason
    data["missing_sections"] = [name for name in ("swap", "large_swap") if name not in data]
    save(ROOT / "data" / "recorded_demo_snapshot.json", data)
    print(dumps({"captured_at": data["captured_at"], "timeline_events": len(timeline), "missing": data["missing_sections"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reason")
    finalize(parser.parse_args().reason)
