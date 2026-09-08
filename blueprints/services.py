import os, logging
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from supabase_client import get_supabase_client, get_admin_client
from utils import login_required, generate_booking_id, generate_service_id, sanitize_string, send_whatsapp_message, validate_enum

logger = logging.getLogger("chimneycare.services")
services_bp = Blueprint("services", __name__)

def _get_active_plans():
    try: return get_supabase_client().table("amc_plans").select("*").eq("active", True).order("duration_months").execute().data or []
    except Exception as e:
        logger.error(f"Error fetching AMC plans: {e}")
        return []

@services_bp.route("/")
def landing(): return render_template("index.html", amc_plans=_get_active_plans())

@services_bp.route("/dashboard")
@login_required
def dashboard():
    uid = session["user"]["id"]
    sb = get_admin_client()
    try:
        bookings = sb.table("services").select("*, amc_plans(*), technicians(*)").eq("customer_id", uid).order("created_at", desc=True).limit(5).execute().data or []
        repairs = sb.table("repair_jobs").select("*, technicians(*)").eq("customer_id", uid).order("created_at", desc=True).limit(5).execute().data or []
        orders = sb.table("orders").select("*, chimney_products(brand, model)").eq("customer_id", uid).order("created_at", desc=True).limit(5).execute().data or []
    except Exception as e:
        logger.error(f"Dashboard load error for {uid}: {e}")
        bookings, repairs, orders = [], [], []
    return render_template("dashboard.html", bookings=bookings, repair_jobs=repairs, orders=orders)

@services_bp.route("/services")
def services_index(): return render_template("services/index.html", amc_plans=_get_active_plans())

@services_bp.route("/services/amc")
def amc_plans(): return render_template("services/amc.html", amc_plans=_get_active_plans())

@services_bp.route("/services/book", methods=["GET", "POST"])
@login_required
def book_service():
    if request.method == "GET":
        return render_template("services/book.html", amc_plans=_get_active_plans(), service_type=request.args.get("type", "one_time"), plan_id=request.args.get("plan_id", ""))

    stype = sanitize_string(request.form.get("service_type", "one_time"), 20)
    plan_id, notes = request.form.get("plan_id") or None, sanitize_string(request.form.get("notes", ""), 1000)
    valid, err = validate_enum(stype, ["one_time", "amc"], "Service Type")
    if not valid:
        flash(err, "error")
        return redirect(url_for("services.book_service"))
    if stype == "amc" and not plan_id:
        flash("Please select an AMC subscription plan.", "error")
        return redirect(url_for("services.book_service", type="amc"))

    oid, sid = generate_booking_id(), generate_service_id()
    user = session["user"]
    try:
        res = get_admin_client().table("services").insert({
            "customer_id": user["id"], "type": stype, "plan_id": plan_id, "status": "confirmed",
            "labour_charge": 0.0 if stype == "amc" else 299.0, "order_id": oid, "service_id": sid, "notes": notes
        }).execute()
        if res.data:
            if user.get("phone"):
                send_whatsapp_message(user["phone"], f"ChimneyCare Booking Confirmed! Order ID: {oid} | Service ID: {sid}. We will contact you within 24 hours.")
            flash(f"Booking confirmed! Order ID: {oid} | Service ID: {sid}", "success")
            return redirect(url_for("services.my_bookings"))
        flash("Unable to create booking at this time.", "error")
    except Exception as e:
        logger.error(f"Booking error for {user.get('id')}: {e}")
        flash("An error occurred while creating your booking.", "error")
    return redirect(url_for("services.book_service"))

@services_bp.route("/services/my-bookings")
@login_required
def my_bookings():
    try: b = get_admin_client().table("services").select("*, amc_plans(*), technicians(*)").eq("customer_id", session["user"]["id"]).order("created_at", desc=True).execute().data or []
    except Exception as e:
        logger.error(f"Fetch bookings error: {e}")
        b = []
    return render_template("services/my_bookings.html", bookings=b)

@services_bp.route("/about")
def about(): return render_template("pages/about.html")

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
