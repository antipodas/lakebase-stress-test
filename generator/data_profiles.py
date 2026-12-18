"""Deterministic data profiles for the synthetic retail dataset.

Everything is derived from the master seed so a given (seed, mode) always
produces the same data. No real PII, handles, names and text are synthetic.

Distributions supported:
- uniform and Zipf key selection (for hot-key skew)
- multi-year timestamps with seasonality (Black Friday, sales periods)
- configurable null rates and variable text/JSONB sizes
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random
from dataclasses import dataclass, field

import numpy as np

# Synthetic vocabularies (neutral, not tied to any real brand).
_COLORS = ["Black", "White", "Navy", "Ecru", "Camel", "Olive", "Burgundy",
           "Grey", "Sand", "Ink", "Rust", "Sage", "Cream", "Slate"]
_SIZES = ["XS", "S", "M", "L", "XL", "XXL", "34", "36", "38", "40", "42", "44"]
_MATERIALS = ["Cotton", "Linen", "Wool", "Viscose", "Polyester", "Denim",
              "Leather", "Silk", "Cashmere", "Recycled Poly"]
_SEASONS = ["SS21", "AW21", "SS22", "AW22", "SS23", "AW23", "SS24", "AW24", "SS25", "AW25"]
_FAMILIES = ["Tops", "Bottoms", "Outerwear", "Dresses", "Knitwear", "Footwear",
             "Accessories", "Denim", "Activewear", "Basics"]
_STORE_TYPES = ["flagship", "standard", "outlet"]
_CHANNELS = ["online", "store", "app"]
_ORDER_STATUS = ["created", "paid", "shipped", "delivered", "cancelled", "returned"]
_PAY_METHODS = ["card", "paypal", "giftcard", "wallet"]
_PAY_STATUS = ["authorized", "captured", "declined", "refunded"]
_CARRIERS = ["SwiftPost", "GlobalEx", "MetroCourier", "AeroShip", "LocalDash"]
_SHIP_STATUS = ["pending", "in_transit", "delivered", "failed"]
_RETURN_REASONS = ["size", "quality", "changed_mind", "wrong_item", "late"]
_EVENT_TYPES = ["view", "add_to_cart", "search", "wishlist", "remove_from_cart", "share"]
_STORE_EVENTS = ["open", "close", "restock", "count", "incident", "promo_setup"]
_REVIEW_WORDS = ("great fit true to size lovely fabric fast delivery would buy "
                 "again comfortable stylish disappointed too small runs large "
                 "excellent quality value color slightly different photo perfect").split()


@dataclass
class Cardinalities:
    """Row counts per table for a given scale factor.

    The generator scales these to hit the byte target; the calibrator adjusts
    the largest tables and the calibration payload to land within tolerance.
    """
    brands: int = 40
    countries: int = 10          # seeded fixed
    regions: int = 120
    segments: int = 5            # seeded fixed
    suppliers: int = 2000
    categories: int = 800
    warehouses: int = 60
    stores: int = 8000
    customers: int = 20_000_000
    products: int = 2_000_000
    product_variants: int = 12_000_000   # ~6 variants/product
    promotions: int = 5000
    inventory: int = 40_000_000
    inventory_movements: int = 120_000_000
    orders: int = 120_000_000
    order_items: int = 360_000_000        # ~3 lines/order
    payments: int = 120_000_000
    shipments: int = 90_000_000
    returns: int = 18_000_000
    customer_events: int = 400_000_000
    product_reviews: int = 30_000_000
    store_events: int = 20_000_000
    benchmark_payloads: int = 10_000_000
    benchmark_hot_keys: int = 500

    def scaled(self, factor: float) -> "Cardinalities":
        """Return a copy with all large tables scaled by ``factor``.

        Fixed reference dimensions (countries, segments) are never scaled.
        Small masters scale gently (sqrt) so the model stays realistic while
        the fact tables carry the volume.
        """
        import math
        fixed = {"countries", "segments"}
        gentle = {"brands", "regions", "suppliers", "categories", "warehouses",
                  "stores", "promotions", "benchmark_hot_keys"}
        out = Cardinalities()
        for k, v in self.__dict__.items():
            if k in fixed:
                setattr(out, k, int(v))
            elif k in gentle:
                if factor < 1:
                    scaled = v * math.sqrt(max(factor, 1e-9))
                else:
                    scaled = v * (1 + math.log10(max(factor, 1.0)))
                setattr(out, k, int(max(v // 8, int(scaled))))
            else:
                setattr(out, k, int(max(1, int(v * factor))))
        return out


class DeterministicRNG:
    """Seeded RNG bundle: numpy for bulk, stdlib random for scalars.

    A per-table sub-seed keeps tables independent yet reproducible.
    """

    def __init__(self, master_seed: int, table: str = "") -> None:
        self._master = master_seed
        self._table = table
        sub = int(hashlib.sha256(f"{master_seed}:{table}".encode()).hexdigest()[:12], 16)
        self.seed = sub
        self.np = np.random.default_rng(sub)
        self.py = random.Random(sub)

    def reseed_for_offset(self, offset: int) -> None:
        """Re-seed both generators deterministically from (master, table, offset).

        The row builders consume RNG sequentially, so a load RESUMED from a
        checkpoint (offset > 0) would otherwise draw different values than a
        clean single-pass load, the resumed data would not be byte-identical.
        Re-seeding per batch by its start offset makes any batch reproducible
        regardless of where the load resumes. Builders that already derive from
        the row index (id = offset+i) are unaffected; those that draw per-row
        random attributes become resume-stable.
        """
        s = int(hashlib.sha256(f"{self._master}:{self._table}:{offset}".encode()).hexdigest()[:12], 16)
        self.np = np.random.default_rng(s)
        self.py = random.Random(s)


class ZipfSelector:
    """Zipf-weighted index selector over a population of size ``n``.

    Precomputes a CDF so a batch of picks is a single searchsorted call.
    Used for hot keys (contention) and skewed customer/product access.
    """

    def __init__(self, n: int, s: float, rng: np.random.Generator, cap: int = 100_000) -> None:
        self.n = n
        # Zipf over the top `cap` ranks (rest uniform tail) to keep it cheap.
        self.cap = min(n, cap)
        ranks = np.arange(1, self.cap + 1)
        weights = 1.0 / np.power(ranks, s)
        self.cdf = np.cumsum(weights) / weights.sum()
        self.rng = rng

    def pick(self, size: int) -> np.ndarray:
        u = self.rng.random(size)
        idx = np.searchsorted(self.cdf, u)          # 0..cap-1, hot end
        # Map a fraction to the uniform tail beyond cap.
        if self.n > self.cap:
            tail_mask = self.rng.random(size) < 0.3
            tail_vals = self.rng.integers(self.cap, self.n, size=size)
            idx = np.where(tail_mask, tail_vals, idx)
        return np.clip(idx, 0, self.n - 1)


@dataclass
class SeasonalClock:
    """Generates timestamps across a window with seasonal weighting."""
    start: dt.date
    end: dt.date
    sales_periods: list[str] = field(default_factory=list)
    peak_multiplier: float = 4.0

    def sample(self, rng: np.random.Generator, size: int) -> np.ndarray:
        """Return `size` unix-epoch-second timestamps, seasonally weighted."""
        total_days = (self.end - self.start).days
        # Base: uniform day, then bias toward sales-period months + Black Friday.
        days = rng.integers(0, total_days, size=size).astype(np.int64)
        base = int(dt.datetime(self.start.year, self.start.month, self.start.day).timestamp())
        secs = base + days * 86400 + rng.integers(0, 86400, size=size)
        # Bias: with some probability, snap into a sales month.
        if self.sales_periods:
            bias = rng.random(size) < 0.35
            if bias.any():
                pick = rng.integers(0, len(self.sales_periods), size=size)
                for i, sp in enumerate(self.sales_periods):
                    y, m = map(int, sp.split("-"))
                    sp_base = int(dt.datetime(y, m, 1).timestamp())
                    sel = bias & (pick == i)
                    secs[sel] = sp_base + rng.integers(0, 27 * 86400, size=sel.sum())
        return secs


def null_mask(rng: np.random.Generator, size: int, rate: float) -> np.ndarray:
    return rng.random(size) < rate


def variable_text(rng: random.Random, min_b: int, max_b: int) -> str:
    n = rng.randint(min_b, max_b)
    words = []
    ln = 0
    while ln < n:
        w = rng.choice(_REVIEW_WORDS)
        words.append(w)
        ln += len(w) + 1
    return " ".join(words)[:n]


# Exported vocab for the generator module.
VOCAB = {
    "colors": _COLORS, "sizes": _SIZES, "materials": _MATERIALS,
    "seasons": _SEASONS, "families": _FAMILIES, "store_types": _STORE_TYPES,
    "channels": _CHANNELS, "order_status": _ORDER_STATUS,
    "pay_methods": _PAY_METHODS, "pay_status": _PAY_STATUS,
    "carriers": _CARRIERS, "ship_status": _SHIP_STATUS,
    "return_reasons": _RETURN_REASONS, "event_types": _EVENT_TYPES,
    "store_events": _STORE_EVENTS, "review_words": _REVIEW_WORDS,
}
