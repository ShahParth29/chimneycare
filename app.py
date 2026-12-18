import os, logging
from datetime import datetime, timezone
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("chimneycare.app")

from flask import Flask, render_template, session, request, jsonify, send_from_directory
from flask_wtf.csrf import CSRFProtect, CSRFError
from flask_limiter import Limiter
from security_defense import init_security_defense, get_real_client_ip
from pricing import get_pricing_context, BUSINESS_NAME

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or os.urandom(32).hex()
app.config.update({"SESSION_COOKIE_HTTPONLY": True, "SESSION_COOKIE_SAMESITE": "Lax", "MAX_CONTENT_LENGTH": 16 * 1024 * 1024})
if os.environ.get("FLASK_ENV") == "production": app.config["SESSION_COOKIE_SECURE"] = True

csrf = CSRFProtect(app)
init_security_defense(app)

def get_auth_rate_limit_key():
    ip, fid = get_real_client_ip(), (request.form.get("email") or request.form.get("phone") or "").strip().lower()
    return f"{ip}:{fid}" if fid else ip

limiter = Limiter(get_real_client_ip, app=app, default_limits=[os.environ.get("RATELIMIT_DEFAULT", "200 per hour")], storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"))

from blueprints.auth import auth_bp
from blueprints.services import services_bp
from blueprints.repair import repair_bp
from blueprints.marketplace import marketplace_bp
from blueprints.admin import admin_bp

for bp in (auth_bp, services_bp, repair_bp, marketplace_bp, admin_bp): app.register_blueprint(bp)

rl_auth = os.environ.get("RATELIMIT_AUTH", "5 per minute, 20 per hour")
for fn in ("auth.login", "auth.register", "auth.forgot_password", "auth.admin_login", "auth.verify_otp"):
    limiter.limit(rl_auth, key_func=get_auth_rate_limit_key)(app.view_functions[fn])
limiter.limit(os.environ.get("RATELIMIT_API", "30 per minute"))(app.view_functions["marketplace.validate_promo"])

@app.route("/health", methods=["GET", "HEAD"])
@limiter.exempt
def health_check():
    return jsonify({"success": True, "message": "Server is healthy", "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}), 200

@app.route("/sitemap.xml")
@limiter.exempt
def sitemap():
    base, today = "https://chimneycare.onrender.com", datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pages = [("/", "weekly", "1.0"), ("/services", "weekly", "0.9"), ("/services/amc", "weekly", "0.8"), ("/marketplace", "daily", "0.8"), ("/repair", "weekly", "0.7"), ("/about", "monthly", "0.6"), ("/contact", "monthly", "0.6"), ("/faq", "monthly", "0.7"), ("/service-areas", "monthly", "0.5"), ("/terms", "yearly", "0.3"), ("/privacy", "yearly", "0.3")]
    urls = "\n".join(f"  <url><loc>{base}{p}</loc><lastmod>{today}</lastmod><changefreq>{cf}</changefreq><priority>{pr}</priority></url>" for p, cf, pr in pages)
    res = app.response_class(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}\n</urlset>', mimetype="application/xml")
    res.headers["Cache-Control"] = "public, max-age=3600"
    return res

@app.route("/favicon.ico")
@limiter.exempt
def favicon():
    return send_from_directory(os.path.join(app.root_path, "static", "images"), "favicon.ico", mimetype="image/vnd.microsoft.icon")

@app.route("/robots.txt")
@limiter.exempt
def robots():
    txt = "User-agent: *\nAllow: /\nUser-agent: Googlebot\nAllow: /\nUser-agent: Google-Extended\nAllow: /\nUser-agent: Googlebot-News\nAllow: /\nDisallow: /auth/\nDisallow: /services/book\nDisallow: /services/my-bookings\nDisallow: /dashboard\nSitemap: https://chimneycare.onrender.com/sitemap.xml\n"
    res = app.response_class(txt, mimetype="text/plain")
    res.headers["Cache-Control"] = "public, max-age=86400"
    return res

@app.context_processor
def inject_user():
    """Make current user, business name, and centralized pricing available in all templates."""
    return {
        "current_user": session.get("user"),
        "business_name": BUSINESS_NAME,
        "pricing": get_pricing_context(),
    }

def _err(code, title, msg):
    return render_template("errors/error.html", error_code=code, error_title=title, error_message=msg), code

@app.errorhandler(CSRFError)
def handle_csrf(e):
    logger.warning(f"CSRF Error: {e} from IP {get_real_client_ip()}")
    return _err(400, "Security Verification Failed", "Your security session token has expired or is invalid. Please refresh the page and try again.")

@app.errorhandler(400)
def bad_request(e): return _err(400, "Invalid Request", "The request could not be processed due to invalid parameters or formatting.")

@app.errorhandler(404)
def not_found(e): return _err(404, "Page Not Found", "The page you're looking for doesn't exist or has been moved.")

@app.errorhandler(403)
def forbidden(e):
    logger.warning(f"403 Forbidden on {request.path} from IP {get_real_client_ip()}")
    return _err(403, "Access Denied", "You do not have the required permissions to access this resource.")

@app.errorhandler(429)
def ratelimit_handler(e):
    logger.warning(f"429 Rate limit exceeded on {request.path} from IP {get_real_client_ip()}")
    return _err(429, "Too Many Requests", "Too many requests have been received. Please wait a moment before trying again.")

@app.errorhandler(500)
def server_error(e):
    logger.error(f"Internal server error at {request.path}: {e}", exc_info=True)
    return _err(500, "Service Temporarily Unavailable", "An unexpected error occurred while processing your request. Our technical team has been notified.")

@app.after_request
def add_security_headers(response):
    response.headers.update({"X-Frame-Options": "SAMEORIGIN", "X-Content-Type-Options": "nosniff", "X-XSS-Protection": "1; mode=block", "Referrer-Policy": "strict-origin-when-cross-origin", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"})
    if os.environ.get("FLASK_ENV") == "production": response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    return response

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1", host="0.0.0.0", port=5000)
