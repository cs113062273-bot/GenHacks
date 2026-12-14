"""What Reflow knows about the Online Boutique checkout path, read from its source.

Topology: checkoutservice.PlaceOrder (src/checkoutservice/main.go) calls, in order,
cart.GetCart, then per cart item catalog.GetProduct and currency.Convert, then
shipping.GetQuote, currency.Convert (shipping cost), payment.Charge,
shipping.ShipOrder, cart.EmptyCart and email.SendOrderConfirmation. Every call is
sequential. A failed call aborts the order except EmptyCart and
SendOrderConfirmation, whose errors checkout ignores. Convert runs without the
order's deadline (context.TODO), the others inherit it.

Method semantics decide which mesh policies are safe, not the incident:
cache needs a pure read, hedging an idempotent call, asynchronous delivery a call
whose result checkout ignores and whose late arrival harms nothing. Retry is
offered only because the mesh retries nothing but its own refusals made before
forwarding: an error after forwarding has an unknown outcome and is never resent.

Planner versions. 1 produced the frozen plans of the first closed loop (66 runs);
it is kept unchanged so those plans replay exactly. 2 (the default) reads the
mesh's dispatch counters instead of inferring refusals from the status code,
treats forwarded errors as unknown outcomes that no retry repairs, shares cache
keys across item slots by request content and fills them only on success, never
offers a queue for EmptyCart, and names the fifth stress factor by what it does.
"""
from __future__ import annotations

from dataclasses import dataclass

ROUTE = {
    "GetCart": "cart", "EmptyCart": "cart", "GetProduct": "catalog", "Convert": "currency",
    "GetQuote": "shipping", "ShipOrder": "shipping", "Charge": "payment",
    "SendOrderConfirmation": "email",
}
# (method, per item?, fatal?) in call order.
TOPOLOGY = [
    ("GetCart", False, True),
    ("GetProduct", True, True),  # interleaved with Convert per item; order does not matter for timing
    ("Convert", True, True),
    ("GetQuote", False, True),
    ("Convert", False, True),
    ("Charge", False, True),
    ("ShipOrder", False, True),
    ("EmptyCart", False, False),
    ("SendOrderConfirmation", False, False),
]
PLANNER = 2

SEMANTICS = {
    # method: (pure read: cacheable, idempotent: hedgeable, result ignored: async-able)
    "GetCart": (False, True, False),
    "GetProduct": (True, True, False),
    "Convert": (True, True, False),
    "GetQuote": (False, True, False),
    "Charge": (False, False, False),
    "ShipOrder": (False, False, False),
    "EmptyCart": (False, True, True),
    "SendOrderConfirmation": (False, False, True),
}
# Planner 2: a late EmptyCart would empty a cart the same user has started to refill.
SEMANTICS_V2 = {**SEMANTICS, "EmptyCart": (False, True, False)}
PRODUCTS = 9          # src/productcatalogservice/products.json
# priceUsd of each product in the load generator's order, in cents. Convert's request is
# (amount, target currency), so products with one price share a cache key, and the
# 8.99 product shares it with the shipping quote (shippingservice quotes a flat 8.99).
PRICE_CENTS = [1999, 1899, 10999, 8999, 2499, 1899, 1849, 549, 899]
SHIPPING_CENTS = 899
CURRENCIES = 5        # what the load generator uses
MAX_ITEMS = 8         # distinct products per order, uniform 1..8

# Target: in every cart-size cohort, 95% of orders succeed within the client deadline.
DEADLINE_MS = 500.0
TARGET = 0.95
COHORTS = [("1-3 items", 1, 3), ("4-6 items", 4, 6), ("7-8 items", 7, 8)]
SECONDS = 40.0

# Stress box: five ways the incident can get worse, each 0..1, in 1/64 steps. The same
# operation is applied to the hidden injector (measurement) and to the fitted model
# (prediction); only the starting point differs.
@dataclass(frozen=True)
class Factor:
    key: str
    title: str
    kind: str          # rate | delay_p | scale | abort_p
    span: float
    routes: tuple[str, ...] = ()


FACTORS = [
    Factor("rate", "Order rate", "rate", 0.6),
    Factor("pay_share", "Share of slow payment calls", "delay_p", 0.12, ("payment",)),
    Factor("pay_slow", "Payment slowdown", "scale", 1.0, ("payment",)),
    Factor("pay_refuse", "Payment refusals", "abort_p", 0.04, ("payment",)),
    Factor("read_share", "Share of slow catalog, currency and shipping calls", "delay_p", 0.05,
           ("catalog", "currency", "shipping")),
]
# Planner 1 wrote this title into its frozen plans. The factor also slows ShipOrder, which
# shares the shipping route, so "reads" was wrong; the value and its effect are unchanged.
TITLE_V1 = {"read_share": "Share of slow reads (catalog, currency, shipping)"}
UNIT = 1 / 64


def shift(rate: float, faults: dict[str, dict], x: list[float]) -> tuple[float, dict[str, dict]]:
    """Apply a stress shift to {route: {delay_p, scale, abort_p}}; returns new copies."""
    out = {r: dict(f) for r, f in faults.items()}
    for f, v in zip(FACTORS, x):
        if not v:
            continue
        if f.kind == "rate":
            rate = rate * (1 + f.span * v)
            continue
        for r in f.routes:
            g = out.setdefault(r, {"delay_p": 0.0, "scale": 1.0, "abort_p": 0.0})
            if f.kind == "delay_p":
                g["delay_p"] = min(1.0, g["delay_p"] + f.span * v)
            elif f.kind == "abort_p":
                g["abort_p"] = min(1.0, g["abort_p"] + f.span * v)
            else:
                g["scale"] = g["scale"] * (1 + f.span * v)
    return rate, out


def describe(rate: float, x: list[float], version: int = PLANNER) -> list[str]:
    parts = []
    for f, v in zip(FACTORS, x):
        if not v:
            continue
        if f.kind == "rate":
            parts.append(f"order rate {rate:.0f} -> {rate * (1 + f.span * v):.1f}/s")
        elif f.kind == "scale":
            parts.append(f"payment delays x{1 + f.span * v:.2f}")
        else:
            title = TITLE_V1.get(f.key, f.title) if version == 1 else f.title
            what = "refused payment calls" if f.kind == "abort_p" else title.lower()
            parts.append(f"{what} +{100 * f.span * v:.1f} pt")
    return parts


# Actions: one per (method, policy) that the method's semantics allow, offered only for
# methods whose telemetry shows a degradation. Hedge delay: three times the method's
# fault-free p99, at least 10 ms.
COST = {"cache": 1, "async": 1, "retry": 1, "hedge": 2}


@dataclass(frozen=True)
class Action:
    kind: str
    method: str
    param: float = 0.0

    @property
    def route(self) -> str:
        return ROUTE[self.method]

    @property
    def cost(self) -> int:
        return COST[self.kind]

    @property
    def name(self) -> str:
        return {"cache": "cache", "async": "queue", "retry": "retry refused", "hedge": "hedge"}[self.kind] + " " + self.method

    @property
    def scope(self) -> str:
        """What the action does and does not cover, as the mesh implements it."""
        return {"cache": "serves a stored successful reply for identical request bytes",
                "async": "acknowledges at once and delivers in the background, best effort, not durable",
                "retry": "resends only after the mesh itself refused before forwarding; never after an "
                         "error from the service, whose outcome is unknown",
                "hedge": f"sends a second attempt after {self.param:g} ms; only for idempotent methods"}[self.kind]


def actions(degraded: dict[str, dict], hedge_ms: dict[str, float], version: int = PLANNER) -> list[Action]:
    """degraded: method -> {"delay": bool, "abort": bool} from the planner's fit. In planner 2
    "abort" means refusals the mesh made before forwarding, the only ones its retry resends."""
    out: list[Action] = []
    sem = SEMANTICS if version == 1 else SEMANTICS_V2
    for method in ROUTE:
        d = degraded.get(method)
        if not d:
            continue
        cacheable, idempotent, ignorable = sem[method]
        if ignorable:
            out.append(Action("async", method))
            continue
        if d["delay"] and cacheable:
            out.append(Action("cache", method))
        if d["delay"] and idempotent and not cacheable:
            out.append(Action("hedge", method, max(10.0, round(hedge_ms[method], 1))))
        if d["abort"]:
            out.append(Action("retry", method, 1))
    return out


def mask_actions(acts: list[Action], mask: int) -> list[Action]:
    return [a for i, a in enumerate(acts) if mask >> i & 1]


def mask_cost(acts: list[Action], mask: int) -> int:
    return sum(a.cost for a in mask_actions(acts, mask))


def policy(acts: list[Action], mask: int) -> dict[str, dict]:
    """Mesh policy JSON per route."""
    out: dict[str, dict] = {}
    for a in mask_actions(acts, mask):
        p = out.setdefault(a.route, {"cache": [], "hedge_ms": {}, "retry": {}, "async": []})
        if a.kind == "cache":
            p["cache"].append(a.method)
        elif a.kind == "async":
            p["async"].append(a.method)
        elif a.kind == "hedge":
            p["hedge_ms"][a.method] = a.param
        else:
            p["retry"][a.method] = int(a.param)
    return out


def cohort(k: int) -> int:
    for i, (_, lo, hi) in enumerate(COHORTS):
        if lo <= k <= hi:
            return i
    raise ValueError(k)
