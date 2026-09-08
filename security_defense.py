import os, time, logging, threading
from collections import defaultdict
from flask import request, render_template, jsonify

logger = logging.getLogger("chimneycare.security")

MAX_AUTH_FAILURES = int(os.environ.get("SEC_MAX_AUTH_FAILURES", "5"))
AUTH_FAILURE_WINDOW = int(os.environ.get("SEC_AUTH_WINDOW_SECONDS", "300"))
MAX_SCAN_STRIKES = int(os.environ.get("SEC_MAX_SCAN_STRIKES", "5"))
SCAN_STRIKE_WINDOW = int(os.environ.get("SEC_SCAN_WINDOW_SECONDS", "300"))
DEFAULT_BAN_DURATION = int(os.environ.get("SEC_BAN_DURATION_SECONDS", "900"))

HONEYPOT_PATHS = {
    "/admin", "/admin/", "/wp-admin", "/wp-login.php", "/administrator", "/phpmyadmin",
    "/pma", "/.env", "/.git", "/.git/config", "/config.json", "/config.yaml",
    "/xmlrpc.php", "/actuator", "/actuator/health", "/api/v1/admin", "/cpanel"
}

def get_real_client_ip() -> str:
    cf = request.headers.get("CF-Connecting-IP")
    if cf and cf.strip(): return cf.strip()
    xf = request.headers.get("X-Forwarded-For")
    if xf:
        ips = [ip.strip() for ip in xf.split(",") if ip.strip()]
        if ips: return ips[0]
    xr = request.headers.get("X-Real-IP")
    return xr.strip() if xr and xr.strip() else request.remote_addr or "127.0.0.1"

class ThreatDefenseManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._auth_failures, self._scanner_strikes, self._banned_ips = defaultdict(list), defaultdict(list), {}
        self._whitelist = {ip.strip() for ip in os.environ.get("SEC_IP_WHITELIST", "127.0.0.1,::1").split(",") if ip.strip()}

    def is_whitelisted(self, ip: str) -> bool: return ip in self._whitelist

    def is_ip_banned(self, ip: str) -> tuple[bool, int]:
        if self.is_whitelisted(ip): return False, 0
        now = time.time()
        with self._lock:
            expiry = self._banned_ips.get(ip)
            if not expiry: return False, 0
            if now < expiry: return True, int(expiry - now)
            del self._banned_ips[ip]
            return False, 0

    def ban_ip(self, ip: str, duration: int = DEFAULT_BAN_DURATION, reason: str = "security_violations"):
        if self.is_whitelisted(ip): return
        with self._lock: self._banned_ips[ip] = time.time() + duration
        logger.critical(f"[AUTO-BAN] IP {ip} banned for {duration}s. Reason: {reason}")

    def _record_strike(self, container, ip, window, max_s, label):
        if self.is_whitelisted(ip): return False
        now = time.time()
        with self._lock:
            container[ip] = [t for t in container[ip] if t > now - window] + [now]
            count = len(container[ip])
            logger.warning(f"[SECURITY] {label} from IP {ip} ({count}/{max_s} in {window // 60}m)")
            if count >= max_s:
                self._banned_ips[ip] = now + DEFAULT_BAN_DURATION
                container[ip] = []
                logger.critical(f"[AUTO-BAN] IP {ip} banned for {DEFAULT_BAN_DURATION // 60}m due to {count} {label.lower()}.")
                return True
        return False

    def record_auth_failure(self, ip: str) -> bool:
        return self._record_strike(self._auth_failures, ip, AUTH_FAILURE_WINDOW, MAX_AUTH_FAILURES, "Failed auth attempt")

    def record_honeypot_hit(self, ip: str, path: str) -> bool:
        return self._record_strike(self._scanner_strikes, ip, SCAN_STRIKE_WINDOW, MAX_SCAN_STRIKES, f"Honeypot probe '{path}'")

    def record_auth_success(self, ip: str):
        with self._lock: self._auth_failures.pop(ip, None)

    def unban_ip(self, ip: str):
        with self._lock:
            for d in (self._banned_ips, self._auth_failures, self._scanner_strikes): d.pop(ip, None)

    def reset_all(self):
        with self._lock:
            for d in (self._banned_ips, self._auth_failures, self._scanner_strikes): d.clear()

defense_manager = ThreatDefenseManager()

def init_security_defense(app):
    @app.before_request
    def check_ip_ban_middleware():
        path = request.path
        if path == "/health" or path.startswith("/static/"): return None
        client_ip = get_real_client_ip()
        is_banned, rem = defense_manager.is_ip_banned(client_ip)
        if is_banned:
            mins = max(1, rem // 60)
            logger.warning(f"[BLOCKED] IP {client_ip} on {path}. Cooldown: {rem}s")
            if request.is_json or path.startswith("/api/"):
                return jsonify({"error": "Too Many Requests / IP Banned", "message": f"IP blocked. Retry after {mins}m.", "cooldown_seconds": rem}), 429
            return render_template("errors/error.html", error_code=429, error_title="Access Temporarily Blocked", error_message=f"Your IP address has been temporarily restricted due to suspicious activity. Access will automatically restore in approximately {mins} minute(s)."), 429

        clean_path = path.rstrip("/").lower()
        if clean_path in [p.rstrip("/").lower() for p in HONEYPOT_PATHS] or any(path.startswith(p) for p in ("/admin/", "/.env", "/.git")):
            defense_manager.record_honeypot_hit(client_ip, path)
            return render_template("errors/error.html", error_code=404, error_title="Page Not Found", error_message="The requested resource could not be found."), 404
        return None
