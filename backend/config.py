import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
SOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
MNDE = "MNDEFzGvMt87ueuHvVU9VcTqsAP5b3fTGPsHuuPA5ey"
MSOL = "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN22 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
STABLES = {USDC}
ASSETS = {SOL: ("SOL", "solana"), USDC: ("USDC", "usd-coin"), MNDE: ("MNDE", "marinade"), MSOL: ("mSOL", "msol")}
PRESETS = [
    {"label": "Marinade DAO", "address": "B56RWQGf9RFw7t8gxPzrRvk5VRmB5DoF94aLoJ25YtvG",
     "url": "https://docs.marinade.finance/the-mnde-token/#mnde-allocations-treasury-status"},
    {"label": "Marinade Labs", "address": "J5BEceL5z1EQ7JBqEFu4BfPN4PYCeQaW3GXrzXFfCzhs",
     "url": "https://docs.marinade.finance/the-mnde-token/#mnde-allocations-treasury-status"},
]
POLICY = {
    "version": "solguard-1.0", "max_concentration_pct": 45,
    "min_stable_pct": 20, "min_pool_usd": 50000, "warn_deviation_bps": 100,
    "block_deviation_bps": 300, "warn_depth_pct": 1, "block_depth_pct": 5,
    "slippage_bps": 50, "quote_ttl_seconds": 25, "market_ttl_seconds": 90,
    "rebalance_tranche_usd": 1000, "sol_fee_reserve": 0.02,
    "max_scout_pool_usd": 2_000_000, "scout_limit": 6, "scout_min_pool_usd": 10_000,
    "high_turnover_ratio": 10,
    "risk_points": {"MINT_UNVERIFIED": 50, "ACTIVE_MINT": 20, "ACTIVE_FREEZE": 40,
                    "TOKEN_2022_CONTROLS": 45, "THIN_LIQUIDITY": 25, "HIGH_TURNOVER": 15},
    "canonical_stable_mints": [USDC],
}


@dataclass(frozen=True)
class Settings:
    coingecko_key: str = ""
    demo_key: str = ""
    jupiter_key: str = ""
    rpc: str = "https://api.mainnet-beta.solana.com"
    proxy: str | None = None
    public_url: str = "http://127.0.0.1:8787"
    watch_seconds: int = 300
    wallets: tuple[str, ...] = (PRESETS[0]["address"],)
    paused_hosts: tuple[str, ...] = ()
    data_dir: Path = ROOT / "data"

    @classmethod
    def load(cls):
        load_dotenv(ROOT / ".env")
        return cls(
            coingecko_key=os.getenv("COINGECKO_API_KEY", ""),
            demo_key=os.getenv("COINGECKO_DEMO_API_KEY", ""),
            jupiter_key=os.getenv("JUPITER_API_KEY", ""),
            paused_hosts=tuple(x.strip() for x in os.getenv("SOLGUARD_PAUSED_HOSTS", "").split(",") if x.strip()),
            rpc=os.getenv("SOLANA_RPC_URL", cls.rpc),
            proxy=os.getenv("SOLGUARD_PROXY") or None,
            public_url=os.getenv("SOLGUARD_PUBLIC_URL", cls.public_url).rstrip("/"),
            watch_seconds=int(os.getenv("SOLGUARD_WATCH_SECONDS", "300")),
            wallets=tuple(x.strip() for x in os.getenv("SOLGUARD_WALLETS", "").split(",") if x.strip()) or cls.wallets,
        )
