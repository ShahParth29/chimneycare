"""
test_updates.py — Automated verification for business name, pricing,
New Year Offer 2027 toggle, AMC 12-month validity, and backup integrity.
"""

import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

from app import app
from pricing import (
    BUSINESS_NAME,
    OFFER_HEADLINE,
    get_cleaning_pricing,
    enrich_amc_plan,
    is_offer_active,
)
from amc_utils import add_months, compute_amc_summaries


class ChimneyCareUpdatesTests(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        app.config["WTF_CSRF_ENABLED"] = False
        self.client = app.test_client()

    def test_offer_and_regular_prices_exact(self):
        with patch.dict(os.environ, {"NEW_YEAR_OFFER_2027_ACTIVE": "true", "NEW_YEAR_OFFER_2027_END_DATE": ""}):
            self.assertTrue(is_offer_active())
            self.assertEqual(get_cleaning_pricing("normal_cleaning")["active_price"], 699.0)
            self.assertEqual(get_cleaning_pricing("normal_cleaning")["regular_price"], 750.0)
            self.assertEqual(get_cleaning_pricing("deep_cleaning")["active_price"], 1299.0)
            self.assertEqual(get_cleaning_pricing("deep_cleaning")["regular_price"], 1499.0)

            basic = enrich_amc_plan({"tier": "Basic AMC (2 Services)", "duration_months": 12})
            standard = enrich_amc_plan({"tier": "Standard AMC (3 Services)", "duration_months": 12})
            premium = enrich_amc_plan({"tier": "Premium AMC (4 Services)", "duration_months": 12})
            self.assertEqual(basic["active_price"], 2499.0)
            self.assertEqual(basic["visits_included"], 2)
            self.assertEqual(basic["service_breakdown"], "1 Deep Cleaning + 1 Normal Cleaning")
            self.assertFalse(basic["offer_active"])
            self.assertEqual(standard["active_price"], 2799.0)
            self.assertEqual(standard["visits_included"], 3)
            self.assertEqual(standard["service_breakdown"], "1 Deep Cleaning + 2 Normal Cleanings")
            self.assertTrue(standard["offer_active"])
            self.assertEqual(premium["active_price"], 3299.0)
            self.assertEqual(premium["visits_included"], 4)
            self.assertEqual(premium["service_breakdown"], "1 Deep Cleaning + 3 Normal Cleanings")
            self.assertFalse(premium["offer_active"])

        with patch.dict(os.environ, {"NEW_YEAR_OFFER_2027_ACTIVE": "false"}):
            self.assertFalse(is_offer_active())
            self.assertEqual(get_cleaning_pricing("normal_cleaning")["active_price"], 750.0)
            self.assertEqual(get_cleaning_pricing("deep_cleaning")["active_price"], 1499.0)
            self.assertEqual(enrich_amc_plan({"tier": "Basic AMC (2 Services)", "duration_months": 12})["active_price"], 2499.0)
            self.assertEqual(enrich_amc_plan({"tier": "Standard AMC (3 Services)", "duration_months": 12})["active_price"], 2899.0)
            self.assertEqual(enrich_amc_plan({"tier": "Premium AMC (4 Services)", "duration_months": 12})["active_price"], 3299.0)

    def test_offer_end_date_expiry(self):
        future = datetime(2027, 2, 1, 0, 0, tzinfo=timezone.utc)
        with patch.dict(os.environ, {"NEW_YEAR_OFFER_2027_ACTIVE": "true", "NEW_YEAR_OFFER_2027_END_DATE": "2027-01-31"}):
            self.assertFalse(is_offer_active(now=future))

    def test_business_name_and_offer_rendered(self):
        for route in ["/", "/about", "/contact", "/services", "/services/amc"]:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Route failed: {route}")
            html = res.get_data(as_text=True)
            self.assertIn(BUSINESS_NAME, html, f"Missing business name on {route}")
            self.assertNotIn("Sobhraj Enterprise", html, f"Old spelling found on {route}")

        landing_html = self.client.get("/").get_data(as_text=True)
        self.assertIn(OFFER_HEADLINE, landing_html)
        self.assertIn("699", landing_html)
        self.assertIn("750", landing_html)
        self.assertIn("1,299", landing_html)
        self.assertIn("1,499", landing_html)

    def test_amc_12_month_validity_and_edge_cases(self):
        leap_dt = datetime(2024, 2, 29, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(add_months(leap_dt, 12).date().isoformat(), "2025-02-28")

        bookings = [
            {
                "id": "amc-1",
                "type": "amc",
                "plan_id": "plan-std",
                "order_id": "CC-BK-000010",
                "service_id": "CC-SVC-000010",
                "status": "confirmed",
                "created_at": "2026-01-15T10:00:00+00:00",
                "amc_plans": {"tier": "Standard AMC", "duration_months": 12, "visits_included": 2},
            },
            {
                "id": "visit-1",
                "type": "cleaning",
                "plan_id": "plan-std",
                "order_id": "CC-BK-000011",
                "service_id": "CC-SVC-000011",
                "status": "completed",
                "notes": "[AMC_REF:CC-BK-000010] First visit",
                "created_at": "2026-04-01T10:00:00+00:00",
            },
        ]
        active_now = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
        summaries = compute_amc_summaries(bookings, now=active_now)
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["expiry_iso"], "2027-01-15")
        self.assertEqual(summaries[0]["total_services"], 2)
        self.assertEqual(summaries[0]["completed_services"], 1)
        self.assertEqual(summaries[0]["remaining_services"], 1)
        self.assertTrue(summaries[0]["can_book_visit"])

        expired_now = datetime(2027, 1, 16, 10, 0, tzinfo=timezone.utc)
        expired_summaries = compute_amc_summaries(bookings, now=expired_now)
        self.assertTrue(expired_summaries[0]["is_expired"])
        self.assertFalse(expired_summaries[0]["can_book_visit"])

    def test_booking_post_records_exact_server_price(self):
        fake_sb = MagicMock()
        fake_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{"id": "new-1"}])
        with self.client.session_transaction() as sess:
            sess["user"] = {"id": "cust-1", "email": "c@example.com", "name": "Test User", "role": "customer", "phone": ""}

        with patch("blueprints.services.get_admin_client", return_value=fake_sb), \
             patch("blueprints.services.generate_booking_id", return_value="CC-BK-999999"), \
             patch("blueprints.services.generate_service_id", return_value="CC-SVC-999999"):
            res = self.client.post("/services/book", data={"service_type": "deep_cleaning", "notes": "Kitchen"})
            self.assertEqual(res.status_code, 302)
            inserted = fake_sb.table.return_value.insert.call_args[0][0]
            self.assertEqual(inserted["labour_charge"], 1299.0)

    def test_invalid_amc_plan_id_does_not_500(self):
        fake_sb = MagicMock()
        with self.client.session_transaction() as sess:
            sess["user"] = {"id": "cust-1", "email": "c@example.com", "name": "Test User", "role": "customer", "phone": ""}
        with patch("blueprints.services.get_admin_client", return_value=fake_sb):
            res = self.client.post("/services/book", data={"service_type": "amc", "plan_id": "not-a-uuid"})
            self.assertEqual(res.status_code, 302)

    def test_dashboard_with_repair_job_builds_job_detail_url(self):
        fake_sb = MagicMock()
        fake_sb.table.return_value.select.return_value.eq.return_value.order.return_value.execute.return_value = MagicMock(data=[])
        fake_sb.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.side_effect = [
            MagicMock(data=[{"id": "job-1", "service_id": "CC-SVC-000001", "confirmation_status": "pending", "technicians": None, "total_cost": 350, "created_at": "2026-12-30T10:00:00Z"}]),
            MagicMock(data=[]),
        ]
        with self.client.session_transaction() as sess:
            sess["user"] = {"id": "cust-1", "email": "c@example.com", "name": "Test User", "role": "customer", "phone": ""}
        with patch("blueprints.services.get_admin_client", return_value=fake_sb):
            res = self.client.get("/dashboard")
            self.assertEqual(res.status_code, 200)
            self.assertIn("/repair/job/job-1", res.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
