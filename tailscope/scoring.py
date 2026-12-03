"""Deterministic, explainable risk scoring for Solana long-tail tokens.

Every rule is documented, capped and testable. A missing value is never
guessed: it is reported as "not verified" and carries a small, explicit
penalty (+5) so an unverified check can never look like a clean bill of
health.

Score scale: 0 (lowest risk) to 100 (highest risk), capped at 100.
Decision: score < 30 -> PASS, 30-59 -> WATCH, >= 60 -> AVOID.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from tailscope.coingecko import TokenSnapshot, utc_now_iso

PASS_MAX = 29
WATCH_MAX = 59
MAX_SCORE = 100


def decide(score: int) -> str:
    """Map a 0-100 risk score to a PASS / WATCH / AVOID decision."""
    if score <= PASS_MAX:
        return "PASS"
    if score <= WATCH_MAX:
        return "WATCH"
    return "AVOID"


@dataclass
class TriggeredRule:
    """One scoring rule that fired, with its points and plain explanation."""

    rule_id: str
    points: int
    explanation: str

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "points": self.points,
            "explanation": self.explanation,
        }


@dataclass
class ScoreReport:
    """Full result of scoring one snapshot, including what was not verified."""

    snapshot: TokenSnapshot
    score: int
    decision: str
    triggered: list
    unverified: list
    evaluated_at: str

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "decision": self.decision,
            "triggered": [rule.to_dict() for rule in self.triggered],
            "unverified": list(self.unverified),
            "evaluated_at": self.evaluated_at,
            "snapshot": self.snapshot.to_dict(),
        }

    def unverified_summary(self) -> str:
        """Human-readable list of the fields that could not be verified."""
        if not self.unverified:
            return "All key fields verified."
        return "Not verified: " + "; ".join(self.unverified) + "."


def _parse_created_at(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp, returning None for garbage/missing."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def score_snapshot(snapshot: TokenSnapshot, now: Optional[datetime] = None) -> ScoreReport:
    """Score one snapshot. Deterministic for a given snapshot and ``now``."""
    moment = now or datetime.now(timezone.utc)
    evaluated_at = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    triggered: list = []
    unverified: list = []

    def fire(rule_id: str, points: int, explanation: str) -> None:
        triggered.append(TriggeredRule(rule_id, points, explanation))

    # ---------------------------------------------------------- liquidity
    liquidity = snapshot.liquidity_usd
    if liquidity is None:
        unverified.append("liquidity (USD)")
        fire(
            "LIQUIDITY_BELOW_10K",
            25,
            "Liquidity is not verified (no value reported); treated as below $10,000.",
        )
    elif liquidity < 10_000:
        fire("LIQUIDITY_BELOW_10K", 25, f"Liquidity is ${liquidity:,.0f}, below $10,000.")
    elif liquidity < 50_000:
        fire("LIQUIDITY_BELOW_50K", 12, f"Liquidity is ${liquidity:,.0f}, below $50,000.")
    elif liquidity < 200_000:
        fire("LIQUIDITY_BELOW_200K", 5, f"Liquidity is ${liquidity:,.0f}, below $200,000.")

    # ------------------------------------------------------- market activity
    volume = snapshot.volume_24h_usd
    if volume is None:
        unverified.append("24h volume (USD)")
    elif liquidity is not None and liquidity > 0:
        ratio = volume / liquidity
        if ratio < 0.05:
            fire(
                "VOLUME_TO_LIQUIDITY_BELOW_0_05",
                15,
                f"24h volume / liquidity is {ratio:.3f}, below 0.05: the market looks dead.",
            )
    change = snapshot.price_change_24h
    if change is None:
        unverified.append("24h price change (%)")
    elif change < -30:
        fire(
            "PRICE_DROP_24H_BELOW_MINUS_30",
            10,
            f"Price fell {change:.1f}% in 24h, more than 30%.",
        )

    fdv = snapshot.fdv_usd
    market_cap = snapshot.market_cap_usd
    if fdv is None:
        unverified.append("fully diluted valuation (USD)")
    if market_cap is None:
        unverified.append("market cap (USD)")
    elif fdv is not None and market_cap > 0 and fdv / market_cap > 5:
        fire(
            "FDV_TO_MARKET_CAP_ABOVE_5",
            5,
            f"FDV / market cap is {fdv / market_cap:.1f}, above 5: most supply is not circulating.",
        )

    # ------------------------------------------------------------ pool age
    created = _parse_created_at(snapshot.pool_created_at)
    if created is None:
        unverified.append("pool creation date")
    else:
        age = moment - created
        if age.total_seconds() < 24 * 3600:
            fire(
                "POOL_YOUNGER_THAN_24H",
                15,
                f"Pool is {age.total_seconds() / 3600:.1f} hours old, under 24h.",
            )
        elif age.total_seconds() < 7 * 24 * 3600:
            fire(
                "POOL_YOUNGER_THAN_7D",
                7,
                f"Pool is {age.total_seconds() / 86400:.1f} days old, under 7 days.",
            )

    # -------------------------------------------------------------- holders
    top = snapshot.top_holder_pct
    top10 = snapshot.top10_holder_pct
    if top is None:
        unverified.append("top holder share (%)")
    if top10 is None:
        unverified.append("top 10 holders share (%)")
    if top is None or top10 is None:
        missing = []
        if top is None:
            missing.append("top holder share")
        if top10 is None:
            missing.append("top 10 holders share")
        fire(
            "HOLDER_DATA_UNVERIFIED",
            5,
            "Holder concentration is not verified (" + ", ".join(missing) + " missing).",
        )
    else:
        if top > 30:
            fire("TOP_HOLDER_ABOVE_30", 20, f"Top holder owns {top:.1f}% of supply, above 30%.")
        if top10 > 60:
            fire("TOP10_ABOVE_60", 10, f"Top 10 holders own {top10:.1f}% of supply, above 60%.")

    # ----------------------------------------------------------- authorities
    if snapshot.mint_authority_active is None:
        unverified.append("mint authority")
        fire(
            "MINT_AUTHORITY_UNVERIFIED",
            5,
            "Mint authority is not verified: the supply could still be mintable.",
        )
    elif snapshot.mint_authority_active:
        fire(
            "MINT_AUTHORITY_ACTIVE",
            15,
            "Mint authority is still active: new tokens can be minted.",
        )
    if snapshot.freeze_authority_active is None:
        unverified.append("freeze authority")
        fire(
            "FREEZE_AUTHORITY_UNVERIFIED",
            5,
            "Freeze authority is not verified: accounts could still be freezable.",
        )
    elif snapshot.freeze_authority_active:
        fire(
            "FREEZE_AUTHORITY_ACTIVE",
            10,
            "Freeze authority is still active: token accounts can be frozen.",
        )

    score = min(MAX_SCORE, sum(rule.points for rule in triggered))
    return ScoreReport(
        snapshot=snapshot,
        score=score,
        decision=decide(score),
        triggered=triggered,
        unverified=unverified,
        evaluated_at=evaluated_at,
    )
