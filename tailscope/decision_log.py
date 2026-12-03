"""Decision log: every scored token is journaled with its reasons.

The log is the product's memory. A judge can read exactly why TailScope
said PASS, WATCH or AVOID about a token, and export the whole journal as
JSON or CSV.
"""

from __future__ import annotations

import csv
import io
import json
from typing import Optional

from tailscope.coingecko import utc_now_iso
from tailscope.scoring import ScoreReport


class DecisionLog:
    """Append-only, in-memory journal of scoring decisions."""

    def __init__(self) -> None:
        self.entries: list = []

    def record(self, report: ScoreReport, note: str = "") -> dict:
        """Append one scored report and return the stored entry."""
        snapshot = report.snapshot
        entry = {
            "address": snapshot.address,
            "symbol": snapshot.symbol,
            "name": snapshot.name,
            "score": report.score,
            "decision": report.decision,
            "rules": [rule.to_dict() for rule in report.triggered],
            "unverified": list(report.unverified),
            "unverified_summary": report.unverified_summary(),
            "price_usd": snapshot.price_usd,
            "liquidity_usd": snapshot.liquidity_usd,
            "volume_24h_usd": snapshot.volume_24h_usd,
            "pool_address": snapshot.pool_address,
            "dex": snapshot.dex,
            "source": snapshot.source,
            "evaluated_at": report.evaluated_at,
            "logged_at": utc_now_iso(),
            "note": note,
        }
        self.entries.append(entry)
        return entry

    def __len__(self) -> int:
        return len(self.entries)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.entries, indent=indent)

    def to_csv(self) -> str:
        """One row per decision; rules flattened as rule_id:points pairs."""
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "evaluated_at",
                "symbol",
                "address",
                "score",
                "decision",
                "price_usd",
                "liquidity_usd",
                "volume_24h_usd",
                "rules",
                "unverified",
            ]
        )
        for entry in self.entries:
            rules = ";".join(
                f"{rule['rule_id']}:{rule['points']}" for rule in entry["rules"]
            )
            writer.writerow(
                [
                    entry["evaluated_at"],
                    entry["symbol"],
                    entry["address"],
                    entry["score"],
                    entry["decision"],
                    entry["price_usd"],
                    entry["liquidity_usd"],
                    entry["volume_24h_usd"],
                    rules,
                    ";".join(entry["unverified"]),
                ]
            )
        return buffer.getvalue()

    def latest(self, limit: Optional[int] = None) -> list:
        if limit is None:
            return list(self.entries)
        return list(self.entries[-limit:])
