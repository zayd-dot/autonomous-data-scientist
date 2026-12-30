"""Synthetic B2B/B2C sales warehouse with *planted* root causes.

Because we generate the data, we know exactly why revenue fell in H2 2025, which
lets the benchmark score analytical correctness instead of eyeballing reports.

Planted effects (all start on 2025-07-01):
  1. EMEA Enterprise churn  - ~45 % of EMEA Enterprise accounts stop buying.
  2. Electronics price hike - list prices +18 %, demand for Electronics falls ~40 %.
  3. Partner marketing cut  - Partner-channel spend -65 %, Partner orders drop.
Everything else (seasonality, growth trend, noise) behaves normally.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

SHOCK_DATE = date(2025, 7, 1)
START = date(2024, 1, 1)
END = date(2025, 12, 31)

REGIONS = ["North America", "EMEA", "APAC", "LATAM"]
REGION_P = [0.38, 0.32, 0.20, 0.10]
SEGMENTS = ["Enterprise", "SMB", "Consumer"]
SEGMENT_P = [0.15, 0.35, 0.50]
SEGMENT_RATE = {"Enterprise": 1.6, "SMB": 0.65, "Consumer": 0.22}  # orders / month
CHANNELS = ["Online", "Retail", "Partner"]
CHANNEL_P = {
    "Enterprise": [0.25, 0.10, 0.65],
    "SMB": [0.50, 0.20, 0.30],
    "Consumer": [0.65, 0.30, 0.05],
}
CATEGORIES = {
    # category: (n_products, price_low, price_high)
    "Electronics": (14, 180, 1600),
    "Furniture": (10, 120, 900),
    "Office Supplies": (16, 5, 60),
    "Software": (8, 99, 1200),
    "Accessories": (12, 15, 150),
}
CATEGORY_W = {
    "Enterprise": [0.34, 0.16, 0.12, 0.28, 0.10],
    "SMB": [0.30, 0.18, 0.22, 0.16, 0.14],
    "Consumer": [0.36, 0.12, 0.18, 0.06, 0.28],
}
PARTNER_BASE_SPEND = 120_000.0
PRICE_HIKE = 1.18
ELECTRONICS_DEMAND_FACTOR = 0.60
EMEA_ENTERPRISE_CHURN = 0.45
PARTNER_SPEND_CUT = 0.35  # spend multiplier after the cut

CATALOG = {
    "regions": {
        "_table": "Sales regions.",
        "region_id": "Primary key.",
        "region_name": "Region name (North America, EMEA, APAC, LATAM).",
    },
    "customers": {
        "_table": "One row per customer account.",
        "customer_id": "Primary key.",
        "company_name": "Account name.",
        "contact_name": "Primary contact person (PII).",
        "email": "Primary contact e-mail (PII).",
        "segment": "Enterprise, SMB or Consumer.",
        "region_id": "FK -> regions.region_id.",
        "signup_date": "Date the account was created.",
    },
    "products": {
        "_table": "Product catalogue.",
        "product_id": "Primary key.",
        "product_name": "Product name.",
        "category": "Electronics, Furniture, Office Supplies, Software, Accessories.",
        "base_list_price": "List price before 2025-07-01 price changes.",
    },
    "orders": {
        "_table": "Order headers.",
        "order_id": "Primary key.",
        "customer_id": "FK -> customers.customer_id.",
        "order_date": "Date the order was placed.",
        "channel": "Sales channel: Online, Retail or Partner.",
    },
    "order_items": {
        "_table": "Order lines. Line revenue = quantity * unit_price (unit_price is net of discount).",
        "order_id": "FK -> orders.order_id.",
        "line_no": "Line number within the order.",
        "product_id": "FK -> products.product_id.",
        "quantity": "Units ordered.",
        "list_price": "List price at time of order.",
        "discount_pct": "Discount applied, 0-1.",
        "unit_price": "Net price per unit actually charged.",
    },
    "marketing_spend": {
        "_table": "Monthly marketing spend by sales channel.",
        "month": "First day of the month.",
        "channel": "Online, Retail or Partner.",
        "spend": "Spend in USD.",
    },
}

_SYL = ["al", "be", "cor", "da", "en", "fi", "gor", "hel", "in", "jo", "ka", "lu", "mar",
        "no", "or", "pi", "qua", "ri", "sol", "ta", "ul", "ve", "wen", "xi", "yo", "zen"]
_SUFFIX = ["Systems", "Labs", "GmbH", "Group", "Industries", "Partners", "Logistics", "AG",
           "Solutions", "Works", "Holdings", "Digital"]
_FIRST = ["Anna", "Ben", "Chloe", "David", "Elif", "Farid", "Greta", "Hugo", "Ines", "Jonas",
          "Karim", "Lena", "Mateo", "Nora", "Omar", "Paula", "Rania", "Sven", "Tara", "Yusuf"]
_LAST = ["Schmidt", "Novak", "Rossi", "Haddad", "Kowalski", "Dubois", "Silva", "Jansen",
         "Moreau", "Svoboda", "Alami", "Fischer", "Garcia", "Berg", "Weber", "Costa"]


@dataclass
class SynthResult:
    tables: dict[str, pd.DataFrame]
    ground_truth: dict


def _months() -> list[date]:
    out, d = [], START
    while d <= END:
        out.append(d)
        d = date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    return out


def generate(seed: int = 7, n_customers: int = 2200) -> SynthResult:
    rng = np.random.default_rng(seed)

    regions = pd.DataFrame({"region_id": range(1, len(REGIONS) + 1), "region_name": REGIONS})

    # --- customers -----------------------------------------------------------
    seg = rng.choice(SEGMENTS, size=n_customers, p=SEGMENT_P)
    reg = rng.choice(len(REGIONS), size=n_customers, p=REGION_P) + 1
    signup_offsets = rng.integers(-540, 600, size=n_customers)  # days around START
    signup = [START + timedelta(days=int(o)) for o in signup_offsets]
    names = [
        f"{rng.choice(_SYL).title()}{rng.choice(_SYL)}{rng.choice(_SYL)} {rng.choice(_SUFFIX)}"
        for _ in range(n_customers)
    ]
    contacts = [f"{rng.choice(_FIRST)} {rng.choice(_LAST)}" for _ in range(n_customers)]
    customers = pd.DataFrame({
        "customer_id": range(1, n_customers + 1),
        "company_name": names,
        "contact_name": contacts,
        "email": [f"{c.split()[0].lower()}.{c.split()[1].lower()}{i}@example.com"
                  for i, c in enumerate(contacts, start=1)],
        "segment": seg,
        "region_id": reg,
        "signup_date": pd.to_datetime(signup).date,
    })
    emea_id = REGIONS.index("EMEA") + 1
    emea_ent = customers.index[(customers.segment == "Enterprise") & (customers.region_id == emea_id)]
    churned = set(
        customers.loc[rng.choice(emea_ent, size=int(len(emea_ent) * EMEA_ENTERPRISE_CHURN),
                                 replace=False), "customer_id"]
    )
    # each customer has a stable "size" multiplier (heavy tail) -> realistic concentration
    cust_size = rng.lognormal(mean=0.0, sigma=0.55, size=n_customers)

    # --- products ------------------------------------------------------------
    prows, pid = [], 1
    for cat, (n, lo, hi) in CATEGORIES.items():
        for k in range(n):
            prows.append({
                "product_id": pid,
                "product_name": f"{cat.split()[0]} {rng.choice(_SYL).title()}{rng.choice(_SYL)} {k + 1:02d}",
                "category": cat,
                "base_list_price": float(round(rng.uniform(lo, hi), 2)),
            })
            pid += 1
    products = pd.DataFrame(prows)
    cat_names = list(CATEGORIES)
    prods_by_cat = {c: products[products.category == c] for c in cat_names}

    # --- marketing spend -----------------------------------------------------
    months = _months()
    mrows = []
    for i, m in enumerate(months):
        season = 1.0 + 0.15 * (m.month in (10, 11)) - 0.08 * (m.month in (1, 2))
        for ch, base in (("Online", 90_000.0), ("Retail", 55_000.0), ("Partner", PARTNER_BASE_SPEND)):
            s = base * season * (1 + 0.006 * i) * rng.normal(1.0, 0.07)
            if ch == "Partner" and m >= SHOCK_DATE:
                s *= PARTNER_SPEND_CUT
            mrows.append({"month": m, "channel": ch, "spend": round(float(s), 2)})
    marketing = pd.DataFrame(mrows)
    partner_spend = {r.month: r.spend for r in marketing[marketing.channel == "Partner"].itertuples()}

    # --- orders --------------------------------------------------------------
    orows, irows, oid = [], [], 1
    for i, m in enumerate(months):
        n_days = (date(m.year + m.month // 12, m.month % 12 + 1, 1) - m).days
        season = 1.0 + 0.22 * (m.month in (11, 12)) - 0.10 * (m.month in (1, 2)) + 0.05 * (m.month == 9)
        trend = 1.0 + 0.012 * i
        after = m >= SHOCK_DATE
        # partner order survival depends on partner marketing spend (planted correlation)
        partner_keep = min(1.0, 0.35 + 0.65 * partner_spend[m] / (PARTNER_BASE_SPEND * (1 + 0.006 * i)))
        for c in customers.itertuples(index=False):
            if c.signup_date > m + timedelta(days=n_days - 1):
                continue
            if after and c.customer_id in churned:
                continue
            lam = SEGMENT_RATE[c.segment] * season * trend * cust_size[c.customer_id - 1]
            for _ in range(rng.poisson(lam)):
                ch = rng.choice(CHANNELS, p=CHANNEL_P[c.segment])
                if ch == "Partner" and rng.random() > partner_keep:
                    continue  # lost partner-sourced deal
                odate = m + timedelta(days=int(rng.integers(0, n_days)))
                if odate < c.signup_date:
                    odate = c.signup_date
                w = np.array(CATEGORY_W[c.segment], dtype=float)
                if after:
                    w[0] *= ELECTRONICS_DEMAND_FACTOR
                w /= w.sum()
                n_lines = int(rng.integers(1, 4 if c.segment != "Enterprise" else 6))
                lines = []
                for ln in range(1, n_lines + 1):
                    cat = cat_names[rng.choice(len(cat_names), p=w)]
                    p = prods_by_cat[cat].iloc[int(rng.integers(0, len(prods_by_cat[cat])))]
                    lp = p.base_list_price * (PRICE_HIKE if (after and cat == "Electronics") else 1.0)
                    q = int(rng.geometric(0.25 if c.segment == "Enterprise" else 0.6))
                    disc = float(np.clip(rng.normal(0.10 if c.segment == "Enterprise" else 0.04, 0.03), 0, 0.3))
                    lines.append({
                        "order_id": oid, "line_no": ln, "product_id": int(p.product_id),
                        "quantity": q, "list_price": round(float(lp), 2),
                        "discount_pct": round(disc, 3),
                        "unit_price": round(float(lp) * (1 - disc), 2),
                    })
                if not lines:
                    continue
                irows.extend(lines)
                orows.append({"order_id": oid, "customer_id": c.customer_id,
                              "order_date": odate, "channel": ch})
                oid += 1

    orders = pd.DataFrame(orows)
    items = pd.DataFrame(irows)
    for df, col in ((orders, "order_date"), (marketing, "month")):
        df[col] = pd.to_datetime(df[col]).dt.date

    tables = {
        "regions": regions, "customers": customers, "products": products,
        "orders": orders, "order_items": items, "marketing_spend": marketing,
    }
    gt = {
        "seed": seed,
        "shock_date": SHOCK_DATE.isoformat(),
        "planted_causes": [
            {"id": "emea_enterprise_churn", "description":
             f"{len(churned)} of {len(emea_ent)} EMEA Enterprise customers stopped ordering from 2025-07-01",
             "region": "EMEA", "segment": "Enterprise", "churned_customers": len(churned)},
            {"id": "electronics_price_hike", "description":
             f"Electronics list prices +{round((PRICE_HIKE - 1) * 100)}% from 2025-07-01; "
             f"demand weight x{ELECTRONICS_DEMAND_FACTOR}", "category": "Electronics",
             "price_change_pct": round((PRICE_HIKE - 1) * 100, 1)},
            {"id": "partner_marketing_cut", "description":
             f"Partner-channel marketing spend cut by {round((1 - PARTNER_SPEND_CUT) * 100)}% from 2025-07-01",
             "channel": "Partner", "spend_change_pct": round((PARTNER_SPEND_CUT - 1) * 100, 1)},
        ],
    }
    return SynthResult(tables=tables, ground_truth=gt)


def write_outputs(res: SynthResult, data_dir: str | Path = "data") -> None:
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "ground_truth.json").write_text(json.dumps(res.ground_truth, indent=2))
    (d / "catalog.json").write_text(json.dumps(CATALOG, indent=2))
