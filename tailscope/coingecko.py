"""CoinGecko onchain API client.

Design notes
------------
* Standard library only (``urllib.request``), no third-party dependency.
* Every field that the public plan does not expose is reported as ``None`` and
  is therefore *unverified*, never guessed. See ``TAILSCOPE_STATUS`` in
  ``README.md`` / ``STATUS.md`` for the live endpoint audit.
* An in-memory TTL cache plus a soft rate limit keep us polite to the free
  public API: at most one upstream call per ``min_interval_seconds``.
* The low-level transport is injectable (``fetch``) so the tests never touch
  the network.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

BASE_URL = "https://api.coingecko.com/api/v3"
USER_AGENT = "TailScope/0.1 (Long Tail hackathon; CoinGecko API)"
SOURCE_PUBLIC = "coingecko_onchain_public"
SOURCE_ANALYST = "coingecko_onchain_analyst"
# Endpoints that answer 401 without an API key (Analyst plan only).
DEGRADED_STATUSES = (401, 403)


class CoinGeckoError(Exception):
    """Raised when CoinGecko cannot be reached or answers with an error."""

    def __init__(self, message: str, status: int = 0, path: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.path = path


def utc_now_iso() -> str:
    """Current UTC time as an ISO-8601 string ending in ``Z``."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_float(value) -> Optional[float]:
    """Parse a float, returning ``None`` for null/empty/garbage values."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _window(mapping, key) -> Optional[float]:
    """Read one window (``h24``) out of a nested dict, tolerating null."""
    if not isinstance(mapping, dict):
        return None
    return _to_float(mapping.get(key))


def _resource_id(relationships, kind) -> Optional[str]:
    """Read ``relationships[kind].data.id`` from a JSON:API entry."""
    if not isinstance(relationships, dict):
        return None
    node = relationships.get(kind)
    if not isinstance(node, dict):
        return None
    data = node.get("data")
    if not isinstance(data, dict):
        return None
    value = data.get("id")
    if not isinstance(value, str):
        return None
    # CoinGecko prefixes ids with the network, e.g. "solana_<address>".
    if "_" in value:
        return value.split("_", 1)[1]
    return value


@dataclass
class TokenSnapshot:
    """Normalised, plan-independent view of one Solana token/pool.

    ``None`` means "the public API does not provide this" - the scoring engine
    turns that into an explicit "not verified" rule instead of a guess.
    """

    address: str
    symbol: str
    name: str
    price_usd: Optional[float] = None
    liquidity_usd: Optional[float] = None
    volume_24h_usd: Optional[float] = None
    fdv_usd: Optional[float] = None
    market_cap_usd: Optional[float] = None
    price_change_24h: Optional[float] = None
    pool_created_at: Optional[str] = None
    pool_address: Optional[str] = None
    dex: Optional[str] = None
    top_holder_pct: Optional[float] = None
    top10_holder_pct: Optional[float] = None
    mint_authority_active: Optional[bool] = None
    freeze_authority_active: Optional[bool] = None
    source: str = SOURCE_PUBLIC
    fetched_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict:
        """Return the snapshot as a plain JSON-serialisable dict."""
        return {
            "address": self.address,
            "symbol": self.symbol,
            "name": self.name,
            "price_usd": self.price_usd,
            "liquidity_usd": self.liquidity_usd,
            "volume_24h_usd": self.volume_24h_usd,
            "fdv_usd": self.fdv_usd,
            "market_cap_usd": self.market_cap_usd,
            "price_change_24h": self.price_change_24h,
            "pool_created_at": self.pool_created_at,
            "pool_address": self.pool_address,
            "dex": self.dex,
            "top_holder_pct": self.top_holder_pct,
            "top10_holder_pct": self.top10_holder_pct,
            "mint_authority_active": self.mint_authority_active,
            "freeze_authority_active": self.freeze_authority_active,
            "source": self.source,
            "fetched_at": self.fetched_at,
        }


def parse_pool_entry(entry: dict, fetched_at: Optional[str] = None) -> TokenSnapshot:
    """Turn one CoinGecko pool entry into a ``TokenSnapshot``.

    Knows about every attribute the public plan returns for a Solana pool
    (``trending_pools`` / ``new_pools``) and nothing else: attribute names
    coming from paid-only endpoints are simply absent, which is exactly how
    the unverified rules ought to behave.
    """
    attrs = entry.get("attributes") or {}
    rels = entry.get("relationships") or {}
    label = attrs.get("name") or "unknown"
    # Pool labels look like "BASE / QUOTE"; the base side is the token we score.
    symbol = label.split("/")[0].strip() if "/" in label else label.strip()
    address = _resource_id(rels, "base_token") or attrs.get("address") or "unknown"
    return TokenSnapshot(
        address=str(address),
        symbol=symbol or "unknown",
        name=label,
        price_usd=_to_float(attrs.get("base_token_price_usd")),
        liquidity_usd=_to_float(attrs.get("reserve_in_usd")),
        volume_24h_usd=_window(attrs.get("volume_usd"), "h24"),
        fdv_usd=_to_float(attrs.get("fdv_usd")),
        market_cap_usd=_to_float(attrs.get("market_cap_usd")),
        price_change_24h=_window(attrs.get("price_change_percentage"), "h24"),
        pool_created_at=attrs.get("pool_created_at"),
        pool_address=attrs.get("address"),
        dex=_resource_id(rels, "dex"),
        # Not provided by the public plan:
        top_holder_pct=None,
        top10_holder_pct=None,
        mint_authority_active=None,
        freeze_authority_active=None,
        source=SOURCE_PUBLIC,
        fetched_at=fetched_at or utc_now_iso(),
    )


def _authority_flag(value) -> Optional[bool]:
    """CoinGecko returns an authority address or null; turn it into a bool."""
    if value is None:
        return False
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "false"):
        return False
    return True


def enrich_from_token_detail(snapshot: TokenSnapshot, detail: dict) -> TokenSnapshot:
    """Fill the fields the public plan omits using an Analyst-plan payload.

    Only fields present in the payload are written; anything missing stays
    ``None`` (still unverified) so the score keeps saying so.
    """
    data = detail.get("data") or {}
    attrs = data.get("attributes") or {}
    if attrs.get("address"):
        snapshot.address = str(attrs["address"])
    if attrs.get("symbol"):
        snapshot.symbol = str(attrs["symbol"])
    label = attrs.get("name")
    if isinstance(label, str) and label.strip():
        snapshot.name = label
    for attr_name, snapshot_name in (
        ("price_usd", "price_usd"),
        ("liquidity_usd", "liquidity_usd"),
        ("fdv_usd", "fdv_usd"),
        ("market_cap_usd", "market_cap_usd"),
    ):
        value = _to_float(attrs.get(attr_name))
        if value is not None:
            setattr(snapshot, snapshot_name, value)
    volume = _window(attrs.get("volume_usd"), "h24")
    if volume is not None:
        snapshot.volume_24h_usd = volume
    change = _window(attrs.get("price_change_percentage"), "h24")
    if change is not None:
        snapshot.price_change_24h = change
    top = _to_float(attrs.get("top_holders_percentage"))
    if top is not None:
        snapshot.top_holder_pct = top
    top10 = _to_float(attrs.get("top_10_holders_percentage"))
    if top10 is not None:
        snapshot.top10_holder_pct = top10
    if "mint_authority" in attrs:
        snapshot.mint_authority_active = _authority_flag(attrs.get("mint_authority"))
    if "freeze_authority" in attrs:
        snapshot.freeze_authority_active = _authority_flag(attrs.get("freeze_authority"))
    snapshot.source = SOURCE_ANALYST
    return snapshot


class CoinGeckoClient:
    """Thin CoinGecko wrapper: cache, soft rate limit, honest degradation."""

    def __init__(
        self,
        fetch: Optional[Callable[[str, dict, float], tuple]] = None,
        cache_ttl_seconds: float = 60.0,
        min_interval_seconds: float = 0.0,
        api_key: Optional[str] = None,
        timeout_seconds: float = 20.0,
        sleep: Optional[Callable[[float], None]] = None,
        now: Optional[Callable[[], float]] = None,
        base_url: str = BASE_URL,
    ):
        self.base_url = base_url
        self.api_key = api_key
        self.cache_ttl_seconds = cache_ttl_seconds
        self.min_interval_seconds = min_interval_seconds
        self.timeout_seconds = timeout_seconds
        self._fetch = fetch or self._default_fetch
        self._sleep = sleep or time.sleep
        self._now = now or time.monotonic
        self._cache: dict = {}  # key -> (fetched_at, payload)
        self._last_call: Optional[float] = None
        self.hits = 0
        self.misses = 0

    # ------------------------------------------------------------------ HTTP
    def _default_fetch(self, url: str, headers: dict, timeout: float) -> tuple:
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:  # error bodies carry a status block
            return exc.code, exc.read().decode("utf-8", "replace")
        except urllib.error.URLError as exc:
            raise CoinGeckoError(f"network error: {exc.reason}", status=0, path=url) from exc

    def get(self, path: str, params: Optional[dict] = None) -> dict:
        """GET one endpoint, honouring the cache and the soft rate limit."""
        cache_key = (path, tuple(sorted((params or {}).items())))
        cached = self._cache.get(cache_key)
        if cached is not None and (self._now() - cached[0]) < self.cache_ttl_seconds:
            self.hits += 1
            return cached[1]

        self._throttle()
        url = self.base_url + path
        if params:
            query = "&".join(f"{key}={params[key]}" for key in sorted(params))
            url += "?" + query
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if self.api_key:
            headers["x-cg-pro-api-key"] = self.api_key

        try:
            status, body = self._fetch(url, headers, self.timeout_seconds)
        except CoinGeckoError:
            raise
        except Exception as exc:  # noqa: BLE001 - one error type for callers
            raise CoinGeckoError(f"network error: {exc}", status=0, path=path) from exc
        self._last_call = self._now()
        payload = self._decode(body, status, path)
        self._cache[cache_key] = (self._now(), payload)
        self.misses += 1
        return payload

    @staticmethod
    def _decode(body: str, status: int, path: str) -> dict:
        """Parse a body, surfacing CoinGecko ``status`` error blocks as errors."""
        try:
            payload = json.loads(body)
        except (ValueError, TypeError) as exc:
            raise CoinGeckoError(
                f"non-JSON response ({status}): {body[:120]}", status=status, path=path
            ) from exc
        block = payload.get("status") if isinstance(payload, dict) else None
        if isinstance(block, dict) and block.get("error_code"):
            message = block.get("error_message") or f"HTTP {status}"
            raise CoinGeckoError(str(message), status=int(block.get("error_code") or status), path=path)
        if status >= 400:
            raise CoinGeckoError(f"HTTP {status}", status=status, path=path)
        return payload

    def _throttle(self) -> None:
        if not self.min_interval_seconds or self._last_call is None:
            return
        elapsed = self._now() - self._last_call
        remaining = self.min_interval_seconds - elapsed
        if remaining > 0:
            self._sleep(remaining)
            self._last_call = self._now()

    def cache_stats(self) -> dict:
        return {"hits": self.hits, "misses": self.misses, "size": len(self._cache)}

    # ------------------------------------------------------------- endpoints
    def trending_pools(self) -> list:
        data = self.get("/onchain/networks/solana/trending_pools")
        return data.get("data") or []

    def new_pools(self) -> list:
        data = self.get("/onchain/networks/solana/new_pools")
        return data.get("data") or []

    def token_detail(self, address: str) -> Optional[dict]:
        return self._optional_get(f"/onchain/networks/solana/tokens/{address}")

    def token_top_holders(self, address: str) -> Optional[list]:
        payload = self._optional_get(f"/onchain/networks/solana/tokens/{address}/top_holders")
        if payload is None:
            return None
        return payload.get("data") or []

    def token_pools(self, address: str) -> Optional[list]:
        payload = self._optional_get(f"/onchain/networks/solana/tokens/{address}/pools")
        if payload is None:
            return None
        return payload.get("data") or []

    def _optional_get(self, path: str) -> Optional[dict]:
        """Call an endpoint that the public plan refuses: never raise."""
        try:
            return self.get(path)
        except CoinGeckoError as exc:
            if exc.status in DEGRADED_STATUSES or exc.status == 404:
                return None
            raise

    # ------------------------------------------------------------- snapshots
    def snapshots(self, include_new_pools: bool = True) -> list:
        """Scoreable snapshots for trending (and optionally new) Solana pools.

        Deduplicated by pool address, trending entries first. A failure of the
        secondary ``new_pools`` call degrades to trending-only rather than
        failing the whole scan.
        """
        entries = list(self.trending_pools())
        if include_new_pools:
            try:
                entries.extend(self.new_pools())
            except CoinGeckoError:
                pass
        return self._parse_entries(entries)

    @staticmethod
    def _parse_entries(entries: list) -> list:
        fetched_at = utc_now_iso()
        seen = set()
        snapshots = []
        for entry in entries:
            attrs = entry.get("attributes") or {}
            key = attrs.get("address") or entry.get("id") or len(snapshots)
            if key in seen:
                continue
            seen.add(key)
            snapshots.append(parse_pool_entry(entry, fetched_at=fetched_at))
        return snapshots

    def snapshot_for_token(
        self, address: str, include_new_pools: bool = True
    ) -> Optional[TokenSnapshot]:
        """Pre-swap check: find one token by its Solana mint address.

        Looks in the trending/new pool lists first (free plan), then falls back
        to the token-level endpoints when an API key is configured. Unverified
        fields stay ``None``; the scorer labels them.
        """
        wanted = (address or "").strip().lower()
        for snapshot in self.snapshots(include_new_pools=include_new_pools):
            if snapshot.address.lower() == wanted:
                return self._maybe_enrich(snapshot, wanted)
        # Not in the trending lists: the token-level endpoint is the only way,
        # and `_snapshot_from_token_api` already applied the Analyst payload.
        return self._snapshot_from_token_api(wanted)

    def _maybe_enrich(self, snapshot, wanted):
        if snapshot is None:
            return None
        if not self.api_key:
            return snapshot
        detail = self.token_detail(snapshot.address or wanted)
        if detail:
            return enrich_from_token_detail(snapshot, detail)
        return snapshot

    def _snapshot_from_token_api(self, address: str) -> Optional[TokenSnapshot]:
        """Build a snapshot purely from the paid-only token endpoint.

        Only attempted when an API key is configured: without one the endpoint
        answers 401 and the call would be wasted traffic against the free tier.
        """
        if not self.api_key:
            return None
        detail = self.token_detail(address)
        if not detail:
            return None
        stub = TokenSnapshot(address=address, symbol="unknown", name="unknown")
        return enrich_from_token_detail(stub, detail)
