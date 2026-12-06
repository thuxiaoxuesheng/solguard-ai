import asyncio
import json
import logging
import sqlite3
import uuid
from contextlib import closing
from decimal import Decimal

from .evidence import refs, utc

LOG = logging.getLogger(__name__)


def dumps(data, **options):
    def encode(value):
        if isinstance(value, Decimal):
            return str(value)
        raise TypeError(f"Unexpected JSON type: {type(value).__name__}")
    return json.dumps(data, default=encode, ensure_ascii=False, **options)


class Journal:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, run_id TEXT, subject TEXT, phase TEXT, timestamp TEXT,
                    detail TEXT, source_ids TEXT
                );
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, evidence TEXT
                );
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def event(self, run_id, subject, phase, detail, source_ids=()):
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO events (run_id, subject, phase, timestamp, detail, source_ids) VALUES (?, ?, ?, ?, ?, ?)",
                       (run_id, subject, phase, utc(), detail, dumps(source_ids)))
            db.execute("DELETE FROM events WHERE id <= (SELECT MAX(id) - 5000 FROM events)")
            db.execute("DELETE FROM runs WHERE NOT EXISTS (SELECT 1 FROM events WHERE run_id = runs.id)")

    def attach(self, run_id, evidence):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO runs VALUES (?, ?)", (run_id, dumps(evidence)))

    def recent(self, limit=30):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            run_ids = list(dict.fromkeys(row["run_id"] for row in rows))
            indexes = [db.execute("SELECT evidence FROM runs WHERE id = ?", (run,)).fetchone() for run in run_ids]
        events = [dict(row) for row in rows]
        used = set()
        for event in events:
            event["sources"] = json.loads(event.pop("source_ids"))
            used.update(event["sources"])
        evidence = {}
        for index in indexes:
            if index:
                evidence.update((k, v) for k, v in json.loads(index["evidence"]).items() if k in used)
        return {"mode": "live", "events": events, "evidence": evidence}


async def sweep(guard, journal, wallets):
    jobs = [(wallet, lambda event, address=wallet: guard.audit(address, event)) for wallet in wallets]
    jobs.append(("Solana pool scout", guard.scout))
    for subject, handler in jobs:
        run_id = uuid.uuid4().hex

        def event(phase, text, sources=()):
            journal.event(run_id, subject, phase, text, sources)

        event("observed", "Scheduled policy sweep started.")
        try:
            result = await handler(event)
            decision = result.get("decision")
            if decision is None:
                flagged = [row for row in result["pools"] if row["risk"]["decision"] != "ALLOW"]
                sources = refs(result["sources"], *[row["risk"]["sources"] for row in flagged])
                decision = "WARN" if flagged or not result["complete"] else "ALLOW"
                detail = f'{len(result["pools"])} pools screened. {len(flagged)} flagged.'
            else:
                sources = result["sources"]
                detail = f'Treasury decision {decision}. {result["priced_mints"]}/{result["total_mints"]} mints priced.'
            journal.attach(run_id, result["evidence"])
            event("evaluated_policy", detail, sources)
            proposal = result.get("proposal")
            if decision != "ALLOW" or proposal:
                event("alert", detail, sources)
            if proposal:
                if result.get("direct_signer"):
                    check, _ = await guard.swap(proposal["input_mint"], proposal["output_mint"], Decimal(proposal["amount"]))
                    journal.attach(run_id, {**result["evidence"], **check["evidence"]})
                    event("proposal" if check["decision"] == "ALLOW" else "alert",
                          f'Unsigned rebalance candidate | {check["decision"]} | {proposal["amount"]} input units. Live signer review required.',
                          refs(proposal["sources"], check["sources"]))
                else:
                    event("proposal", "Governance review candidate generated for this program-controlled treasury.",
                          proposal["sources"])
        except Exception:
            LOG.exception("Policy sweep failed")
            event("alert", "Sweep encountered an upstream or parsing error. See service logs.")


async def watchdog(guard, journal, wallets, seconds):
    while True:
        await sweep(guard, journal, wallets)
        await asyncio.sleep(max(60, seconds))
