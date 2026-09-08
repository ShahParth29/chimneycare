import logging
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify
from supabase_client import get_supabase_client, get_admin_client
from utils import login_required, generate_order_id, sanitize_string, validate_promo_code, handle_payment, send_whatsapp_message, validate_float_range

logger = logging.getLogger("chimneycare.marketplace")
marketplace_bp = Blueprint("marketplace", __name__)

@marketplace_bp.route("/marketplace")
def marketplace_index():
    brand = sanitize_string(request.args.get("brand", ""), 50)
    ptype = sanitize_string(request.args.get("type", ""), 50)
    size = sanitize_string(request.args.get("size", ""), 20)
    suction = sanitize_string(request.args.get("suction", ""), 30)
    sort_by = sanitize_string(request.args.get("sort", "price_asc"), 20)
    min_p, max_p = request.args.get("min_price", ""), request.args.get("max_price", "")

    try:
        sb = get_supabase_client()
        query = sb.table("chimney_products").select("*").eq("active", True)
        for col, val in [("brand", brand), ("type", ptype), ("size", size), ("suction_capacity", suction)]:
            if val: query = query.eq(col, val)
        if min_p:
            try: query = query.gte("price", float(min_p))
            except ValueError: pass
        if max_p:
            try: query = query.lte("price", float(max_p))
            except ValueError: pass

        if sort_by == "price_desc": query = query.order("price", desc=True)
        elif sort_by in ("name", "brand"): query = query.order("model" if sort_by == "name" else "brand")
        else: query = query.order("price")

        products = query.execute().data or []
        all_data = sb.table("chimney_products").select("brand, type, size, suction_capacity").eq("active", True).execute().data or []
        extract = lambda key: sorted({p[key] for p in all_data if p.get(key)})
        brands, types, sizes, suctions = extract("brand"), extract("type"), extract("size"), extract("suction_capacity")
    except Exception as e:
        logger.error(f"Marketplace load error: {e}")
        products, brands, types, sizes, suctions = [], [], [], [], []

    return render_template("marketplace/index.html", products=products, brands=brands, types=types, sizes=sizes, suctions=suctions,
                           filters={"brand": brand, "type": ptype, "size": size, "suction": suction, "sort": sort_by, "min_price": min_p, "max_price": max_p})

@marketplace_bp.route("/marketplace/product/<product_id>")
def product_detail(product_id):
    pid = sanitize_string(product_id, 50)
    try:
        res = get_supabase_client().table("chimney_products").select("*").eq("id", pid).execute()
        if res.data: return render_template("marketplace/product_detail.html", product=res.data[0])
        flash("Product not found.", "error")
    except Exception as e:
        logger.error(f"Product detail error {pid}: {e}")
        flash("Error loading product.", "error")
    return redirect(url_for("marketplace.marketplace_index"))

@marketplace_bp.route("/marketplace/checkout/<product_id>", methods=["GET", "POST"])
@login_required
def checkout(product_id):
    pid = sanitize_string(product_id, 50)
    try:
        sb = get_supabase_client()
        res = sb.table("chimney_products").select("*").eq("id", pid).execute()
        if not res.data:
            flash("Product not found.", "error")
            return redirect(url_for("marketplace.marketplace_index"))
        product = res.data[0]
    except Exception as e:
        logger.error(f"Checkout load error: {e}")
        flash("Error loading checkout.", "error")
        return redirect(url_for("marketplace.marketplace_index"))

    if request.method == "GET": return render_template("marketplace/checkout.html", product=product)

    user = session["user"]
    promo_code = sanitize_string(request.form.get("promo_code", ""), 20)
    has_ex = request.form.get("has_exchange") == "on"
    ex_brand = sanitize_string(request.form.get("exchange_brand", ""), 50)
    total_price = float(product["price"])

    promo_res = None
    if promo_code:
        promo_res = validate_promo_code(sb, promo_code, total_price)
        if promo_res.get("valid"): total_price = promo_res["final_total"]
        else: flash(promo_res.get("error"), "warning")

    ex_offer = {"brand": ex_brand, "model": sanitize_string(request.form.get("exchange_model", ""), 100),
                "condition": sanitize_string(request.form.get("exchange_condition", ""), 50), "status": "pending_evaluation"} if has_ex and ex_brand else None

    oid = generate_order_id()
    try:
        admin_sb = get_admin_client()
        res = admin_sb.table("orders").insert({
            "customer_id": user["id"], "product_id": pid, "order_id": oid,
            "promo_code": promo_code if promo_res and promo_res.get("valid") else None,
            "exchange_offer": ex_offer, "total_price": total_price, "status": "placed"
        }).execute()

        if res.data:
            if promo_res and promo_res.get("valid") and promo_res.get("promo_id"):
                try:
                    cur = admin_sb.table("promo_codes").select("current_uses").eq("id", promo_res["promo_id"]).execute()
                    if cur.data:
                        admin_sb.table("promo_codes").update({"current_uses": (cur.data[0].get("current_uses") or 0) + 1}).eq("id", promo_res["promo_id"]).execute()
                except Exception: pass

            handle_payment(oid, total_price)
            if user.get("phone"):
                send_whatsapp_message(user["phone"], f"ChimneyCare Order Placed! Order ID: {oid} | Total: ₹{total_price:,.0f}. Thank you for shopping with ChimneyCare.")
            flash(f"Order placed successfully! Order ID: {oid}", "success")
            return redirect(url_for("marketplace.my_orders"))
        flash("Order placement failed. Please try again.", "error")
    except Exception as e:
        logger.error(f"Order error for {user.get('id')}: {e}")
        flash("An unexpected error occurred while placing order.", "error")
    return render_template("marketplace/checkout.html", product=product)

@marketplace_bp.route("/marketplace/validate-promo", methods=["POST"])
@login_required
def validate_promo():
    if not request.is_json: return jsonify({"valid": False, "error": "Invalid request format."}), 400
    code = sanitize_string(request.json.get("code", ""), 20)
    raw_sub = request.json.get("subtotal", 0)
    valid, err = validate_float_range(raw_sub, 0.0, 1000000.0, "Subtotal")
    if not valid: return jsonify({"valid": False, "error": err}), 400
    return jsonify(validate_promo_code(get_supabase_client(), code, float(raw_sub)))

@marketplace_bp.route("/marketplace/my-orders")
@login_required
def my_orders():
    try: orders = get_admin_client().table("orders").select("*, chimney_products(*)").eq("customer_id", session["user"]["id"]).order("created_at", desc=True).execute().data or []
    except Exception as e:
        logger.error(f"Fetch orders error: {e}")
        orders = []
    return render_template("marketplace/my_orders.html", orders=orders)
