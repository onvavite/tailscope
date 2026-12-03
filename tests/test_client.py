"""Tests for the CoinGecko client: HTTP behaviour, caching, rate limiting and
response parsing, driven entirely by fixtures (no network)."""

import copy
import json
import os
import unittest

from tailscope.coingecko import CoinGeckoClient, CoinGeckoError, parse_pool_entry

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def load(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return json.load(handle)


class FakeFetch:
    """Scripted stand-in for the low-level HTTP call.

    Returns (status, body) from a list, records every (url, headers) pair and
    the monotonic time of each call.
    """

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.headers_seen = []

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        self.headers_seen.append(headers)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def trending_client(fetch):
    return CoinGeckoClient(
        fetch=fetch,
        cache_ttl_seconds=60.0,
        min_interval_seconds=0.0,
        now=lambda: 1000.0,
        sleep=lambda _: None,
    )


class TestHttpGet(unittest.TestCase):
    def test_get_caches_second_call(self):
        fetch = FakeFetch([(200, json.dumps({"data": [1, 2, 3]}))])
        client = trending_client(fetch)
        first = client.get("/onchain/networks/solana/trending_pools")
        second = client.get("/onchain/networks/solana/trending_pools")
        self.assertEqual(first, {"data": [1, 2, 3]})
        self.assertEqual(second, first)
        self.assertEqual(len(fetch.calls), 1)
        stats = client.cache_stats()
        self.assertEqual(stats["misses"], 1)
        self.assertEqual(stats["hits"], 1)

    def test_different_params_are_cached_separately(self):
        body = json.dumps({"data": []})
        fetch = FakeFetch([(200, body), (200, body)])
        client = trending_client(fetch)
        client.get("/path", params={"page": 1})
        client.get("/path", params={"page": 2})
        self.assertEqual(len(fetch.calls), 2)

    def test_get_raises_on_http_error(self):
        fetch = FakeFetch([(500, "server exploded")])
        client = trending_client(fetch)
        with self.assertRaises(CoinGeckoError) as ctx:
            client.get("/boom")
        self.assertEqual(ctx.exception.status, 500)
        self.assertEqual(ctx.exception.path, "/boom")

    def test_get_raises_on_network_error(self):
        import urllib.error

        fetch = FakeFetch([urllib.error.URLError("dns down")])
        client = trending_client(fetch)
        with self.assertRaises(CoinGeckoError) as ctx:
            client.get("/boom")
        self.assertEqual(ctx.exception.status, 0)

    def test_api_key_header_value(self):
        body = json.dumps({"data": []})
        fetch = FakeFetch([(200, body)])
        client = CoinGeckoClient(fetch=fetch, api_key="secret-key", sleep=lambda _: None)
        client.get("/path")
        self.assertEqual(fetch.headers_seen[0]["x-cg-pro-api-key"], "secret-key")

    def test_no_api_key_header_when_unset(self):
        body = json.dumps({"data": []})
        fetch = FakeFetch([(200, body)])
        client = trending_client(fetch)
        client.get("/path")
        self.assertNotIn("x-cg-pro-api-key", fetch.headers_seen[0])

    def test_min_interval_is_enforced(self):
        body = json.dumps({"data": []})
        fetch = FakeFetch([(200, body), (200, body)])
        slept = []
        client = CoinGeckoClient(
            fetch=fetch,
            min_interval_seconds=2.0,
            now=lambda: 100.0,  # frozen clock: always "too soon" after the first call
            sleep=slept.append,
        )
        client.get("/first")
        client.get("/second")
        self.assertEqual(slept, [2.0])

    def test_transient_http_error_is_not_cached(self):
        fetch = FakeFetch([(503, "unavailable"), (200, json.dumps({"data": [7]}))])
        client = trending_client(fetch)
        with self.assertRaises(CoinGeckoError):
            client.get("/flaky")
        result = client.get("/flaky")
        self.assertEqual(result, {"data": [7]})
        self.assertEqual(len(fetch.calls), 2)


class TestTokenLevelDegradation(unittest.TestCase):
    def test_token_detail_unauthorized_is_not_an_error(self):
        body = json.dumps(load("token_detail_401.json"))
        client = trending_client(FakeFetch([(401, body)]))
        self.assertIsNone(client.token_detail("SomeAddress"))

    def test_token_top_holders_unauthorized_returns_none(self):
        body = json.dumps(load("top_holders_401.json"))
        client = trending_client(FakeFetch([(401, body)]))
        self.assertIsNone(client.token_top_holders("SomeAddress"))

    def test_token_detail_analyst_shape_parsed(self):
        body = json.dumps(load("token_detail_analyst.json"))
        client = trending_client(FakeFetch([(200, body)]))
        detail = client.token_detail("F48FcVZSX7yj17mN8ig4GQKY6gM4QK3gzRgxTrTegam4")
        attrs = detail["data"]["attributes"]
        self.assertEqual(attrs["symbol"], "SMPL")
        self.assertEqual(attrs["top_holders_percentage"], 34.7)


class TestParsePoolEntry(unittest.TestCase):
    def test_parse_pool_entry_maps_public_fields(self):
        entry = load("trending_pools.json")["data"][0]
        snapshot = parse_pool_entry(entry, fetched_at="2026-12-03T10:00:00Z")
        self.assertEqual(snapshot.address, entry["relationships"]["base_token"]["data"]["id"].split("_", 1)[1])
        self.assertEqual(snapshot.symbol, "ALPHAX")
        self.assertAlmostEqual(snapshot.liquidity_usd, 72614.0377, places=3)
        self.assertAlmostEqual(snapshot.volume_24h_usd, 3007966.08866118, places=3)
        self.assertAlmostEqual(snapshot.price_change_24h, -82.529, places=3)
        self.assertEqual(snapshot.pool_created_at, "2026-12-01T23:17:45Z")
        self.assertEqual(snapshot.dex, "raydium")
        self.assertEqual(snapshot.source, "coingecko_onchain_public")

    def test_parse_pool_entry_tolerates_nulls(self):
        entry = load("new_pools.json")["data"][2]  # created with no pool_created_at
        snapshot = parse_pool_entry(entry, fetched_at="2026-12-03T10:00:00Z")
        self.assertIsNone(snapshot.pool_created_at)
        self.assertIsNone(snapshot.market_cap_usd)
        self.assertIsNone(snapshot.market_cap_usd)

    def test_parse_pool_entry_tolerates_garbage_numbers(self):
        entry = copy.deepcopy(load("trending_pools.json")["data"][0])
        attrs = entry["attributes"]
        attrs["reserve_in_usd"] = "not-a-number"
        attrs["volume_usd"]["h24"] = ""
        attrs["price_change_percentage"]["h24"] = None
        snapshot = parse_pool_entry(entry, fetched_at="2026-12-03T10:00:00Z")
        self.assertIsNone(snapshot.liquidity_usd)
        self.assertIsNone(snapshot.volume_24h_usd)
        self.assertIsNone(snapshot.price_change_24h)

    def test_parse_pool_entry_marks_holders_and_authorities_unverified(self):
        entry = load("trending_pools.json")["data"][0]
        snapshot = parse_pool_entry(entry, fetched_at="2026-12-03T10:00:00Z")
        self.assertIsNone(snapshot.top_holder_pct)
        self.assertIsNone(snapshot.top10_holder_pct)
        self.assertIsNone(snapshot.mint_authority_active)
        self.assertIsNone(snapshot.freeze_authority_active)


class TestSnapshotAssembly(unittest.TestCase):
    def scripted_client(self):
        trending = json.dumps(load("trending_pools.json"))
        new_pools = json.dumps(load("new_pools.json"))
        return trending_client(FakeFetch([(200, trending), (200, new_pools)]))

    def test_snapshots_deduplicate_by_pool_address(self):
        trending = json.dumps(load("trending_pools.json"))
        # the "new pools" body repeats the third trending pool address
        new_pools = json.dumps(load("new_pools.json"))
        pool_addr = load("trending_pools.json")["data"][0]["attributes"]["address"]
        client = trending_client(FakeFetch([(200, trending), (200, new_pools)]))
        snapshots = client.snapshots()
        addresses = [s.pool_address for s in snapshots]
        self.assertEqual(len(addresses), len(set(addresses)))
        self.assertIn(pool_addr, addresses)

    def test_snapshots_orders_trending_first(self):
        client = self.scripted_client()
        snapshots = client.snapshots()
        self.assertEqual(snapshots[0].symbol, "ALPHAX")
        self.assertGreaterEqual(len(snapshots), 2)

    def test_snapshot_for_token_matches_base_token_address(self):
        entry = load("trending_pools.json")["data"][0]
        address = entry["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
        client = self.scripted_client()
        snapshot = client.snapshot_for_token(address)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.address, address)

    def test_snapshot_for_token_is_case_insensitive(self):
        entry = load("trending_pools.json")["data"][0]
        address = entry["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
        client = self.scripted_client()
        self.assertIsNotNone(client.snapshot_for_token(address.upper()))

    def test_snapshot_for_token_unknown_returns_none(self):
        client = self.scripted_client()
        self.assertIsNone(client.snapshot_for_token("unknownAddressThatIsNotListed"))

    def test_snapshot_for_token_ignores_new_pools_when_disabled(self):
        entry = load("new_pools.json")["data"][0]
        address = entry["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
        trending = json.dumps(load("trending_pools.json"))
        client = trending_client(FakeFetch([(200, trending)]))
        self.assertIsNone(client.snapshot_for_token(address, include_new_pools=False))

    def test_snapshot_for_token_enriches_from_analyst_payload(self):
        # With a key configured, a pool-derived snapshot is enriched with the
        # fields the public plan omits (holders, authorities).
        address = "F48FcVZSX7yj17mN8ig4GQKY6gM4QK3gzRgxTrTegam4"
        trending = json.dumps(load("trending_pools.json"))
        new_pools = json.dumps(load("new_pools.json"))
        detail = json.dumps(load("token_detail_analyst.json"))
        client = CoinGeckoClient(
            fetch=FakeFetch([(200, trending), (200, new_pools), (200, detail)]),
            api_key="test-key",
            sleep=lambda _: None,
            min_interval_seconds=0.0,
            now=lambda: 1000.0,
        )
        snapshot = client.snapshot_for_token(address)
        self.assertAlmostEqual(snapshot.top_holder_pct, 34.7)
        self.assertAlmostEqual(snapshot.top10_holder_pct, 71.3)
        self.assertTrue(snapshot.mint_authority_active)
        self.assertFalse(snapshot.freeze_authority_active)
        self.assertEqual(snapshot.source, "coingecko_onchain_analyst")

    def test_snapshot_for_token_falls_back_to_token_endpoint_with_key(self):
        address = "NotInTrending1234567890NotInTrending1234"
        detail = json.dumps(load("token_detail_analyst.json"))
        client = CoinGeckoClient(
            fetch=FakeFetch(
                [
                    (200, json.dumps({"data": []})),  # trending: empty
                    (200, json.dumps({"data": []})),  # new pools: empty
                    (200, detail),  # token detail: hit
                ]
            ),
            api_key="test-key",
            sleep=lambda _: None,
            now=lambda: 1000.0,
        )
        snapshot = client.snapshot_for_token(address)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.symbol, "SMPL")
        self.assertAlmostEqual(snapshot.top_holder_pct, 34.7)


if __name__ == "__main__":
    unittest.main()