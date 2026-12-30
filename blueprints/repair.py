import logging
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from supabase_client import get_supabase_client, get_admin_client
from utils import login_required, generate_service_id, sanitize_string, send_whatsapp_message, validate_text_field

logger = logging.getLogger("chimneycare.repair")
repair_bp = Blueprint("repair", __name__)

def _get_parts():
    try: return get_supabase_client().table("repair_parts").select("*").eq("in_stock", True).order("name").execute().data or []
    except Exception as e:
        logger.error(f"Error loading parts: {e}")
        return []

@repair_bp.route("/repair")
def repair_index():
    parts = _get_parts()
    categories = {}
    for p in parts: categories.setdefault(p.get("category", "General"), []).append(p)
    return render_template("repair/index.html", parts=parts, categories=categories)

@repair_bp.route("/repair/parts")
def parts_catalogue():
    search = sanitize_string(request.args.get("search", ""), 100)
    category = sanitize_string(request.args.get("category", ""), 50)
    try:
        sb = get_supabase_client()
        query = sb.table("repair_parts").select("*").eq("in_stock", True)
        if category: query = query.eq("category", category)
        parts = query.order("name").execute().data or []
        if search:
            s = search.lower()
            parts = [p for p in parts if s in p.get("name", "").lower() or s in p.get("description", "").lower()]
        cats = sorted({p["category"] for p in (sb.table("repair_parts").select("category").eq("in_stock", True).execute().data or []) if p.get("category")})
    except Exception as e:
        logger.error(f"Parts catalogue error: {e}")
        parts, cats = [], []
    return render_template("repair/index.html", parts=parts, categories={}, categories_list=cats, search=search, selected_category=category)

@repair_bp.route("/repair/book", methods=["GET", "POST"])
@login_required
def book_repair():
    if request.method == "GET": return render_template("repair/book.html", parts=_get_parts())

    desc = sanitize_string(request.form.get("issue_description", ""), 2000)
    valid, err = validate_text_field(desc, 5, 2000, "Issue Description")
    if not valid:
        flash(err, "error")
        return redirect(url_for("repair.book_repair"))

    user, parts_sel = session["user"], request.form.getlist("parts")
    sid = generate_service_id()
    try:
        sb = get_admin_client()
        parts_cost = 0.0
        if parts_sel:
            res = sb.table("repair_parts").select("price").in_("id", parts_sel).execute()
            parts_cost = sum(float(p["price"]) for p in (res.data or []))

        total_cost = parts_cost + 350.0
        res = sb.table("repair_jobs").insert({
            "service_id": sid, "customer_id": user["id"], "part_ids": parts_sel,
            "total_cost": total_cost, "labour_charge": 350.0, "confirmation_status": "pending",
            "issue_description": desc
        }).execute()

        if res.data:
            if user.get("phone"):
                send_whatsapp_message(user["phone"], "Thank you for your ChimneyCare repair request. We will contact you within 24 hours.")
            flash(f"Repair request submitted! Service ID: {sid}. We will contact you within 24 hours.", "success")
            return redirect(url_for("services.dashboard"))
        flash("Repair request failed. Please try again.", "error")
    except Exception as e:
        logger.error(f"Repair booking error: {e}")
        flash("An unexpected error occurred. Please try again.", "error")
    return redirect(url_for("repair.book_repair"))

@repair_bp.route("/repair/technician/<tech_id>")
@login_required
def technician_profile(tech_id):
    uid, tid = session["user"]["id"], sanitize_string(tech_id, 50)
    try:
        sb = get_admin_client()
        valid_statuses = ["confirmed", "in_progress", "completed"]
        has_svc = sb.table("services").select("id").eq("customer_id", uid).eq("technician_id", tid).in_("status", valid_statuses).execute().data
        has_rep = sb.table("repair_jobs").select("id").eq("customer_id", uid).eq("technician_id", tid).in_("confirmation_status", valid_statuses).execute().data

        if not (has_svc or has_rep):
            flash("Technician details are only available for confirmed bookings after telephonic verification.", "warning")
            return redirect(url_for("services.dashboard"))

        t_res = sb.table("technicians").select("*").eq("id", tid).execute()
        if not t_res.data:
            flash("Technician not found.", "error")
            return redirect(url_for("services.dashboard"))

        tech = t_res.data[0]
        if not tech.get("reveal_status"):
            flash("Technician details are pending confirmation by our operations desk.", "info")
            return redirect(url_for("services.dashboard"))

        return render_template("repair/technician_profile.html", technician=tech)
    except Exception as e:
        logger.error(f"Technician profile error {tid}: {e}")
        flash("Unable to load technician profile.", "error")
        return redirect(url_for("services.dashboard"))


@repair_bp.route("/repair/job/<job_id>")
@login_required
def job_detail(job_id):
    """View a single customer repair job with parts breakdown and revealed technician."""
    uid, jid = session["user"]["id"], sanitize_string(job_id, 60)
    try:
        sb = get_admin_client()
        res = sb.table("repair_jobs").select("*, technicians(*)").eq("id", jid).eq("customer_id", uid).execute()
        if not res.data:
            flash("Repair job not found.", "error")
            return redirect(url_for("services.dashboard"))

        job = res.data[0]
        parts = []
        part_ids = job.get("part_ids") or []
        if part_ids:
            parts_res = sb.table("repair_parts").select("id, name, price").in_("id", part_ids).execute()
            parts = parts_res.data or []

        tech = job.get("technicians")
        if tech and not tech.get("reveal_status"):
            tech = None

        return render_template("repair/job_detail.html", job=job, parts=parts, technician=tech)
    except Exception as e:
        logger.error(f"Repair job detail error {jid}: {e}")
        flash("Unable to load repair job details.", "error")
        return redirect(url_for("services.dashboard"))
