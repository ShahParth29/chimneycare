import os, time, logging, pyotp
from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from supabase_client import get_supabase_client, get_admin_client
from utils import sanitize_string, validate_email_strict, validate_phone_strict, validate_password_strict, validate_name_strict
from security_defense import defense_manager, get_real_client_ip

logger = logging.getLogger("chimneycare.auth")
auth_bp = Blueprint("auth", __name__)
ADMIN_URL_PREFIX = os.environ.get("ADMIN_URL_PREFIX", "/shobhrajmanager")

@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        u = session.get("user")
        return redirect(url_for("admin.dashboard" if u.get("role") == "admin" else "services.dashboard")) if u else render_template("auth/login.html")

    ip, email, pwd = get_real_client_ip(), sanitize_string(request.form.get("email", ""), 254).lower(), request.form.get("password", "")
    valid, err = validate_email_strict(email)
    if not valid or not pwd or len(pwd) < 6:
        flash(err or "Please enter your password.", "error")
        return render_template("auth/login.html"), 400

    try:
        sb = get_supabase_client()
        auth_res = sb.auth.sign_in_with_password({"email": email, "password": pwd})
        uid = auth_res.user.id
        prof = sb.table("profiles").select("*").eq("id", uid).execute().data
        if not prof:
            flash("Account profile not found. Please contact support.", "error")
            return render_template("auth/login.html"), 400
        udata = prof[0]
        if udata.get("role") == "admin":
            sb.auth.sign_out()
            session.clear()
            flash("Administrator accounts cannot log into Customer Portal. Please use the Admin Portal.", "error")
            return render_template("auth/login.html"), 403

        defense_manager.record_auth_success(ip)
        session["user"] = {"id": uid, "email": email, "name": udata.get("name", ""), "role": udata.get("role", "customer"), "phone": udata.get("phone", "")}
        if getattr(auth_res, "session", None): session["access_token"] = auth_res.session.access_token
        flash(f"Welcome back, {udata.get('name', 'there')}!", "success")
        return redirect(request.args.get("next", url_for("services.dashboard")))
    except Exception as e:
        logger.warning(f"Failed login for {email} from {ip}: {e}")
        defense_manager.record_auth_failure(ip)
        flash("Invalid email or password.", "error")
        return render_template("auth/login.html"), 401

@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET": return render_template("auth/forgot_password.html")
    email = sanitize_string(request.form.get("email", ""), 254)
    valid, err = validate_email_strict(email)
    if not valid:
        flash(err, "error")
        return render_template("auth/forgot_password.html"), 400
    try: get_supabase_client().auth.reset_password_for_email(email)
    except Exception as e: logger.info(f"Reset error for {email}: {e}")
    flash("If an account exists with this email, password reset instructions have been sent.", "success")
    return redirect(url_for("auth.login"))

@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        u = session.get("user")
        return redirect(url_for("admin.dashboard" if u.get("role") == "admin" else "services.dashboard")) if u else render_template("auth/register.html")

    name = sanitize_string(request.form.get("name", ""), 100)
    email = sanitize_string(request.form.get("email", ""), 254)
    phone = sanitize_string(request.form.get("phone", ""), 20)
    whatsapp = sanitize_string(request.form.get("whatsapp_number", ""), 20)
    pwd, cpwd, addr = request.form.get("password", ""), request.form.get("confirm_password", ""), sanitize_string(request.form.get("address", ""), 500)

    errs = [err for v, err in [validate_name_strict(name, "Full Name"), validate_email_strict(email), validate_phone_strict(phone), validate_password_strict(pwd)] if not v]
    if whatsapp and not validate_phone_strict(whatsapp)[0]: errs.append(f"WhatsApp: {validate_phone_strict(whatsapp)[1]}")
    if pwd != cpwd: errs.append("Passwords do not match.")

    if errs:
        for e in errs: flash(e, "error")
        return render_template("auth/register.html"), 400

    try:
        sb = get_supabase_client()
        uid = sb.auth.sign_up({"email": email, "password": pwd}).user.id
        get_admin_client().table("profiles").insert({
            "id": uid, "role": "customer", "name": name, "phone": phone,
            "whatsapp_number": whatsapp or phone, "email": email, "address": addr
        }).execute()
        defense_manager.record_auth_success(get_real_client_ip())
        session["user"] = {"id": uid, "email": email, "name": name, "role": "customer", "phone": phone}
        flash("Account created successfully! Welcome to ChimneyCare.", "success")
        return redirect(url_for("services.dashboard"))
    except Exception as e:
        logger.error(f"Registration error for {email}: {e}")
        flash("An account with this email already exists." if "already" in str(e).lower() or "duplicate" in str(e).lower() else "Registration could not be completed.", "error")
        return render_template("auth/register.html"), 400

@auth_bp.route(f"{ADMIN_URL_PREFIX}/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "GET":
        u = session.get("user")
        return redirect(url_for("admin.dashboard")) if u and u.get("role") == "admin" else render_template("admin/login.html")

    ip, email, pwd = get_real_client_ip(), sanitize_string(request.form.get("email", ""), 254).lower(), request.form.get("password", "")
    if not validate_email_strict(email)[0] or not pwd:
        flash("Valid email and password are required.", "error")
        defense_manager.record_auth_failure(ip)
        return render_template("admin/login.html"), 400

    try:
        sb = get_supabase_client()
        uid = sb.auth.sign_in_with_password({"email": email, "password": pwd}).user.id
        prof = get_admin_client().table("profiles").select("*").eq("id", uid).execute().data
        if not prof or prof[0].get("role") != "admin":
            logger.warning(f"Unauthorized admin login by {email} from {ip}")
            defense_manager.record_auth_failure(ip)
            flash("Access denied. Admin accounts only.", "error")
            sb.auth.sign_out()
            return render_template("admin/login.html"), 403

        udata = prof[0]
        if os.environ.get("ADMIN_2FA_ENABLED", "true").lower() in ("true", "1", "yes"):
            sb.auth.sign_out()
            session["pending_admin_2fa"] = {"user_id": uid, "email": email, "name": udata.get("name", "Admin"), "role": "admin", "expires_at": time.time() + 300, "attempts": 0}
            return redirect(url_for("auth.verify_otp"))

        defense_manager.record_auth_success(ip)
        session["user"] = {"id": uid, "email": email, "name": udata.get("name", "Admin"), "role": "admin"}
        flash("Welcome to the Admin Portal.", "success")
        return redirect(url_for("admin.dashboard"))
    except Exception as e:
        logger.warning(f"Failed admin login for {email} from {ip}: {e}")
        defense_manager.record_auth_failure(ip)
        flash("Invalid administrator credentials.", "error")
        return render_template("admin/login.html"), 401

@auth_bp.route(f"{ADMIN_URL_PREFIX}/verify-otp", methods=["GET", "POST"])
def verify_otp():
    ip, pending = get_real_client_ip(), session.get("pending_admin_2fa")
    if not pending or time.time() > pending.get("expires_at", 0):
        session.pop("pending_admin_2fa", None)
        flash("2FA session expired. Please sign in again.", "warning")
        return redirect(url_for("auth.admin_login"))

    if request.method == "GET": return render_template("admin/verify_otp.html")

    code = sanitize_string(request.form.get("otp", ""), 12).strip().upper()
    if not code:
        flash("Please enter your Authenticator or backup code.", "error")
        return render_template("admin/verify_otp.html"), 400

    attempts = pending.get("attempts", 0) + 1
    pending["attempts"] = attempts
    session["pending_admin_2fa"] = pending

    if attempts > 5:
        session.pop("pending_admin_2fa", None)
        defense_manager.record_auth_failure(ip)
        flash("Too many failed verification attempts. Please log in again.", "error")
        return redirect(url_for("auth.admin_login"))

    totp = pyotp.TOTP(os.environ.get("ADMIN_2FA_SECRET", "PKNZR4SQICIEAKDHYVINE2ASHJXOZFQE"))
    is_valid = (len(code) == 6 and code.isdigit() and totp.verify(code, valid_window=1)) or (
        code in [b.strip().upper() for b in os.environ.get("ADMIN_BACKUP_CODES", "CHMN-9281,CARE-4710,SAFE-8392,FIRE-1934").split(",") if b.strip()]
    )

    if not is_valid:
        defense_manager.record_auth_failure(ip)
        flash(f"Invalid verification code. {5 - attempts} attempt(s) remaining.", "error")
        return render_template("admin/verify_otp.html"), 401

    defense_manager.record_auth_success(ip)
    session.pop("pending_admin_2fa", None)
    session["user"] = {"id": pending["user_id"], "email": pending["email"], "name": pending["name"], "role": "admin"}
    flash("2FA Verification Successful. Welcome to the Admin Portal.", "success")
    return redirect(url_for("admin.dashboard"))

@auth_bp.route("/logout", methods=["POST"])
def logout():
    try: get_supabase_client().auth.sign_out()
    except Exception: pass
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))
