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


def _get_session():
    token = request.cookies.get("s")
    store: SessionStore = current_app.extensions["sessions"]
    return store.get(token) if token else None


def _ad_call(view):
    """Run an API view with a per-request AD connection.

    `view(conn, cfg, session)` performs the AD work. Any AdError (bind or
    operation) becomes a 400 JSON error; the connection is always unbound.
    """
    session = _get_session()
    if session is None:
        return jsonify(ok=False, error="authentication required"), 401
    cfg = _cfg()
    try:
        conn = ad_module.connect(cfg, session.ad_user, session.ad_password)
    except ad_module.AdError as e:
        return jsonify(ok=False, error=e.message), 400
    try:
        return view(conn, cfg, session)
    except ad_module.AdError as e:
        return jsonify(ok=False, error=e.message), 400
    finally:
        try:
            conn.unbind()
        except Exception:
            pass


def _parse_int(raw):
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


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
        return render_template("dashboard.html"), 200

    @app.route("/audit", methods=["GET"])
    @require_ad
    def audit_page():
        return render_template("audit.html", entries=audit.recent()), 200

    @app.route("/api/users", methods=["GET"])
    @require_ad
    def api_users():
        q = request.args.get("q", "")

        def _run(conn, cfg, session):
            users = ad_module.search_users(conn, cfg["base_dn"], q)
            return jsonify(users), 200

        return _ad_call(_run)

    @app.route("/api/users/reset-password", methods=["POST"])
    @require_ad
    def api_reset_password():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        dn = data.get("dn")
        password = data.get("password")
        if not isinstance(dn, str) or not dn.strip():
            return jsonify(ok=False, error="dn wajib diisi"), 400
        if not isinstance(password, str) or not password:
            return jsonify(ok=False, error="password wajib diisi"), 400

        def _run(conn, cfg, session):
            ad_module.reset_password(conn, dn, password)
            audit.record(audit.ACTION_RESET_PASSWORD, session.local_admin,
                         session.ad_user, dn, "", "ok")
            return jsonify(ok=True), 200

        return _ad_call(_run)

    @app.route("/api/users/set-disabled", methods=["POST"])
    @require_ad
    def api_set_disabled():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = {}
        dn = data.get("dn")
        disabled = data.get("disabled")
        if not isinstance(dn, str) or not dn.strip():
            return jsonify(ok=False, error="dn wajib diisi"), 400
        if not isinstance(disabled, bool):
            return jsonify(ok=False, error="disabled harus boolean"), 400

        def _run(conn, cfg, session):
            ad_module.set_disabled(conn, dn, disabled)
            action = audit.ACTION_DISABLE if disabled else audit.ACTION_ENABLE
            audit.record(action, session.local_admin, session.ad_user,
                         dn, "", "ok")
            return jsonify(ok=True), 200

        return _ad_call(_run)

    @app.route("/api/audit", methods=["GET"])
    @require_ad
    def api_audit():
        return jsonify(audit.recent()), 200

    @app.route("/settings", methods=["GET", "POST"])
    @require_ad
    def settings():
        if request.method == "GET":
            return render_template("settings.html", cfg=_cfg(), error=None), 200
        session = _get_session()
        base_cfg = _cfg()
        cfg = dict(base_cfg)
        form = request.form
        error = None

        if "dc_host" in form:
            value = form.get("dc_host", "").strip()
            if not value:
                error = "dc_host tidak boleh kosong"
            else:
                cfg["dc_host"] = value
        if error is None and "base_dn" in form:
            value = form.get("base_dn", "").strip()
            if not value:
                error = "base_dn tidak boleh kosong"
            else:
                cfg["base_dn"] = value
        if error is None:
            for field in ("ldaps_port", "http_port"):
                if field in form:
                    value = _parse_int(form.get(field))
                    if value is None or not 1 <= value <= 65535:
                        error = f"{field} harus bilangan bulat 1-65535"
                        break
                    cfg[field] = value
        if error is None and "session_timeout_min" in form:
            value = _parse_int(form.get("session_timeout_min"))
            if value is None or value < 1:
                error = "session_timeout_min harus bilangan bulat >= 1"
            else:
                cfg["session_timeout_min"] = value
        if error is None and "ldaps_verify" in form:
            value = form.get("ldaps_verify", "")
            if value not in {"full", "none"}:
                error = "ldaps_verify harus full atau none"
            else:
                cfg["ldaps_verify"] = value

        new_password = form.get("new_password", "")
        if error is None and new_password:
            if ("confirm_new_password" in form
                    and form.get("confirm_new_password", "") != new_password):
                error = "Konfirmasi password baru tidak cocok"
        if error is None and new_password:
            old_password = form.get("old_password", "")
            if not admin_store.change_own_password(
                    session.local_admin, old_password, new_password):
                error = "Password lama salah atau password baru tidak valid"

        if error is not None:
            return render_template("settings.html", cfg=base_cfg, error=error), 200

        changed = [
            field for field in ("dc_host", "ldaps_port", "base_dn",
                                "http_port", "session_timeout_min",
                                "ldaps_verify")
            if cfg.get(field) != base_cfg.get(field)
        ]
        if new_password:
            changed.append("own_password")
        config.save_config(cfg)
        current_app.extensions["sessions"].timeout_min = cfg["session_timeout_min"]
        audit.record(audit.ACTION_SETTINGS, session.local_admin,
                     session.ad_user, "", ",".join(changed), "ok")
        return redirect("/settings")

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
        form_action = ("/reauth-ad" if action == audit.ACTION_REAUTH_AD
                       else "/login/ad")
        try:
            ad_module.connect(_cfg(), ad_username, ad_password)
        except ad_module.AdError as e:
            limiter.record_failure(key)
            return render_template("login_ad.html", error=e.message,
                                   form_action=form_action), 200
        store.attach_ad(token, ad_username, ad_password)
        audit.record(action, session.local_admin, ad_username,
                     ad_username, "", "ok")
        limiter.reset(key)
        return redirect("/")

    @app.route("/login/ad", methods=["GET", "POST"])
    @require_local
    def login_ad():
        if request.method == "GET":
            return render_template("login_ad.html", error=None,
                                   form_action="/login/ad"), 200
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
