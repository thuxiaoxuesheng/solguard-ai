import asyncio
from contextlib import asynccontextmanager, suppress
from decimal import Decimal
from typing import Annotated
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from solders.pubkey import Pubkey

from .actions import ACTION_CORS, build_action
from .agent_loop import Journal, dumps, watchdog
from .config import ASSETS, POLICY, PRESETS, ROOT, SOL, USDC, Settings
from .providers import Gateway
from .service import Guard


def pubkey(value):
    return str(Pubkey.from_string(value.strip()))


class Address(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str

    @field_validator("address")
    @classmethod
    def valid(cls, value):
        return pubkey(value)


class Swap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_mint: str = SOL
    output_mint: str = USDC
    amount: Decimal = Field(default=Decimal("0.1"), gt=0, max_digits=32, decimal_places=18, allow_inf_nan=False)

    @field_validator("input_mint", "output_mint")
    @classmethod
    def valid(cls, value):
        return pubkey(value)

    @model_validator(mode="after")
    def distinct(self):
        if self.input_mint == self.output_mint:
            raise ValueError("Input and output mints must differ.")
        return self


class Signer(BaseModel):
    account: str

    @field_validator("account")
    @classmethod
    def valid(cls, value):
        address = pubkey(value)
        if not Pubkey.from_string(address).is_on_curve():
            raise ValueError("A wallet signer must be on curve.")
        return address


class Draft(Signer):
    swap: Swap


def json_response(data, status=200, headers=None):
    return Response(dumps(data), status_code=status, media_type="application/json", headers=headers)


def create_app(settings=None, gateway=None):
    settings = settings or Settings.load()

    @asynccontextmanager
    async def lifespan(app):
        transport = gateway or Gateway(settings)
        app.state.guard = Guard(transport)
        app.state.journal = Journal(settings.data_dir / "agent.sqlite")
        task = asyncio.create_task(watchdog(app.state.guard, app.state.journal,
                                           [pubkey(x) for x in settings.wallets], settings.watch_seconds)) if settings.watch_seconds else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await transport.client.aclose()

    app = FastAPI(title="SolGuard AI", version="1.0.0", lifespan=lifespan)

    @app.middleware("http")
    async def action_headers(request: Request, call_next):
        action_path = request.url.path in {"/actions.json", "/api/actions/rebalance"}
        if action_path and request.method == "OPTIONS":
            return Response(status_code=204, headers=ACTION_CORS)
        result = await call_next(request)
        if action_path:
            result.headers.update(ACTION_CORS)
            result.headers["Cache-Control"] = "no-store"
        return result

    @app.get("/api/health")
    def health():
        return {"status": "ok", "network": "solana-mainnet", "watch_seconds": max(60, settings.watch_seconds) if settings.watch_seconds else 0,
                "replay": (settings.data_dir / "recorded_demo_snapshot.json").is_file(),
                "quote_router": "Jupiter" if settings.jupiter_key else "Raydium"}

    @app.get("/api/config")
    def public_config():
        return {"presets": PRESETS, "sol": SOL, "usdc": USDC, "policy": POLICY}

    @app.get("/api/policy")
    def policy():
        return POLICY

    @app.post("/api/audit")
    async def audit(body: Address):
        return json_response(await app.state.guard.audit(body.address))

    @app.post("/api/swap")
    async def swap(body: Swap):
        result, _ = await app.state.guard.swap(body.input_mint, body.output_mint, body.amount)
        return json_response(result)

    @app.get("/api/scout")
    async def scout():
        return json_response(await app.state.guard.scout())

    @app.get("/api/timeline")
    def timeline():
        return app.state.journal.recent()

    @app.get("/api/replay")
    def replay():
        path = settings.data_dir / "recorded_demo_snapshot.json"
        if not path.is_file():
            raise HTTPException(404, "No live run has been recorded yet.")
        return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-cache"})

    @app.get("/actions.json")
    def actions_manifest():
        return {"rules": [{"pathPattern": "/api/actions/rebalance", "apiPath": "/api/actions/rebalance"}]}

    @app.get("/api/actions/rebalance")
    def action_metadata(request: Request, swap: Annotated[Swap, Query()]):
        input_label = ASSETS.get(swap.input_mint, (swap.input_mint[:8] + "…",))[0]
        output_label = ASSETS.get(swap.output_mint, (swap.output_mint[:8] + "…",))[0]
        explicit_amount = "amount" in request.query_params
        query = urlencode({"input_mint": swap.input_mint, "output_mint": swap.output_mint})
        amount = str(swap.amount) if explicit_amount else "{amount}"
        label = f"Review {input_label} → {output_label}"
        link = {"type": "transaction", "label": label,
                "href": f"/api/actions/rebalance?{query}&amount={amount}"}
        if not explicit_amount:
            link["parameters"] = [{"name": "amount", "label": f"{input_label} to swap",
                                   "required": True, "type": "number", "min": 0}]
        return {
            "type": "action", "icon": settings.public_url + "/mark.svg",
            "title": f"SolGuard AI · {input_label} → {output_label}",
            "description": "Review a fresh Solana mainnet quote and simulate an unsigned swap before wallet approval.",
            "label": label, "links": {"actions": [link]},
        }

    @app.post("/api/actions/rebalance")
    async def action(body: Signer, swap: Annotated[Swap, Query()]):
        transaction, receipt, error = await build_action(app.state.guard, body.account, swap)
        if error:
            return json_response({"message": error}, 409)
        return {"type": "transaction", "transaction": transaction,
                "message": f'SolGuard ALLOW · minimum {receipt["minimum_output"]:g} output units. Review in your wallet.'}

    @app.post("/api/draft")
    async def draft(body: Draft):
        transaction, receipt, error = await build_action(app.state.guard, body.account, body.swap)
        if error:
            return json_response({"message": error, "receipt": receipt}, 409)
        return json_response({"type": "transaction", "transaction": transaction, "receipt": receipt,
                              "message": "Simulated unsigned swap is ready for signer review."})

    dist = ROOT / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")

    return app


app = create_app()
