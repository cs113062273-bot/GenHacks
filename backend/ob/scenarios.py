"""Harness side only: the injected incidents. The planner never imports this module.

Each incident is an Istio-style fault per route (share of delayed calls, lognormal
delay, share of refused connections) at a given order rate. They are constructed
incidents on a real system, not records of production outages.
"""

SCENARIOS = {
    "payment-email": {
        "title": "Payment provider and email relay slow",
        "rate": 20.0,
        "faults": {
            "payment": {"delay_p": 0.08, "delay_median_ms": 200, "delay_sigma": 0.4, "abort_p": 0.02},
            "email": {"delay_p": 0.30, "delay_median_ms": 250, "delay_sigma": 0.5},
            "catalog": {"delay_p": 0.03, "delay_median_ms": 120, "delay_sigma": 0.5},
            "currency": {"delay_p": 0.02, "delay_median_ms": 100, "delay_sigma": 0.5},
            "shipping": {"delay_p": 0.03, "delay_median_ms": 150, "delay_sigma": 0.5},
        },
    },
    "catalog-currency": {
        "title": "Catalog database and currency service slow, payment refusals",
        "rate": 20.0,
        "faults": {
            "catalog": {"delay_p": 0.14, "delay_median_ms": 120, "delay_sigma": 0.5},
            "currency": {"delay_p": 0.08, "delay_median_ms": 100, "delay_sigma": 0.5},
            "payment": {"delay_p": 0.03, "delay_median_ms": 150, "delay_sigma": 0.4, "abort_p": 0.03},
            "shipping": {"delay_p": 0.02, "delay_median_ms": 100, "delay_sigma": 0.5},
            "email": {"delay_p": 0.05, "delay_median_ms": 100, "delay_sigma": 0.5},
        },
    },
    "shipping-payment": {
        "title": "Shipping provider slow, long payment tail",
        "rate": 20.0,
        "faults": {
            "shipping": {"delay_p": 0.15, "delay_median_ms": 180, "delay_sigma": 0.5},
            "payment": {"delay_p": 0.10, "delay_median_ms": 220, "delay_sigma": 0.5, "abort_p": 0.01},
            "catalog": {"delay_p": 0.02, "delay_median_ms": 100, "delay_sigma": 0.5},
            "currency": {"delay_p": 0.02, "delay_median_ms": 80, "delay_sigma": 0.5},
            "email": {"delay_p": 0.10, "delay_median_ms": 150, "delay_sigma": 0.5},
        },
    },
}
