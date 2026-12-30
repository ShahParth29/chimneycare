import os, re, uuid, logging, functools, urllib.parse, urllib.request, base64
from datetime import datetime, timezone, date
from flask import session, redirect, url_for, flash, request, abort

logger = logging.getLogger("chimneycare.utils")

OFFICIAL_WHATSAPP_NUMBER = "8734002200"
OFFICIAL_CONTACT_EMAIL = "chimneycare.in@gmail.com"
OFFICIAL_ADMIN_EMAIL = "admin.chimneycare@gmail.com"
PARENT_COMPANY = "Shobhraj Enterprise Pvt Ltd"

def _gen_seq_id(table: str, prefix: str) -> str:
    try:
        from supabase_client import get_admin_client
        res = get_admin_client().table(table).select("id", count="exact").execute()
        return f"{prefix}-{(res.count or 0) + 1:06d}"
    except Exception as e:
        logger.warning(f"Error querying {table} count: {e}")
        return f"{prefix}-000001"

generate_order_id = lambda prefix="CC-ORD": _gen_seq_id("orders", prefix)
generate_booking_id = lambda prefix="CC-BK": _gen_seq_id("services", prefix)

def generate_service_id(prefix: str = "CC-SVC") -> str:
    try:
        from supabase_client import get_admin_client
        sb = get_admin_client()
        svc = sb.table("services").select("id", count="exact").execute().count or 0
        rep = sb.table("repair_jobs").select("id", count="exact").execute().count or 0
        return f"{prefix}-{(svc + rep + 1):06d}"
    except Exception as e:
        logger.warning(f"Error querying service count: {e}")
        return f"{prefix}-000001"

def handle_payment(order_id: str, amount: float, currency: str = "INR") -> dict:
    return {"status": "stub_success", "order_id": order_id, "amount": amount, "currency": currency,
            "message": "Payment integration pending — order placed without charge.",
            "transaction_id": f"TXN-STUB-{uuid.uuid4().hex[:8].upper()}"}

def generate_whatsapp_url(phone: str = OFFICIAL_WHATSAPP_NUMBER, message: str = "") -> str:
    cleaned = "".join(filter(str.isdigit, str(phone)))
    if len(cleaned) == 10: cleaned = "91" + cleaned
    enc = urllib.parse.quote(str(message).encode("utf-8")) if message else ""
    return f"https://wa.me/{cleaned}?text={enc}" if enc else f"https://wa.me/{cleaned}"

def send_whatsapp_message(phone: str, message: str) -> dict:
    cleaned = "".join(filter(str.isdigit, str(phone)))
    if len(cleaned) == 10: cleaned = "91" + cleaned
    m_tok, m_pid = os.environ.get("WHATSAPP_API_KEY"), os.environ.get("WHATSAPP_PHONE_NUMBER_ID")
    t_sid, t_tok = os.environ.get("TWILIO_ACCOUNT_SID"), os.environ.get("TWILIO_AUTH_TOKEN")

    if m_tok and m_pid and m_tok not in ("placeholder", "placeholder-not-active"):
        try:
            import json
            req = urllib.request.Request(
                f"https://graph.facebook.com/v18.0/{m_pid}/messages",
                data=json.dumps({"messaging_product": "whatsapp", "to": cleaned, "type": "text", "text": {"body": message}}).encode("utf-8"),
                headers={"Authorization": f"Bearer {m_tok}", "Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=10): return {"status": "sent", "provider": "meta"}
        except Exception as e: logger.error(f"[Meta Cloud API Error] {e}")

    if t_sid and t_tok and t_sid not in ("placeholder", "placeholder-not-active"):
        try:
            data = urllib.parse.urlencode({"From": f"whatsapp:{os.environ.get('TWILIO_WHATSAPP_NUMBER', '+14155238886')}", "To": f"whatsapp:+{cleaned}", "Body": message}).encode("utf-8")
            auth = base64.b64encode(f"{t_sid}:{t_tok}".encode("utf-8")).decode("ascii")
            req = urllib.request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{t_sid}/Messages.json", data=data,
                                         headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=10): return {"status": "sent", "provider": "twilio"}
        except Exception as e: logger.error(f"[Twilio API Error] {e}")

    return {"status": "sent_direct", "phone": f"+{cleaned}", "message": message, "timestamp": datetime.now(timezone.utc).isoformat()}

def login_required(f):
    @functools.wraps(f)
    def dec(*a, **kw):
        u = session.get("user")
        if not u:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth.login", next=request.url))
        if u.get("role") == "admin":
            flash("Administrator accounts cannot access Customer Portal. Redirected to Admin Portal.", "info")
            return redirect(url_for("admin.dashboard"))
        return f(*a, **kw)
    return dec

def admin_required(f):
    @functools.wraps(f)
    def dec(*a, **kw):
        u = session.get("user")
        if not u:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth.admin_login"))
        if u.get("role") != "admin":
            flash("Please log in with an administrator account to access the Admin Portal.", "warning")
            return redirect(url_for("auth.admin_login"))
        return f(*a, **kw)
    return dec

def validate_promo_code(sb_client, code: str, subtotal: float) -> dict:
    if not code or not isinstance(code, str) or not code.strip():
        return {"valid": False, "error": "No promo code provided."}
    code = code.strip().upper()
    if not re.match(r"^[A-Z0-9_-]{3,20}$", code):
        return {"valid": False, "error": "Invalid promo code format."}
    try:
        res = sb_client.table("promo_codes").select("*").eq("code", code).eq("active", True).execute()
        if not res.data: return {"valid": False, "error": "Invalid or expired promo code."}
        promo = res.data[0]
        if promo.get("valid_until"):
            try:
                if datetime.now(timezone.utc) > datetime.fromisoformat(promo["valid_until"].replace("Z", "+00:00")):
                    return {"valid": False, "error": "This promo code has expired."}
            except Exception: pass
        if promo.get("max_uses") and promo.get("current_uses", 0) >= promo["max_uses"]:
            return {"valid": False, "error": "This promo code has reached its usage limit."}
        min_amt = float(promo.get("min_order_amount", 0) or 0)
        if subtotal < min_amt:
            return {"valid": False, "error": f"Minimum order amount of ₹{min_amt:,.0f} required for this code."}

        val = float(promo.get("value", 0))
        discount = round(subtotal * (min(val, 100.0) / 100.0), 2) if promo.get("discount_type") == "percentage" else min(val, subtotal) if promo.get("discount_type") == "flat" else None
        if discount is None: return {"valid": False, "error": "Unknown discount type."}
        return {"valid": True, "code": code, "discount_type": promo["discount_type"], "value": val,
                "discount_amount": discount, "final_total": round(max(0.0, subtotal - discount), 2), "promo_id": promo["id"]}
    except Exception as e:
        logger.error(f"Error validating promo code: {e}")
        return {"valid": False, "error": "Unable to validate promo code at this time."}

def sanitize_string(val: str, max_len: int = 255) -> str:
    return str(val or "").strip()[:max_len]

def validate_email_strict(email: str) -> tuple[bool, str]:
    e = sanitize_string(email)
    if not e: return False, "Email address is required."
    if len(e) > 254: return False, "Email address must be under 254 characters."
    if not re.match(r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$", e):
        return False, "Please enter a valid email address."
    return True, ""

validate_email = lambda e: validate_email_strict(e)[0]

def validate_phone_strict(phone: str) -> tuple[bool, str]:
    if not phone or not str(phone).strip(): return False, "Phone number is required."
    c = re.sub(r"[\s\-\(\)\+]", "", str(phone).strip())
    if c.startswith("91") and len(c) == 12: c = c[2:]
    if len(c) != 10 or not c.isdigit() or c[0] not in "6789":
        return False, "Please enter a valid 10-digit Indian mobile number (e.g. 9876543210)."
    return True, ""

validate_phone = lambda p: validate_phone_strict(p)[0]

def validate_password_strict(pwd: str) -> tuple[bool, str]:
    if not isinstance(pwd, str) or len(pwd) < 8: return False, "Password must be at least 8 characters long."
    if len(pwd) > 128: return False, "Password must not exceed 128 characters."
    if not any(c.isupper() for c in pwd): return False, "Password must contain at least one uppercase letter."
    if not any(c.islower() for c in pwd): return False, "Password must contain at least one lowercase letter."
    if not any(c.isdigit() for c in pwd): return False, "Password must contain at least one number."
    return True, ""

def validate_name_strict(name: str, field_name: str = "Name") -> tuple[bool, str]:
    n = sanitize_string(name)
    if not n: return False, f"{field_name} is required."
    if len(n) < 2 or len(n) > 100: return False, f"{field_name} must be between 2 and 100 characters."
    if not re.match(r"^[a-zA-Z\s\.\'-]+$", n): return False, f"{field_name} can only contain letters, spaces, hyphens, and periods."
    return True, ""

def validate_enum(val: str, allowed: list, field_name: str = "Field") -> tuple[bool, str]:
    if not val or str(val).strip().lower() not in [str(a).lower() for a in allowed]:
        return False, f"Invalid selection for {field_name}. Allowed: {', '.join(map(str, allowed))}."
    return True, ""

def validate_integer_range(val, min_v: int, max_v: int, field_name: str = "Number") -> tuple[bool, str]:
    try:
        v = int(val)
        return (True, "") if min_v <= v <= max_v else (False, f"{field_name} must be between {min_v} and {max_v}.")
    except (ValueError, TypeError): return False, f"{field_name} must be a valid integer."

def validate_float_range(val, min_v: float, max_v: float, field_name: str = "Amount") -> tuple[bool, str]:
    try:
        v = float(val)
        return (True, "") if min_v <= v <= max_v else (False, f"{field_name} must be between {min_v} and {max_v}.")
    except (ValueError, TypeError): return False, f"{field_name} must be a valid number."

def validate_date_string(date_str: str, allow_past: bool = False) -> tuple[bool, str]:
    if not date_str or not str(date_str).strip(): return False, "Preferred date is required."
    try:
        d = datetime.strptime(str(date_str).strip(), "%Y-%m-%d").date()
        if not allow_past and d < date.today(): return False, "Preferred service date cannot be in the past."
        return True, ""
    except ValueError: return False, "Date must be in YYYY-MM-DD format."

def validate_text_field(text: str, min_len: int = 1, max_len: int = 1000, field_name: str = "Text") -> tuple[bool, str]:
    t = sanitize_string(text, max_len + 1)
    if len(t) < min_len: return False, f"{field_name} must be at least {min_len} character(s)."
    if len(t) > max_len: return False, f"{field_name} cannot exceed {max_len} characters."
    return True, ""

ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
MAGIC_SIGNATURES = {"jpg": b"\xFF\xD8\xFF", "jpeg": b"\xFF\xD8\xFF", "png": b"\x89PNG\r\n\x1a\n"}

def validate_and_save_upload(file_storage, target_folder: str = "static/uploads", max_size_mb: float = 5.0) -> tuple[bool, str]:
    if not file_storage or not getattr(file_storage, "filename", None): return False, "No file provided."
    raw = file_storage.filename.strip()
    if "." not in raw: return False, "File must have an image extension."
    ext = raw.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS: return False, f"Invalid file type .{ext}. Allowed: {', '.join(sorted(ALLOWED_IMAGE_EXTENSIONS))}."

    try:
        header = file_storage.read(32)
        file_storage.seek(0, os.SEEK_END)
        size = file_storage.tell()
        file_storage.seek(0)

        if size > int(max_size_mb * 1024 * 1024): return False, f"File size ({size / 1024 / 1024:.1f}MB) exceeds the maximum allowed limit of {max_size_mb}MB."
        if size < 12: return False, "Corrupted or empty file."
        if ext in ("jpg", "jpeg") and not header.startswith(b"\xFF\xD8\xFF"): return False, "File content is not a valid JPEG image."
        if ext == "png" and not header.startswith(b"\x89PNG\r\n\x1a\n"): return False, "File content is not a valid PNG image."
        if ext == "webp" and (not header.startswith(b"RIFF") or b"WEBP" not in header[:16]): return False, "File content is not a valid WebP image."

        os.makedirs(target_folder, exist_ok=True)
        safe_fn = f"{uuid.uuid4().hex}.{ext}"
        dest = os.path.join(target_folder, safe_fn)
        if hasattr(file_storage, "save"): file_storage.save(dest)
        else:
            with open(dest, "wb") as f: f.write(file_storage.read())
        return True, safe_fn
    except Exception as e:
        logger.error(f"Error during file upload: {e}")
        return False, "File upload failed due to a server error."
