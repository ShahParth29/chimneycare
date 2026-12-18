"""
amc_utils.py — AMC 12-month validity, expiry calculation, and included-service tracking.
"""

import calendar
import re
from datetime import datetime, timezone

AMC_REF_PATTERN = re.compile(r"\[AMC_REF:([A-Za-z0-9-]+)\]")


def add_months(dt: datetime, months: int) -> datetime:
    """Add calendar months to a datetime, clamping day to month end (e.g. Feb 28/29)."""
    month_index = dt.month - 1 + months
    year = dt.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(dt.day, last_day)
    return dt.replace(year=year, month=month, day=day)


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def extract_amc_ref(notes: str | None) -> str | None:
    """Extract [AMC_REF:CC-BK-XXXXXX] from a service booking's notes."""
    if not notes:
        return None
    match = AMC_REF_PATTERN.search(notes)
    return match.group(1) if match else None


def compute_amc_summaries(bookings: list[dict], now: datetime | None = None) -> list[dict]:
    """
    Build AMC subscription summaries from a customer's service bookings.
    Activation date is the booking/confirmation date (`created_at`).
    """
    current = now or datetime.now(timezone.utc)
    amc_rows = [b for b in bookings if b.get("type") == "amc" and b.get("status") != "cancelled"]
    visit_rows = [b for b in bookings if b.get("type") == "cleaning" and b.get("status") != "cancelled"]

    summaries = []
    for amc in amc_rows:
        plan = amc.get("amc_plans") or {}
        duration_months = int(plan.get("duration_months") or 12)
        total_services = int(plan.get("visits_included") or 0)

        activation_dt = parse_iso_datetime(amc.get("created_at")) or current
        expiry_dt = add_months(activation_dt, duration_months)

        amc_order_id = amc.get("order_id", "")
        linked_visits = [
            v for v in visit_rows
            if extract_amc_ref(v.get("notes")) == amc_order_id
        ]

        completed_services = sum(1 for v in linked_visits if v.get("status") == "completed")
        scheduled_services = sum(
            1 for v in linked_visits if v.get("status") in ("pending", "confirmed", "in_progress")
        )
        remaining_services = max(0, total_services - completed_services)
        bookable_services = max(0, total_services - completed_services - scheduled_services)
        is_expired = current > expiry_dt
        can_book_visit = (not is_expired) and (bookable_services > 0)

        summaries.append({
            "id": amc.get("id"),
            "order_id": amc_order_id,
            "service_id": amc.get("service_id"),
            "plan_id": amc.get("plan_id"),
            "plan_name": plan.get("tier") or "AMC Plan",
            "duration_months": duration_months,
            "activation_date": activation_dt.strftime("%d %b %Y"),
            "expiry_date": expiry_dt.strftime("%d %b %Y"),
            "activation_iso": activation_dt.date().isoformat(),
            "expiry_iso": expiry_dt.date().isoformat(),
            "total_services": total_services,
            "completed_services": completed_services,
            "scheduled_services": scheduled_services,
            "remaining_services": remaining_services,
            "bookable_services": bookable_services,
            "is_expired": is_expired,
            "can_book_visit": can_book_visit,
            "status": "Expired" if is_expired else ("Completed" if remaining_services == 0 else "Active"),
        })

    return summaries
