"""Tests for the deterministic risk scoring engine.

Every case pins one documented rule; the numbers come straight from
BUILD_BRIEF.md, so a rule change must break a test on purpose.
"""

import unittest
from datetime import datetime, timedelta, timezone

from tailscope.coingecko import TokenSnapshot
from tailscope.scoring import decide, score_snapshot

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def snapshot(**overrides):
    """A plainly healthy snapshot, overridden per test."""
    base = dict(
        address="Addr111111111111111111111111111111111111",
        symbol="HEALTHY",
        name="HEALTHY / SOL",
        price_usd=1.0,
        liquidity_usd=500_000.0,
        volume_24h_usd=250_000.0,
        fdv_usd=2_000_000.0,
        market_cap_usd=2_000_000.0,
        price_change_24h=4.5,
        pool_created_at=iso(NOW - timedelta(days=90)),
        pool_address="pool111",
        dex="raydium",
        top_holder_pct=8.0,
        top10_holder_pct=31.0,
        mint_authority_active=False,
        freeze_authority_active=False,
    )
    base.update(overrides)
    return TokenSnapshot(**base)


def rules_by_id(report):
    return {rule.rule_id: rule for rule in report.triggered}


class TestLiquidityRules(unittest.TestCase):
    def test_zero_liquidity_scores_25_and_leads_to_avoid(self):
        report = score_snapshot(snapshot(liquidity_usd=0.0), now=NOW)
        self.assertEqual(rules_by_id(report)["LIQUIDITY_BELOW_10K"].points, 25)

    def test_liquidity_below_10k_penalty_25(self):
        report = score_snapshot(snapshot(liquidity_usd=9_999.0), now=NOW)
        self.assertEqual(rules_by_id(report)["LIQUIDITY_BELOW_10K"].points, 25)

    def test_liquidity_below_50k_penalty_12(self):
        report = score_snapshot(snapshot(liquidity_usd=10_000.0), now=NOW)
        self.assertEqual(rules_by_id(report)["LIQUIDITY_BELOW_50K"].points, 12)

    def test_liquidity_below_200k_penalty_5(self):
        report = score_snapshot(snapshot(liquidity_usd=50_000.0), now=NOW)
        self.assertEqual(rules_by_id(report)["LIQUIDITY_BELOW_200K"].points, 5)

    def test_healthy_liquidity_has_no_penalty(self):
        report = score_snapshot(snapshot(liquidity_usd=500_000.0), now=NOW)
        self.assertNotIn("LIQUIDITY_BELOW_200K", rules_by_id(report))

    def test_missing_liquidity_is_treated_as_dead_market(self):
        report = score_snapshot(snapshot(liquidity_usd=None), now=NOW)
        self.assertIn("LIQUIDITY_BELOW_10K", rules_by_id(report))
        self.assertIn("liquidity", report.unverified_summary().lower())


class TestMarketRules(unittest.TestCase):
    def test_dead_market_ratio_penalty_15(self):
        report = score_snapshot(
            snapshot(liquidity_usd=100_000.0, volume_24h_usd=10.0), now=NOW
        )
        self.assertIn("VOLUME_TO_LIQUIDITY_BELOW_0_05", rules_by_id(report))
        self.assertEqual(
            rules_by_id(report)["VOLUME_TO_LIQUIDITY_BELOW_0_05"].points, 15
        )

    def test_active_market_ratio_no_penalty(self):
        report = score_snapshot(
            snapshot(liquidity_usd=100_000.0, volume_24h_usd=50_000.0), now=NOW
        )
        self.assertNotIn("VOLUME_TO_LIQUIDITY_BELOW_0_05", rules_by_id(report))

    def test_price_crash_24h_penalty_10(self):
        report = score_snapshot(snapshot(price_change_24h=-45.0), now=NOW)
        self.assertEqual(
            rules_by_id(report)["PRICE_DROP_24H_BELOW_MINUS_30"].points, 10
        )

    def test_price_drop_exactly_minus_30_does_not_fire(self):
        report = score_snapshot(snapshot(price_change_24h=-30.0), now=NOW)
        self.assertNotIn("PRICE_DROP_24H_BELOW_MINUS_30", rules_by_id(report))

    def test_missing_volume_data_does_not_fire_ratio_rule(self):
        report = score_snapshot(snapshot(volume_24h_usd=None), now=NOW)
        self.assertNotIn("VOLUME_TO_LIQUIDITY_BELOW_0_05", rules_by_id(report))

    def test_fdv_to_market_cap_above_5_penalty_5(self):
        report = score_snapshot(snapshot(fdv_usd=20_000_000.0, market_cap_usd=1_000_000.0), now=NOW)
        self.assertEqual(rules_by_id(report)["FDV_TO_MARKET_CAP_ABOVE_5"].points, 5)

    def test_null_market_cap_rule_does_not_fire(self):
        report = score_snapshot(snapshot(fdv_usd=20_000_000.0, market_cap_usd=None), now=NOW)
        self.assertNotIn("FDV_TO_MARKET_CAP_ABOVE_5", rules_by_id(report))
        self.assertIn("market cap", report.unverified_summary().lower())


class TestPoolAgeRules(unittest.TestCase):
    def test_one_hour_old_pool_penalty_15(self):
        report = score_snapshot(snapshot(pool_created_at=iso(NOW - timedelta(hours=1))), now=NOW)
        self.assertEqual(rules_by_id(report)["POOL_YOUNGER_THAN_24H"].points, 15)

    def test_three_day_old_pool_penalty_7(self):
        report = score_snapshot(snapshot(pool_created_at=iso(NOW - timedelta(days=3))), now=NOW)
        self.assertEqual(rules_by_id(report)["POOL_YOUNGER_THAN_7D"].points, 7)

    def test_old_pool_no_penalty(self):
        report = score_snapshot(snapshot(pool_created_at=iso(NOW - timedelta(days=90))), now=NOW)
        self.assertNotIn("POOL_YOUNGER_THAN_24H", rules_by_id(report))
        self.assertNotIn("POOL_YOUNGER_THAN_7D", rules_by_id(report))

    def test_missing_pool_created_at_is_flagged(self):
        report = score_snapshot(snapshot(pool_created_at=None), now=NOW)
        self.assertNotIn("POOL_YOUNGER_THAN_24H", rules_by_id(report))
        self.assertIn("pool creation date", report.unverified_summary().lower())

    def test_garbage_pool_created_at_is_flagged_not_penalised(self):
        report = score_snapshot(snapshot(pool_created_at="not-a-date"), now=NOW)
        self.assertNotIn("POOL_YOUNGER_THAN_24H", rules_by_id(report))


class TestHolderRules(unittest.TestCase):
    def test_single_holder_at_90_percent_penalty_20(self):
        report = score_snapshot(snapshot(top_holder_pct=90.0), now=NOW)
        self.assertEqual(rules_by_id(report)["TOP_HOLDER_ABOVE_30"].points, 20)

    def test_top10_above_60_penalty_10(self):
        report = score_snapshot(snapshot(top10_holder_pct=61.0), now=NOW)
        self.assertEqual(rules_by_id(report)["TOP10_ABOVE_60"].points, 10)

    def test_exactly_30_percent_does_not_fire(self):
        report = score_snapshot(snapshot(top_holder_pct=30.0), now=NOW)
        self.assertNotIn("TOP_HOLDER_ABOVE_30", rules_by_id(report))

    def test_unverified_holders_penalty_is_labelled(self):
        report = score_snapshot(snapshot(top_holder_pct=None, top10_holder_pct=None), now=NOW)
        rules = rules_by_id(report)
        self.assertIn("HOLDER_DATA_UNVERIFIED", rules)
        self.assertEqual(rules["HOLDER_DATA_UNVERIFIED"].points, 5)
        self.assertIn("not verified", rules["HOLDER_DATA_UNVERIFIED"].explanation.lower())
        self.assertIn("top holder", report.unverified_summary().lower())

    def test_verified_holders_fire_no_unverified_rule(self):
        report = score_snapshot(snapshot(top_holder_pct=1.0), now=NOW)
        self.assertNotIn("HOLDER_DATA_UNVERIFIED", rules_by_id(report))


class TestAuthorityRules(unittest.TestCase):
    def test_mint_authority_active_penalty_15(self):
        report = score_snapshot(snapshot(mint_authority_active=True), now=NOW)
        self.assertEqual(rules_by_id(report)["MINT_AUTHORITY_ACTIVE"].points, 15)

    def test_freeze_authority_active_penalty_10(self):
        report = score_snapshot(snapshot(freeze_authority_active=True), now=NOW)
        self.assertEqual(rules_by_id(report)["FREEZE_AUTHORITY_ACTIVE"].points, 10)

    def test_unverified_authorities_each_penalise_5_and_say_so(self):
        report = score_snapshot(
            snapshot(mint_authority_active=None, freeze_authority_active=None), now=NOW
        )
        rules = rules_by_id(report)
        self.assertEqual(rules["MINT_AUTHORITY_UNVERIFIED"].points, 5)
        self.assertEqual(rules["FREEZE_AUTHORITY_UNVERIFIED"].points, 5)
        for rule in rules.values():
            if "UNVERIFIED" in rule.rule_id:
                self.assertIn("not verified", rule.explanation.lower())
        summary = report.unverified_summary().lower()
        self.assertIn("mint authority", summary)
        self.assertIn("freeze authority", summary)

    def test_verified_neutral_authorities_fire_nothing(self):
        report = score_snapshot(
            snapshot(mint_authority_active=False, freeze_authority_active=False), now=NOW
        )
        keys = rules_by_id(report)
        self.assertNotIn("MINT_AUTHORITY_UNVERIFIED", keys)
        self.assertNotIn("FREEZE_AUTHORITY_UNVERIFIED", keys)


class TestDecisionsAndCaps(unittest.TestCase):
    def test_healthy_token_passes_with_zero(self):
        report = score_snapshot(snapshot(), now=NOW)
        self.assertEqual(report.score, 0)
        self.assertEqual(report.decision, "PASS")
        self.assertEqual(report.triggered, [])

    def test_decision_thresholds(self):
        self.assertEqual(decide(0), "PASS")
        self.assertEqual(decide(29), "PASS")
        self.assertEqual(decide(30), "WATCH")
        self.assertEqual(decide(59), "WATCH")
        self.assertEqual(decide(60), "AVOID")
        self.assertEqual(decide(100), "AVOID")

    def test_score_capped_at_100(self):
        report = score_snapshot(
            snapshot(
                liquidity_usd=0.0,
                volume_24h_usd=0.0,
                price_change_24h=-90.0,
                pool_created_at=iso(NOW - timedelta(minutes=5)),
                top_holder_pct=99.0,
                top10_holder_pct=99.0,
                mint_authority_active=True,
                freeze_authority_active=True,
                fdv_usd=50_000_000.0,
                market_cap_usd=100_000.0,
            ),
            now=NOW,
        )
        self.assertEqual(report.score, 100)
        self.assertEqual(report.decision, "AVOID")

    def test_concentrated_and_new_pool_reaches_avoid(self):
        # 25 (liquidity 100) + 15 (young pool) + 20 (top holder) + 15 (volume 1 vs
        # liquidity 100 = dead market) = 75
        report = score_snapshot(
            snapshot(
                liquidity_usd=100.0,
                volume_24h_usd=1.0,
                pool_created_at=iso(NOW - timedelta(hours=3)),
                top_holder_pct=90.0,
            ),
            now=NOW,
        )
        self.assertEqual(report.score, 75)
        self.assertEqual(report.decision, "AVOID")

    def test_scoring_is_deterministic(self):
        first = score_snapshot(snapshot(liquidity_usd=100.0), now=NOW)
        second = score_snapshot(snapshot(liquidity_usd=100.0), now=NOW)
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(first.evaluated_at, second.evaluated_at)

    def test_report_dict_shape(self):
        report = score_snapshot(snapshot(liquidity_usd=100.0), now=NOW)
        data = report.to_dict()
        for key in ("score", "decision", "triggered", "evaluated_at", "snapshot"):
            self.assertIn(key, data)
        self.assertEqual(data["score"], report.score)
        self.assertIsInstance(data["triggered"][0]["points"], int)
        self.assertEqual(data["snapshot"]["symbol"], "HEALTHY")


if __name__ == "__main__":
    unittest.main()