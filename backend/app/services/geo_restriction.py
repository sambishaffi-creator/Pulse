"""
Geo-restriction (Kenya-only) and optional VPN/proxy blocking.

Three supported modes (see config.py GEO_RESTRICTION_MODE):

  "off"        - fully disabled (default). The app works out-of-the-box with
                 no external dependency or configuration required.

  "cloudflare" - the RECOMMENDED production setup. Put the site behind
                 Cloudflare (free tier is enough), configure a Cloudflare
                 Firewall Rule to block non-Kenya traffic and challenge
                 known VPN/proxy/hosting-provider IPs there (Cloudflare
                 already maintains those databases), and set this mode so
                 the Flask app trusts the `CF-IPCountry` header Cloudflare
                 attaches to every request as a defence-in-depth backstop.
                 This is fast (no extra network call per request) and hard
                 to bypass, because blocked requests never even reach the
                 backend.

  "api"        - a self-hosted fallback for deployments NOT behind
                 Cloudflare. Looks up each new client IP's country via a
                 free geo-IP HTTP API (ip-api.com by default), with a
                 simple in-memory TTL cache so the same IP isn't looked up
                 on every single request. This is intentionally "fail
                 open": if the lookup errors or times out, the request is
                 allowed through rather than risking a third-party outage
                 taking down the whole site (configurable via
                 GEO_FAIL_MODE).

VPN/proxy detection has no good free equivalent - it is disabled unless a
paid provider API key (IPQualityScore by default) is configured via
VPN_CHECK_API_KEY. Being honest about this rather than pretending to fully
solve it: no provider (free or paid) catches every VPN, and there will
always be some false positives (e.g. a Kenyan student on a corporate VPN).
"""
import time
import logging
import requests
from flask import request, jsonify, current_app

logger = logging.getLogger(__name__)

# Simple in-memory cache: {ip: (country_code, expires_at_epoch)}. Fine for a
# single backend instance; move to Redis if you scale to multiple instances
# (same caveat as the rate limiter - see Section 3 of the scaling report).
_country_cache = {}
_vpn_cache = {}

# Paths that must always be reachable regardless of geography (health
# checks, and the Safaricom Daraja payment callback if/when implemented,
# which will come from Safaricom's servers, not a student's browser).
EXEMPT_PATH_PREFIXES = ("/api/health", "/api/payments/callback", "/api/internal/cron")


def _client_ip() -> str:
    # X-Forwarded-For is only trusted when the deployment has explicitly
    # declared trusted proxy hops (TRUST_PROXY_HOPS > 0), matching the same
    # policy already used by app/services/access_control.py and the
    # ProxyFix setup in app/__init__.py. Blindly trusting this
    # client-supplied header regardless of that setting would let any
    # request forge its own IP (e.g. "X-Forwarded-For: 127.0.0.1" to hit
    # GEO_BYPASS_IPS, or any Kenya-geolocated IP to defeat the country
    # check entirely) whenever the app is not actually sitting behind a
    # proxy that overwrites/strips inbound X-Forwarded-For.
    proxy_hops = int(current_app.config.get("TRUST_PROXY_HOPS", 0) or 0)
    if proxy_hops > 0:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            # The trustworthy hop is the proxy_hops-th entry counted from
            # the right (each configured proxy appends one entry); the
            # entries to its left may be attacker-controlled.
            parts = [p.strip() for p in forwarded.split(",") if p.strip()]
            if len(parts) >= proxy_hops:
                return parts[-proxy_hops]
    return request.remote_addr or ""


def _valid_ip(value: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _prune(cache: dict, limit: int = 10000):
    """Keep the in-memory lookup caches bounded."""
    if len(cache) > limit:
        now = time.time()
        for key in [k for k, v in cache.items() if v[1] <= now]:
            cache.pop(key, None)
        while len(cache) > limit:
            cache.pop(next(iter(cache)))


def _lookup_country_via_api(ip: str):
    now = time.time()
    cached = _country_cache.get(ip)
    if cached and cached[1] > now:
        return cached[0]

    if not _valid_ip(ip):
        return None
    ttl = current_app.config["GEO_CACHE_TTL_SECONDS"]
    url = current_app.config["GEO_API_URL"].format(ip=ip)
    try:
        resp = requests.get(url, timeout=3)
        data = resp.json()
        if data.get("status") == "success" or data.get("countryCode"):
            country = data.get("countryCode")
            _country_cache[ip] = (country, now + ttl)
            _prune(_country_cache)
            return country
    except Exception as exc:  # noqa: BLE001 - never let a geo-lookup failure crash a request
        logger.warning("[geo_restriction] country lookup failed for %s: %s", ip, exc)
    return None


def _is_vpn_or_proxy(ip: str) -> bool:
    if not current_app.config.get("VPN_CHECK_ENABLED"):
        return False
    if not current_app.config.get("VPN_CHECK_API_KEY"):
        logger.warning("[geo_restriction] VPN_CHECK_ENABLED is true but VPN_CHECK_API_KEY is unset - skipping check.")
        return False

    now = time.time()
    cached = _vpn_cache.get(ip)
    if cached and cached[1] > now:
        return cached[0]

    url = current_app.config["VPN_CHECK_API_URL"].format(key=current_app.config["VPN_CHECK_API_KEY"], ip=ip)
    try:
        resp = requests.get(url, timeout=3)
        data = resp.json()
        flagged = bool(data.get("proxy") or data.get("vpn") or data.get("tor"))
        _vpn_cache[ip] = (flagged, now + current_app.config["GEO_CACHE_TTL_SECONDS"])
        return flagged
    except Exception as exc:  # noqa: BLE001
        logger.warning("[geo_restriction] VPN check failed for %s: %s", ip, exc)
        return False


def enforce_geo_restriction():
    """Registered as a Flask before_request hook. Returns None to let the
    request proceed, or a Flask response tuple to short-circuit it."""
    mode = current_app.config.get("GEO_RESTRICTION_MODE", "off")
    if mode == "off":
        return None

    if request.method == "OPTIONS" or any(request.path.startswith(p) for p in EXEMPT_PATH_PREFIXES):
        return None

    ip = _client_ip()
    if ip in current_app.config.get("GEO_BYPASS_IPS", []):
        return None

    country = None
    if mode == "cloudflare":
        # Any client can send this header unless the origin is reachable ONLY
        # through Cloudflare, so it is ignored unless the operator confirms that.
        if not current_app.config.get("GEO_TRUST_CF_HEADER", False):
            current_app.logger.warning("[geo] GEO_RESTRICTION_MODE=cloudflare but GEO_TRUST_CF_HEADER is not true; "
                                       "ignoring CF-IPCountry and using the IP lookup instead.")
            country = _lookup_country_via_api(ip)
        else:
            country = request.headers.get("CF-IPCountry")
        # Cloudflare sends "XX" for IPs it cannot resolve, and "T1" for Tor
        # exit nodes - treat both as "unknown", not as a confirmed country.
        if country in ("XX", "T1", None, ""):
            country = None
    elif mode == "api":
        country = _lookup_country_via_api(ip)

    allowed_country = current_app.config.get("GEO_ALLOWED_COUNTRY", "KE")

    if country is None:
        # Could not determine the country at all (lookup failed, or no
        # Cloudflare header present because Cloudflare isn't actually in
        # front of this deployment yet).
        if current_app.config.get("GEO_FAIL_MODE", "open") == "closed":
            return jsonify({"error": "Unable to verify your location. Please try again later."}), 403
        return None

    if country != allowed_country:
        return jsonify({"error": "This service is only available within Kenya."}), 403

    if _is_vpn_or_proxy(ip):
        return jsonify({
            "error": "Access via VPN or proxy services is not permitted. "
                     "Please disable your VPN/proxy and try again."
        }), 403

    return None
