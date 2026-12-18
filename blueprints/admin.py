import os, io, base64, logging, pyotp, qrcode
from flask import Blueprint, render_template, request, redirect, url_for, flash
from supabase_client import get_admin_client
from utils import admin_required, sanitize_string, send_whatsapp_message, generate_whatsapp_url, validate_and_save_upload

logger = logging.getLogger("chimneycare.admin")
ADMIN_URL_PREFIX = os.environ.get("ADMIN_URL_PREFIX", "/shobhrajmanager")
admin_bp = Blueprint("admin", __name__, url_prefix=ADMIN_URL_PREFIX)

def _toggle(table, col, item_id, route, msg="Status updated."):
    try:
        sb = get_admin_client()
        cur = sb.table(table).select(col).eq("id", item_id).execute().data
        if cur:
            sb.table(table).update({col: not cur[0][col]}).eq("id", item_id).execute()
            flash(msg, "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for(route))

def _del(table, item_id, route, name="Item"):
    try:
        get_admin_client().table(table).delete().eq("id", item_id).execute()
        flash(f"{name} deleted.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for(route))

def _save_photo():
    p = request.files.get("photo")
    if p and p.filename:
        ok, res = validate_and_save_upload(p, "static/uploads")
        if ok: return f"/static/uploads/{res}"
    return ""

@admin_bp.route("")
@admin_bp.route("/")
@admin_required
def dashboard():
    sb = get_admin_client()
    try:
        cnt = lambda tbl: sb.table(tbl).select("id", count="exact").execute().count or 0
        stats = {"technicians": cnt("technicians"), "services": cnt("services"), "repairs": cnt("repair_jobs"), "orders": cnt("orders"), "products": cnt("chimney_products")}
        recent_b = sb.table("services").select("*, profiles(name, email)").order("created_at", desc=True).limit(10).execute().data or []
        recent_r = sb.table("repair_jobs").select("*, profiles(name, email)").order("created_at", desc=True).limit(10).execute().data or []
        recent_o = sb.table("orders").select("*, profiles(name, email), chimney_products(brand, model)").order("created_at", desc=True).limit(10).execute().data or []
    except Exception:
        stats, recent_b, recent_r, recent_o = {"technicians": 0, "services": 0, "repairs": 0, "orders": 0, "products": 0}, [], [], []
    return render_template("admin.html", stats=stats, recent_bookings=recent_b, recent_repairs=recent_r, recent_orders=recent_o)

# Technicians
@admin_bp.route("/technicians")
@admin_required
def technicians():
    try: techs = get_admin_client().table("technicians").select("*").order("name").execute().data or []
    except Exception: techs = []
    return render_template("admin/technicians.html", technicians=techs)

@admin_bp.route("/technicians/add", methods=["POST"])
@admin_required
def add_technician():
    name = sanitize_string(request.form.get("name", ""))
    if not name:
        flash("Technician name is required.", "error")
        return redirect(url_for("admin.technicians"))
    data = {
        "name": name, "phone": sanitize_string(request.form.get("phone", "")),
        "email": sanitize_string(request.form.get("email", "")),
        "specialization": sanitize_string(request.form.get("specialization", "")),
        "experience_years": int(request.form.get("experience_years", 0) or 0),
        "rating": float(request.form.get("rating", 5.0) or 5.0),
        "assigned_area": sanitize_string(request.form.get("assigned_area", "")),
        "reveal_status": request.form.get("reveal_status") == "on",
    }
    pic = _save_photo()
    if pic: data["photo_url"] = pic
    try:
        get_admin_client().table("technicians").insert(data).execute()
        flash(f"Technician '{name}' added successfully.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.technicians"))

@admin_bp.route("/technicians/<tech_id>/edit", methods=["POST"])
@admin_required
def edit_technician(tech_id):
    data = {
        "name": sanitize_string(request.form.get("name", "")), "phone": sanitize_string(request.form.get("phone", "")),
        "email": sanitize_string(request.form.get("email", "")), "specialization": sanitize_string(request.form.get("specialization", "")),
        "experience_years": int(request.form.get("experience_years", 0) or 0),
        "rating": float(request.form.get("rating", 5.0) or 5.0), "assigned_area": sanitize_string(request.form.get("assigned_area", "")),
        "reveal_status": request.form.get("reveal_status") == "on"
    }
    pic = _save_photo()
    if pic: data["photo_url"] = pic
    try:
        get_admin_client().table("technicians").update(data).eq("id", tech_id).execute()
        flash("Technician updated successfully.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.technicians"))

@admin_bp.route("/technicians/<tech_id>/reveal", methods=["POST"])
@admin_required
def toggle_reveal(tech_id): return _toggle("technicians", "reveal_status", tech_id, "admin.technicians", "Technician reveal status updated.")

@admin_bp.route("/technicians/<tech_id>/delete", methods=["POST"])
@admin_required
def delete_technician(tech_id): return _del("technicians", tech_id, "admin.technicians", "Technician")

# AMC Plans
@admin_bp.route("/amc-plans")
@admin_required
def amc_plans():
    try: plans = get_admin_client().table("amc_plans").select("*").order("duration_months").execute().data or []
    except Exception: plans = []
    return render_template("admin/amc_plans.html", plans=plans)

@admin_bp.route("/amc-plans/add", methods=["POST"])
@admin_required
def add_amc_plan():
    try:
        get_admin_client().table("amc_plans").insert({
            "tier": sanitize_string(request.form.get("tier", "")), "duration_months": int(request.form.get("duration_months", 12)),
            "visits_included": int(request.form.get("visits_included", 1)), "price": float(request.form.get("price", 0)),
            "description": sanitize_string(request.form.get("description", ""), 500), "active": True
        }).execute()
        flash("AMC Plan added.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.amc_plans"))

@admin_bp.route("/amc-plans/<plan_id>/edit", methods=["POST"])
@admin_required
def edit_amc_plan(plan_id):
    try:
        get_admin_client().table("amc_plans").update({
            "tier": sanitize_string(request.form.get("tier", "")), "duration_months": int(request.form.get("duration_months", 12)),
            "visits_included": int(request.form.get("visits_included", 1)), "price": float(request.form.get("price", 0)),
            "description": sanitize_string(request.form.get("description", ""), 500)
        }).eq("id", plan_id).execute()
        flash("AMC Plan updated.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.amc_plans"))

@admin_bp.route("/amc-plans/<plan_id>/toggle", methods=["POST"])
@admin_required
def toggle_amc_plan(plan_id): return _toggle("amc_plans", "active", plan_id, "admin.amc_plans", "Plan status updated.")

@admin_bp.route("/amc-plans/<plan_id>/delete", methods=["POST"])
@admin_required
def delete_amc_plan(plan_id): return _del("amc_plans", plan_id, "admin.amc_plans", "AMC Plan")

# Parts
@admin_bp.route("/parts")
@admin_required
def parts():
    try: parts_data = get_admin_client().table("repair_parts").select("*").order("name").execute().data or []
    except Exception: parts_data = []
    return render_template("admin/parts.html", parts=parts_data)

@admin_bp.route("/parts/add", methods=["POST"])
@admin_required
def add_part():
    try:
        get_admin_client().table("repair_parts").insert({
            "name": sanitize_string(request.form.get("name", "")), "price": float(request.form.get("price", 0)),
            "category": sanitize_string(request.form.get("category", "")), "source": sanitize_string(request.form.get("source", "")),
            "description": sanitize_string(request.form.get("description", ""), 500), "in_stock": True
        }).execute()
        flash("Repair part added.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.parts"))

@admin_bp.route("/parts/<part_id>/edit", methods=["POST"])
@admin_required
def edit_part(part_id):
    try:
        get_admin_client().table("repair_parts").update({
            "name": sanitize_string(request.form.get("name", "")), "price": float(request.form.get("price", 0)),
            "category": sanitize_string(request.form.get("category", "")), "source": sanitize_string(request.form.get("source", "")),
            "description": sanitize_string(request.form.get("description", ""), 500)
        }).eq("id", part_id).execute()
        flash("Repair part updated.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.parts"))

@admin_bp.route("/parts/<part_id>/toggle-stock", methods=["POST"])
@admin_required
def toggle_part_stock(part_id): return _toggle("repair_parts", "in_stock", part_id, "admin.parts", "Stock status updated.")

@admin_bp.route("/parts/<part_id>/delete", methods=["POST"])
@admin_required
def delete_part(part_id): return _del("repair_parts", part_id, "admin.parts", "Part")

# Products
@admin_bp.route("/products")
@admin_required
def products():
    try: prods = get_admin_client().table("chimney_products").select("*").order("brand").execute().data or []
    except Exception: prods = []
    return render_template("admin/products.html", products=prods)

@admin_bp.route("/products/add", methods=["POST"])
@admin_required
def add_product():
    data = {
        "brand": sanitize_string(request.form.get("brand", "")), "model": sanitize_string(request.form.get("model", "")),
        "price": float(request.form.get("price", 0)), "type": sanitize_string(request.form.get("type", "")),
        "size": sanitize_string(request.form.get("size", "")), "suction_capacity": sanitize_string(request.form.get("suction_capacity", "")),
        "description": sanitize_string(request.form.get("description", ""), 500), "active": True
    }
    img = _save_photo()
    if img: data["image_url"] = img
    try:
        get_admin_client().table("chimney_products").insert(data).execute()
        flash("Product added.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.products"))

@admin_bp.route("/products/<product_id>/edit", methods=["POST"])
@admin_required
def edit_product(product_id):
    data = {
        "brand": sanitize_string(request.form.get("brand", "")), "model": sanitize_string(request.form.get("model", "")),
        "price": float(request.form.get("price", 0)), "type": sanitize_string(request.form.get("type", "")),
        "size": sanitize_string(request.form.get("size", "")), "suction_capacity": sanitize_string(request.form.get("suction_capacity", "")),
        "description": sanitize_string(request.form.get("description", ""), 500)
    }
    img = _save_photo()
    if img: data["image_url"] = img
    try:
        get_admin_client().table("chimney_products").update(data).eq("id", product_id).execute()
        flash("Product updated.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.products"))

@admin_bp.route("/products/<product_id>/delete", methods=["POST"])
@admin_required
def delete_product(product_id): return _del("chimney_products", product_id, "admin.products", "Product")

# Promo Codes
@admin_bp.route("/promo-codes")
@admin_required
def promo_codes():
    try: promos = get_admin_client().table("promo_codes").select("*").order("created_at", desc=True).execute().data or []
    except Exception: promos = []
    return render_template("admin/promo_codes.html", promo_codes=promos)

@admin_bp.route("/promo-codes/add", methods=["POST"])
@admin_required
def add_promo_code():
    try:
        get_admin_client().table("promo_codes").insert({
            "code": sanitize_string(request.form.get("code", "")).upper(), "discount_type": request.form.get("discount_type", "percentage"),
            "value": float(request.form.get("value", 0)), "min_order_amount": float(request.form.get("min_order_amount", 0)),
            "max_uses": int(request.form.get("max_uses", 100)), "active": True
        }).execute()
        flash("Promo code added.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.promo_codes"))

@admin_bp.route("/promo-codes/<promo_id>/edit", methods=["POST"])
@admin_required
def edit_promo_code(promo_id):
    try:
        get_admin_client().table("promo_codes").update({
            "code": sanitize_string(request.form.get("code", "")).upper(), "discount_type": request.form.get("discount_type", "percentage"),
            "value": float(request.form.get("value", 0)), "min_order_amount": float(request.form.get("min_order_amount", 0)),
            "max_uses": int(request.form.get("max_uses", 100))
        }).eq("id", promo_id).execute()
        flash("Promo code updated.", "success")
    except Exception as e: flash(f"Error: {e}", "error")
    return redirect(url_for("admin.promo_codes"))

@admin_bp.route("/promo-codes/<promo_id>/toggle", methods=["POST"])
@admin_required
def toggle_promo(promo_id): return _toggle("promo_codes", "active", promo_id, "admin.promo_codes", "Promo code status updated.")

@admin_bp.route("/promo-codes/<promo_id>/delete", methods=["POST"])
@admin_required
def delete_promo_code(promo_id): return _del("promo_codes", promo_id, "admin.promo_codes", "Promo code")

# WhatsApp Formatting
def format_booking_whatsapp(b):
    cust_name = (b.get("profiles") or {}).get("name") or "Customer"
    return (
        f"*CHIMNEYCARE SERVICE CONFIRMATION*\n(A unit of Shobhraj Enterprise Pvt Ltd)\n========================================\n"
        f"Dear *{cust_name}*,\n\nYour kitchen chimney service request has been confirmed!\n\n"
        f"* Service ID: {b.get('service_id') or '—'}\n* Order ID: {b.get('order_id') or '—'}\n"
        f"* Service Type: {str(b.get('type', 'Service')).replace('_', ' ').title()}\n"
        f"* Current Status: {str(b.get('status', 'Confirmed')).replace('_', ' ').title()}\n"
        f"* Assigned Technician: {(b.get('technicians') or {}).get('name') or 'Assigning shortly'}\n"
        f"* Labour Charge: Rs. {int(b.get('labour_charge') or 0)}\n\n"
        f"========================================\n* Live Tracking: http://localhost:5000/dashboard\n"
        f"* Customer Helpline: +91 87340 02200\n* Support Email: chimneycare.in@gmail.com\n\n_Thank you for choosing ChimneyCare!_"
    )

def format_repair_whatsapp(r):
    cust_name = (r.get("profiles") or {}).get("name") or "Customer"
    return (
        f"*CHIMNEYCARE REPAIR CONFIRMATION*\n(A unit of Shobhraj Enterprise Pvt Ltd)\n========================================\n"
        f"Dear *{cust_name}*,\n\nYour chimney diagnostic & repair job has been scheduled!\n\n"
        f"* Service ID: {r.get('service_id') or '—'}\n* Job Status: {str(r.get('confirmation_status', 'Confirmed')).replace('_', ' ').title()}\n"
        f"* Assigned Technician: {(r.get('technicians') or {}).get('name') or 'Diagnostic Specialist'}\n"
        f"* Diagnostic Labour Fee: Rs. {int(r.get('labour_charge') or 0)}\n* Total Estimated Cost: Rs. {int(r.get('total_cost') or 0)}\n\n"
        f"========================================\n* Live Tracking: http://localhost:5000/dashboard\n"
        f"* Customer Helpline: +91 87340 02200\n* Support Email: chimneycare.in@gmail.com\n\n_Thank you for choosing ChimneyCare!_"
    )

# Bookings Management
@admin_bp.route("/bookings")
@admin_required
def bookings():
    sb = get_admin_client()
    try:
        all_b = sb.table("services").select("*, profiles(name, email, phone, whatsapp_number), technicians(id, name, phone, reveal_status)").order("created_at", desc=True).execute().data or []
        techs = sb.table("technicians").select("id, name").execute().data or []
        for b in all_b:
            phone = (b.get("profiles") or {}).get("whatsapp_number") or (b.get("profiles") or {}).get("phone") or ""
            b["whatsapp_url"] = generate_whatsapp_url(phone, format_booking_whatsapp(b)) if phone else ""
            b["whatsapp_phone"] = phone
    except Exception: all_b, techs = [], []
    return render_template("admin/bookings.html", bookings=all_b, technicians=techs)

@admin_bp.route("/bookings/<booking_id>/send-confirmation", methods=["POST"])
@admin_required
def send_booking_confirmation(booking_id):
    try:
        res = get_admin_client().table("services").select("*, profiles(name, phone, whatsapp_number), technicians(name)").eq("id", booking_id).execute().data
        if res:
            phone = (res[0].get("profiles") or {}).get("whatsapp_number") or (res[0].get("profiles") or {}).get("phone")
            if phone:
                send_whatsapp_message(phone, format_booking_whatsapp(res[0]))
                flash(f"Confirmation WhatsApp dispatched to {phone}.", "success")
            else: flash("Customer has no phone number on file.", "warning")
    except Exception as e: flash(f"Error sending WhatsApp: {e}", "error")
    return redirect(url_for("admin.bookings"))

@admin_bp.route("/bookings/<booking_id>/status", methods=["POST"])
@admin_required
def update_booking_status(booking_id):
    st, tid, lab, notes = sanitize_string(request.form.get("status", "")), request.form.get("technician_id"), request.form.get("labour_charge"), sanitize_string(request.form.get("notes", ""))
    up = {}
    if st in ("pending", "confirmed", "in_progress", "completed", "cancelled"): up["status"] = st
    if "technician_id" in request.form: up["technician_id"] = tid or None
    if lab: up["labour_charge"] = float(lab)
    if notes: up["notes"] = notes
    if up:
        try:
            get_admin_client().table("services").update(up).eq("id", booking_id).execute()
            flash("Booking updated successfully.", "success")
        except Exception as e: flash(f"Error updating booking: {e}", "error")
    return redirect(url_for("admin.bookings"))

# Repairs Management
@admin_bp.route("/repairs")
@admin_required
def repairs():
    sb = get_admin_client()
    try:
        all_r = sb.table("repair_jobs").select("*, profiles(name, email, phone, whatsapp_number), technicians(id, name, phone, reveal_status)").order("created_at", desc=True).execute().data or []
        techs = sb.table("technicians").select("id, name").execute().data or []
        for r in all_r:
            phone = (r.get("profiles") or {}).get("whatsapp_number") or (r.get("profiles") or {}).get("phone") or ""
            r["whatsapp_url"] = generate_whatsapp_url(phone, format_repair_whatsapp(r)) if phone else ""
            r["whatsapp_phone"] = phone
    except Exception: all_r, techs = [], []
    return render_template("admin/repairs.html", repairs=all_r, technicians=techs)

@admin_bp.route("/repairs/<repair_id>/send-confirmation", methods=["POST"])
@admin_required
def send_repair_confirmation(repair_id):
    try:
        res = get_admin_client().table("repair_jobs").select("*, profiles(name, phone, whatsapp_number), technicians(name)").eq("id", repair_id).execute().data
        if res:
            phone = (res[0].get("profiles") or {}).get("whatsapp_number") or (res[0].get("profiles") or {}).get("phone")
            if phone:
                send_whatsapp_message(phone, format_repair_whatsapp(res[0]))
                flash(f"Confirmation WhatsApp dispatched to {phone}.", "success")
            else: flash("Customer has no phone number on file.", "warning")
    except Exception as e: flash(f"Error sending WhatsApp: {e}", "error")
    return redirect(url_for("admin.repairs"))

@admin_bp.route("/repairs/<repair_id>/update", methods=["POST"])
@admin_required
def update_repair(repair_id):
    st, tid, lab, tot = sanitize_string(request.form.get("status", "")), request.form.get("technician_id"), request.form.get("labour_charge"), request.form.get("total_cost")
    up = {}
    if st in ("pending", "confirmed", "in_progress", "completed", "cancelled"): up["confirmation_status"] = st
    if "technician_id" in request.form: up["technician_id"] = tid or None
    if lab: up["labour_charge"] = float(lab)
    if tot: up["total_cost"] = float(tot)
    if up:
        try:
            get_admin_client().table("repair_jobs").update(up).eq("id", repair_id).execute()
            flash("Repair job updated successfully.", "success")
        except Exception as e: flash(f"Error updating repair job: {e}", "error")
    return redirect(url_for("admin.repairs"))

# Orders Management
@admin_bp.route("/orders")
@admin_required
def orders():
    try: orders_data = get_admin_client().table("orders").select("*, profiles(name, email, phone), chimney_products(brand, model)").order("created_at", desc=True).execute().data or []
    except Exception: orders_data = []
    return render_template("admin/orders.html", orders=orders_data)

@admin_bp.route("/orders/<order_id>/status", methods=["POST"])
@admin_required
def update_order_status(order_id):
    st = sanitize_string(request.form.get("status", ""))
    if st in ("placed", "processing", "shipped", "delivered", "cancelled"):
        try:
            get_admin_client().table("orders").update({"status": st}).eq("id", order_id).execute()
            flash(f"Order status updated to '{st.title()}'.", "success")
        except Exception as e: flash(f"Error updating order: {e}", "error")
    return redirect(url_for("admin.orders"))

# 2FA Setup
@admin_bp.route("/2fa-setup")
@admin_required
def setup_2fa():
    email = os.environ.get("ADMIN_EMAIL", "admin.chimneycare@gmail.com")
    secret = os.environ.get("ADMIN_2FA_SECRET", "PKNZR4SQICIEAKDHYVINE2ASHJXOZFQE")
    backups = [b.strip() for b in os.environ.get("ADMIN_BACKUP_CODES", "CHMN-9281,CARE-4710,SAFE-8392,FIRE-1934").split(",") if b.strip()]
    uri = pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="ChimneyCare Admin")

    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=2)
    qr.add_data(uri)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="#0f172a", back_color="#ffffff").save(buf, format="PNG")
    qr_data_url = f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"

    return render_template("admin/setup_2fa.html", qr_data_url=qr_data_url, secret_manual=secret, backup_codes=backups)
