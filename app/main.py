import functools

from flask import (Flask, current_app, jsonify, make_response, redirect,
                   render_template, request)

from app import ad, admin_store, audit, config
from app.auth import RateLimiter, SessionStore

# Module reference for patching in tests (ruling R6): routes call
# ad_module.connect(...) so tests can patch main.ad_module.connect.
ad_module = ad


def _cfg() -> dict:
    # Ruling R4: fall back to defaults when the tool is not configured.
    return config.load_config() or dict(config.DEFAULTS)


def _wants_json() -> bool:
    return request.path.startswith("/api/")


def require_local(view):
    """Require an existing local session (layer 1) for this view."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        token = request.cookies.get("s")
        store: SessionStore = current_app.extensions["sessions"]
        session = store.get(token) if token else None
        if session is None:
            if _wants_json():
                return jsonify(ok=False, error="authentication required"), 401
            return redirect("/login")
        return view(*args, **kwargs)

    return wrapper


def require_ad(view):
    """Require local session + valid AD layer (both login layers)."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        token = request.cookies.get("s")
        store: SessionStore = current_app.extensions["sessions"]
        session = store.get(token) if token else None
        if session is None or not session.ad_ok:
            if _wants_json():
                return jsonify(ok=False, error="AD authentication required"), 401
            return redirect("/login/ad")
        return view(*args, **kwargs)

    return wrapper


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(config.resource_dir() / "app" / "templates"),
        static_folder=str(config.resource_dir() / "app" / "static"),
    )
    cfg = _cfg()
    app.extensions["sessions"] = SessionStore(cfg["session_timeout_min"])
    app.extensions["limiter"] = RateLimiter()

    @app.before_request
    def _refresh_session():
        # get() applies the idle timeout (dropping AD credentials when
        # expired) before sliding last_active forward; a raw touch() here
        # would mask the timeout from the guards.
        token = request.cookies.get("s")
        if token:
            current_app.extensions["sessions"].get(token)

    @app.route("/", methods=["GET"])
    @require_ad
    def index():
        # Placeholder dashboard (real one arrives in Task 6).
        return "dashboard placeholder", 200

    @app.route("/api/users", methods=["GET"])
    @require_ad
    def api_users():
        # Minimal guarded endpoint so the AD guard is exercised by tests;
        # Task 6 replaces the body with the real user search.
        return jsonify(ok=True, users=[]), 200

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html", error=None), 200
        limiter: RateLimiter = current_app.extensions["limiter"]
        key = request.remote_addr or "unknown"
        if not limiter.allowed(key):
            return "Terlalu banyak percobaan gagal; coba lagi nanti", 429
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        if admin_store.verify_admin(username, password):
            token = current_app.extensions["sessions"].create_local(username)
            audit.record(audit.ACTION_LOGIN_LOCAL, username, None,
                         username, "", "ok")
            limiter.reset(key)
            resp = make_response(redirect("/login/ad"))
            resp.set_cookie("s", token, httponly=True, samesite="Lax")
            return resp
        limiter.record_failure(key)
        return render_template("login.html",
                               error="Username atau password salah"), 200

    def _ad_login(action: str):
        """Shared body of /login/ad and /reauth-ad (bind + attach + audit)."""
        limiter: RateLimiter = current_app.extensions["limiter"]
        key = request.remote_addr or "unknown"
        if not limiter.allowed(key):
            return "Terlalu banyak percobaan gagal; coba lagi nanti", 429
        token = request.cookies.get("s")
        store: SessionStore = current_app.extensions["sessions"]
        session = store.get(token) if token else None
        if session is None:
            return redirect("/login")
        ad_username = request.form.get("ad_username", "")
        ad_password = request.form.get("ad_password", "")
        try:
            ad_module.connect(_cfg(), ad_username, ad_password)
        except ad_module.AdError as e:
            limiter.record_failure(key)
            return render_template("login_ad.html", error=e.message), 200
        store.attach_ad(token, ad_username, ad_password)
        audit.record(action, session.local_admin, ad_username,
                     ad_username, "", "ok")
        limiter.reset(key)
        return redirect("/")

    @app.route("/login/ad", methods=["GET", "POST"])
    @require_local
    def login_ad():
        if request.method == "GET":
            return render_template("login_ad.html", error=None), 200
        return _ad_login(audit.ACTION_LOGIN_AD)

    @app.route("/reauth-ad", methods=["POST"])
    @require_local
    def reauth_ad():
        return _ad_login(audit.ACTION_REAUTH_AD)

    @app.route("/logout", methods=["POST"])
    def logout():
        token = request.cookies.get("s")
        store: SessionStore = current_app.extensions["sessions"]
        session = store.get(token) if token else None
        if session is not None:
            audit.record(audit.ACTION_LOGOUT, session.local_admin,
                         session.ad_user or "", "", "", "ok")
            store.destroy(token)
        resp = make_response(redirect("/login"))
        resp.delete_cookie("s")
        return resp

    return app


app = create_app()
