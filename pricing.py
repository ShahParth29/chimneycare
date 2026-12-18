"""
pricing.py — Single source of truth for ChimneyCare business name,
regular & offer pricing, and New Year Offer 2027 configuration.
"""

import os
from datetime import datetime, timezone

BUSINESS_NAME = "Shobhraj Enterprise Pvt Ltd"
OFFER_NAME = "New Year Offer 2027"
OFFER_HEADLINE = "New Year Offer 2027 — Limited-time offer"

CLEANING_SERVICES = {
    "normal_cleaning": {
        "key": "normal_cleaning",
        "name": "Normal Cleaning",
        "offer_price": 699.0,
        "regular_price": 750.0,
        "summary": "Standard filter wash, exterior wipe-down, and airflow check.",
    },
    "deep_cleaning": {
        "key": "deep_cleaning",
        "name": "Deep Cleaning",
        "offer_price": 1299.0,
        "regular_price": 1499.0,
        "summary": "Complete disassembly, chemical filter & blower degreasing, motor housing, oil tray, and duct cleaning.",
    },
}

AMC_CATALOG = [
    {
        "key": "basic_amc",
        "name": "Basic AMC",
        "legacy_tiers": ("basic amc", "basic care"),
        "duration_months": 12,
        "visits_included": 1,
        "offer_price": 1699.0,
        "regular_price": 1799.0,
        "description": "12-month AMC validity with 1 scheduled deep cleaning visit, filter wash, motor check, and grease trap cleaning.",
    },
    {
        "key": "standard_amc",
        "name": "Standard AMC",
        "legacy_tiers": ("standard amc", "standard protection"),
        "duration_months": 12,
        "visits_included": 2,
        "offer_price": 2399.0,
        "regular_price": 2499.0,
        "description": "12-month AMC validity with 2 scheduled cleaning visits, motor lubrication, duct inspection, and priority booking.",
    },
    {
        "key": "premium_amc",
        "name": "Premium AMC",
        "legacy_tiers": ("premium amc", "premium annual", "comprehensive annual"),
        "duration_months": 12,
        "visits_included": 4,
        "offer_price": 3199.0,
        "regular_price": 3299.0,
        "description": "12-month AMC validity with 4 quarterly deep cleanings, 1 emergency visit, priority support, and 10% off spare parts.",
    },
]


def get_offer_end_date() -> str | None:
    """Return configured offer end date string if set, otherwise None (never invented)."""
    raw = os.environ.get("NEW_YEAR_OFFER_2027_END_DATE", "").strip()
    return raw or None


def is_offer_active(now: datetime | None = None) -> bool:
    """
    Determine whether New Year Offer 2027 is currently active.
    Controlled by NEW_YEAR_OFFER_2027_ACTIVE (default: true) and optional
    NEW_YEAR_OFFER_2027_END_DATE (ISO date or datetime).
    """
    flag = os.environ.get("NEW_YEAR_OFFER_2027_ACTIVE", "true").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False

    end_raw = get_offer_end_date()
    if end_raw:
        try:
            current = now or datetime.now(timezone.utc)
            if len(end_raw) == 10:
                end_dt = datetime.fromisoformat(f"{end_raw}T23:59:59+00:00")
            else:
                end_dt = datetime.fromisoformat(end_raw.replace("Z", "+00:00"))
                if end_dt.tzinfo is None:
                    end_dt = end_dt.replace(tzinfo=timezone.utc)
            if current > end_dt:
                return False
        except ValueError:
            pass

    return True


def _price_payload(name: str, offer_price: float, regular_price: float, offer_active: bool) -> dict:
    active_price = offer_price if offer_active else regular_price
    savings = max(0.0, regular_price - offer_price) if offer_active else 0.0
    return {
        "name": name,
        "offer_price": offer_price,
        "regular_price": regular_price,
        "active_price": active_price,
        "offer_active": offer_active,
        "savings": savings,
    }


def get_cleaning_pricing(cleaning_key: str, now: datetime | None = None) -> dict:
    """Return pricing details for 'normal_cleaning' or 'deep_cleaning'."""
    key = cleaning_key if cleaning_key in CLEANING_SERVICES else "normal_cleaning"
    item = CLEANING_SERVICES[key]
    payload = _price_payload(item["name"], item["offer_price"], item["regular_price"], is_offer_active(now))
    payload["key"] = item["key"]
    payload["summary"] = item["summary"]
    return payload


def match_amc_catalog_entry(tier_name: str | None) -> dict | None:
    """Match a database AMC tier name to its canonical catalog entry."""
    if not tier_name:
        return None
    normalized = tier_name.strip().lower()
    for entry in AMC_CATALOG:
        if normalized == entry["name"].lower() or normalized in entry["legacy_tiers"]:
            return entry
    return None


def enrich_amc_plan(plan: dict, now: datetime | None = None) -> dict:
    """Return a copy of an AMC plan dict enriched with canonical offer/regular pricing."""
    enriched = dict(plan)
    offer_active = is_offer_active(now)
    entry = match_amc_catalog_entry(plan.get("tier"))

    if entry:
        offer_price = entry["offer_price"]
        regular_price = entry["regular_price"]
        display_name = entry["name"]
        validity_months = 12
    else:
        db_price = float(plan.get("price") or 0.0)
        offer_price = db_price
        regular_price = db_price
        display_name = plan.get("tier") or "AMC Plan"
        validity_months = int(plan.get("duration_months") or 12)

    pricing_info = _price_payload(display_name, offer_price, regular_price, offer_active)
    enriched.update({
        "display_name": display_name,
        "offer_price": pricing_info["offer_price"],
        "regular_price": pricing_info["regular_price"],
        "active_price": pricing_info["active_price"],
        "offer_active": offer_active,
        "savings": pricing_info["savings"],
        "validity_months": validity_months,
    })
    return enriched


def get_pricing_context(now: datetime | None = None) -> dict:
    """Build template-ready pricing and offer context."""
    offer_active = is_offer_active(now)
    return {
        "business_name": BUSINESS_NAME,
        "offer_name": OFFER_NAME,
        "offer_headline": OFFER_HEADLINE,
        "offer_active": offer_active,
        "offer_end_date": get_offer_end_date(),
        "cleaning_services": {
            k: get_cleaning_pricing(k, now=now) for k in ("normal_cleaning", "deep_cleaning")
        },
        "amc_catalog": [
            {
                **entry,
                **_price_payload(entry["name"], entry["offer_price"], entry["regular_price"], offer_active),
            }
            for entry in AMC_CATALOG
        ],
    }
