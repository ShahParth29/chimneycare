import os, logging
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from supabase_client import get_supabase_client, get_admin_client
from pricing import enrich_amc_plan, get_cleaning_pricing
from amc_utils import compute_amc_summaries
from utils import (
    login_required, generate_order_id, generate_booking_id, generate_service_id, sanitize_string,
    send_whatsapp_message, validate_email_strict, validate_phone_strict,
    validate_name_strict, validate_enum, validate_text_field
)

logger = logging.getLogger("chimneycare.services")
services_bp = Blueprint("services", __name__)

def _get_active_plans():
    try: return get_supabase_client().table("amc_plans").select("*").eq("active", True).order("duration_months").execute().data or []
    except Exception as e:
        logger.error(f"Error fetching AMC plans: {e}")
        return []

def _fetch_enriched_amc_plans() -> list[dict]:
    """Fetch active AMC plans and enrich them with centralized offer/regular pricing."""
    try:
        sb = get_supabase_client()
        plans = sb.table("amc_plans").select("*").eq("active", True).order("price").execute()
        return [enrich_amc_plan(p) for p in (plans.data or [])]
    except Exception as e:
        logger.error(f"Error fetching AMC plans: {e}")
        return []


@services_bp.route("/")
def landing():
    """Public landing page."""
    return render_template("index.html", amc_plans=_fetch_enriched_amc_plans())

@services_bp.route("/dashboard")
@login_required
def dashboard():
    user = session["user"]
    uid = user["id"]
    sb = get_admin_client()
    try:
        all_bookings_res = (
            sb.table("services")
            .select("*, amc_plans(*), technicians(*)")
            .eq("customer_id", uid)
            .order("created_at", desc=True)
            .execute()
        )
        all_bookings = all_bookings_res.data or []
        bookings_data = all_bookings[:5]
        amc_summaries = compute_amc_summaries(all_bookings)
        repair_jobs = (
            sb.table("repair_jobs")
            .select("*, technicians(*)")
            .eq("customer_id", uid)
            .order("created_at", desc=True)
            .limit(5)
            .execute()
        )
        orders = (
            sb.table("orders")
            .select("*, chimney_products(brand, model)")
            .eq("customer_id", uid)
            .order("created_at", desc=True)
            .limit(5)
            .execute()
        )
    except Exception as e:
        logger.error(f"Error loading dashboard for user {uid}: {e}")
        bookings_data = []
        amc_summaries = []
        repair_jobs = type("obj", (object,), {"data": []})()
        orders = type("obj", (object,), {"data": []})()

    return render_template(
        "dashboard.html",
        bookings=bookings_data,
        amc_summaries=amc_summaries,
        repair_jobs=repair_jobs.data or [],
        orders=orders.data or [],
    )


@services_bp.route("/services")
def services_index():
    """Display all available services — AMC plans and cleaning services."""
    return render_template("services/index.html", amc_plans=_fetch_enriched_amc_plans())


@services_bp.route("/services/amc")
def amc_plans():
    """Detailed AMC plan comparison page."""
    return render_template("services/amc.html", amc_plans=_fetch_enriched_amc_plans())

@services_bp.route("/services/book", methods=["GET", "POST"])
@login_required
def book_service():
    """Book a Normal Cleaning, Deep Cleaning, AMC Plan, or AMC Included Visit."""
    user = session["user"]
    admin_sb = get_admin_client()

    def _active_amc_summaries():
        try:
            res = (
                admin_sb.table("services")
                .select("*, amc_plans(*)")
                .eq("customer_id", user["id"])
                .order("created_at", desc=True)
                .execute()
            )
            return compute_amc_summaries(res.data or [])
        except Exception as exc:
            logger.error(f"Error loading AMC summaries for booking: {exc}")
            return []

    if request.method == "GET":
        amc_plans_list = _fetch_enriched_amc_plans()
        amc_summaries = _active_amc_summaries()
        raw_type = sanitize_string(request.args.get("type", "normal_cleaning"), max_len=30)
        if raw_type == "one_time":
            raw_type = "normal_cleaning"
        if raw_type not in ("normal_cleaning", "deep_cleaning", "amc", "amc_visit"):
            raw_type = "normal_cleaning"
        plan_id = sanitize_string(request.args.get("plan_id", ""), max_len=60)
        amc_ref = sanitize_string(request.args.get("amc_ref", ""), max_len=40)
        return render_template(
            "services/book.html",
            amc_plans=amc_plans_list,
            amc_summaries=amc_summaries,
            service_type=raw_type,
            plan_id=plan_id,
            amc_ref=amc_ref,
        )

    # ── POST: process booking ──
    service_type = sanitize_string(request.form.get("service_type", "normal_cleaning"), max_len=30)
    if service_type == "one_time":
        service_type = "normal_cleaning"
    plan_id = sanitize_string(request.form.get("plan_id", ""), max_len=60) or None
    amc_ref = sanitize_string(request.form.get("amc_ref", ""), max_len=40)
    notes = sanitize_string(request.form.get("notes", ""), max_len=900)

    is_valid_type, type_err = validate_enum(
        service_type,
        ["normal_cleaning", "deep_cleaning", "amc", "amc_visit"],
        "Service Type",
    )
    if not is_valid_type:
        flash(type_err, "error")
        return redirect(url_for("services.book_service"))

    db_type = "one_time"
    extra_confirmation = ""

    try:
        if service_type in ("normal_cleaning", "deep_cleaning"):
            cleaning_info = get_cleaning_pricing(service_type)
            labour_charge = cleaning_info["active_price"]
            plan_id = None
            notes = f"[{cleaning_info['name']}] {notes}".strip()
            extra_confirmation = f"Service: {cleaning_info['name']} (₹{labour_charge:,.0f})."
        elif service_type == "amc":
            if not plan_id:
                flash("Please select an AMC subscription plan.", "error")
                return redirect(url_for("services.book_service", type="amc"))
            import re
            if not re.match(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", plan_id):
                flash("Selected AMC plan is invalid.", "error")
                return redirect(url_for("services.book_service", type="amc"))
            plan_res = admin_sb.table("amc_plans").select("*").eq("id", plan_id).eq("active", True).execute()
            if not plan_res.data:
                flash("Selected AMC plan is invalid or inactive.", "error")
                return redirect(url_for("services.book_service", type="amc"))
            enriched_plan = enrich_amc_plan(plan_res.data[0])
            db_type = "amc"
            labour_charge = enriched_plan["active_price"]
            notes = f"[{enriched_plan['display_name']} | 12-Month Validity] {notes}".strip()
            extra_confirmation = (
                f"Plan: {enriched_plan['display_name']} (₹{labour_charge:,.0f}), "
                "valid for 12 months from today's booking date."
            )
        else:
            # Book an included service visit under an active AMC
            amc_summaries = _active_amc_summaries()
            target_amc = next((s for s in amc_summaries if s["order_id"] == amc_ref), None)
            if not target_amc:
                flash("Please select a valid AMC subscription.", "error")
                return redirect(url_for("services.book_service", type="amc_visit"))
            if target_amc["is_expired"]:
                flash(
                    f"AMC {amc_ref} expired on {target_amc['expiry_date']}. "
                    "New service bookings outside the 12-month validity period are not allowed. "
                    "Please contact support for exceptional admin review.",
                    "error",
                )
                return redirect(url_for("services.book_service", type="amc_visit"))
            if not target_amc["can_book_visit"]:
                flash(
                    f"All {target_amc['total_services']} included services for AMC {amc_ref} "
                    "have already been completed or scheduled.",
                    "error",
                )
                return redirect(url_for("services.book_service", type="amc_visit"))
            db_type = "cleaning"
            plan_id = target_amc["plan_id"]
            labour_charge = 0.0
            notes = f"[AMC_REF:{amc_ref}] {notes}".strip()
            extra_confirmation = f"AMC Visit under {amc_ref} ({target_amc['plan_name']})."

        order_id = generate_booking_id()
        service_id = generate_service_id()

        booking_data = {
            "customer_id": user["id"],
            "type": db_type,
            "plan_id": plan_id,
            "status": "confirmed",  # Instant confirmation (activation date = booking date)
            "labour_charge": labour_charge,
            "order_id": order_id,
            "service_id": service_id,
            "notes": notes,
        }

        result = admin_sb.table("services").insert(booking_data).execute()

        if result.data:
            whatsapp_number = user.get("phone", "")
            if whatsapp_number:
                send_whatsapp_message(
                    whatsapp_number,
                    f"ChimneyCare Booking Confirmed! Order ID: {order_id} | Service ID: {service_id}. "
                    f"{extra_confirmation} We will contact you within 24 hours to schedule your service visit."
                )

            flash(f"Booking confirmed! Order ID: {order_id} | Service ID: {service_id}", "success")
            return redirect(url_for("services.my_bookings"))
        flash("Unable to create booking at this time.", "error")
    except Exception as e:
        logger.error(f"Booking error for {user.get('id')}: {e}", exc_info=True)
        flash("An error occurred while creating your booking. Please try again.", "error")
    return redirect(url_for("services.book_service"))

@services_bp.route("/services/my-bookings")
@login_required
def my_bookings():
    """View all customer bookings and AMC validity tracking."""
    user = session["user"]
    sb = get_admin_client()

    try:
        result = (
            sb.table("services")
            .select("*, amc_plans(*), technicians(*)")
            .eq("customer_id", user["id"])
            .order("created_at", desc=True)
            .execute()
        )
        bookings_list = result.data if result.data else []
        amc_summaries = compute_amc_summaries(bookings_list)
    except Exception as e:
        logger.error(f"Error fetching bookings for user {user.get('id')}: {e}")
        bookings_list = []
        amc_summaries = []

    return render_template("services/my_bookings.html", bookings=bookings_list, amc_summaries=amc_summaries)


@services_bp.route("/about")
def about():
    """About ChimneyCare & Parent Company Shobhraj Enterprise Pvt Ltd."""
    return render_template("pages/about.html")

@services_bp.route("/contact")
def contact():
    if request.args.get("status") == "success": flash("Thank you for reaching out! Your message has been sent successfully.", "success")
    return render_template("pages/contact.html", web3forms_key=os.environ.get("WEB3FORMS_ACCESS_KEY") or "07fac542-1cfc-4794-bcd7-1a9a11ae9b2a")

@services_bp.route("/service-areas")
def service_areas(): return render_template("pages/service_areas.html")

@services_bp.route("/faq")
def faq(): return render_template("pages/faq.html")

@services_bp.route("/terms")
def terms(): return render_template("pages/terms.html")

@services_bp.route("/privacy")
def privacy(): return render_template("pages/privacy.html")
