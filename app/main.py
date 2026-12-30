import functools
import socket
import time
from threading import Event, Thread

from flask import (Flask, current_app, jsonify, make_response, redirect,
                   render_template, request)
from werkzeug.serving import make_server

from app import ad, ad_service, admin_store, audit, config
from app.auth import RateLimiter, SessionStore

# Module reference for patching in tests (ruling R6): routes call
# ad_module.connect(...) so tests can patch main.ad_module.connect.
ad_module = ad

# Ruling R6/R7: set by a successful POST /setup; serve() waits on it,
# shuts the old server down and rebinds according to compute_bind().
rebind_event = Event()

_LOCAL_ADDRS = {"127.0.0.1", "::1"}


def compute_bind(is_configured: bool, cfg: dict | None = None) -> tuple[str, int]:
    if config.is_container():
        return ("0.0.0.0", 8080)
    if not is_configured:
        return ("127.0.0.1", 8080)
    port = cfg["http_port"] if cfg and "http_port" in cfg else config.DEFAULTS["http_port"]
    return ("0.0.0.0", port)


def serve():
    cfg = config.load_config()
    host, port = compute_bind(cfg is not None, cfg)
    while True:
        srv = make_server(host, port, app)
        Thread(target=srv.serve_forever, daemon=True).start()
        Thread(target=probe_ad, args=(app,), daemon=True).start()
        rebind_event.wait()
        rebind_event.clear()
        srv.shutdown()
        cfg = config.load_config()
        host, port = compute_bind(cfg is not None, cfg)


def _cfg() -> dict:
    # Ruling R4: fall back to defaults when the tool is not configured.
    cfg = config.load_config() or dict(config.DEFAULTS)
    if config.is_container():
        cfg["http_port"] = 8080
    return cfg


def _set_ad_status(app, ok, username=None, message=""):
    app.extensions["ad_status"] = {
        "ok": ok,
        "username": (username if username is not None
                     else ad_service.current_username() or ""),
        "message": message,
        "checked_at": time.time(),
    }


def _record_ad_status(ok, username, message=""):
    current_app.extensions["ad_status"] = {
        "ok": ok,
        "username": username or "",
        "message": message,
        "checked_at": time.time(),
    }


def probe_ad(app):
    """Bind-test the service account in the background (non-fatal)."""
    try:
        username, password = ad_service.load_credentials()
    except ad_service.AdServiceError as e:
        _set_ad_status(app, False, ad_service.current_username() or "", e.message)
        return
    try:
        conn = ad_module.connect(_cfg(), username, password)
    except ad_module.AdError as e:
        _set_ad_status(app, False, username, e.message)
        return
    try:
        conn.unbind()
    except Exception:
        pass
    _set_ad_status(app, True, username, "")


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
        if session is None:
            if _wants_json():
                return jsonify(ok=False, error="authentication required"), 401
            return redirect("/login")
        try:
            ad_service.load_credentials()
        except ad_service.AdServiceError:
            if _wants_json():
                return jsonify(
                    ok=False,
                    error="service account AD belum diatur atau tidak dapat dibaca"), 401
            return redirect("/settings")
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
    try:
        ad_user, ad_password = ad_service.load_credentials()
    except ad_service.AdServiceError as e:
        return jsonify(ok=False, error=e.message), 400
    session.ad_user = ad_user
    cfg = _cfg()
    try:
        conn = ad_module.connect(cfg, ad_user, ad_password)
    except ad_module.AdError as e:
        _record_ad_status(False, ad_user, e.message)
        return jsonify(ok=False, error=e.message), 400
    _record_ad_status(True, ad_user, "")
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


_GROUPS_CACHE_TTL_S = 60.0


def _get_groups(conn, cfg, session, refresh=False):
    key = (cfg.get("dc_host"), cfg.get("ldaps_port"), cfg["base_dn"])
    cache = getattr(session, "_groups_cache", None)
    now = time.time()
    if (not refresh and cache is not None and cache["key"] == key
            and now - cache["at"] < _GROUPS_CACHE_TTL_S):
        return cache["groups"]
    groups = ad_module.search_groups(conn, cfg["base_dn"])
    session._groups_cache = {"key": key, "at": now, "groups": groups}
    return groups


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=str(config.resource_dir() / "app" / "templates"),
        static_folder=str(config.resource_dir() / "app" / "static"),
    )
    cfg = _cfg()
    app.extensions["sessions"] = SessionStore(cfg["session_timeout_min"])
    app.extensions["limiter"] = RateLimiter()
    app.extensions["ad_status"] = {
        "ok": None,
        "username": ad_service.current_username() or "",
        "message": "",
        "checked_at": None,
    }

    @app.context_processor
    def _inject_ad_status():
        return {
            "ad_status": current_app.extensions.get("ad_status"),
            "is_container": config.is_container(),
        }

    @app.route("/healthz", methods=["GET"])
    def healthz():
        return jsonify(ok=True), 200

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

    @app.route("/api/groups", methods=["GET"])
    @require_ad
    def api_groups():
        def _run(conn, cfg, session):
            groups = _get_groups(conn, cfg, session, refresh=True)
            return jsonify(groups), 200

        return _ad_call(_run)

    @app.route("/api/users", methods=["GET"])
    @require_ad
    def api_users():
        q = request.args.get("q", "")
        group = request.args.get("group", "")
        if not group:
            return jsonify(ok=False, error="group wajib dipilih"), 400

        def _run(conn, cfg, session):
            groups = _get_groups(conn, cfg, session)
            if not any(g["dn"] == group for g in groups):
                return jsonify(ok=False, error="group tidak valid"), 400
            users = ad_module.search_users(conn, group, q)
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
        must_change = data.get("must_change", True)
        if not isinstance(must_change, bool):
            return jsonify(ok=False, error="must_change harus boolean"), 400

        def _run(conn, cfg, session):
            cleared = bool(ad_module.reset_password(
                conn, dn, password, must_change))
            detail = "must_change" if must_change else "default_password"
            if cleared:
                detail += "; cleared_password_never_expires"
            audit.record(audit.ACTION_RESET_PASSWORD, session.local_admin,
                         session.ad_user, dn, detail, "ok")
            payload = {"ok": True}
            if cleared:
                payload["cleared_password_never_expires"] = True
            return jsonify(payload), 200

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

    def _service_view_state():
        username = ad_service.current_username() or ""
        service_error = None
        if ad_service.service_path().is_file():
            try:
                ad_service.load_credentials()
            except ad_service.AdServiceError as e:
                service_error = e.message
        return username, service_error

    def _render_settings(cfg, error=None):
        username, service_error = _service_view_state()
        return render_template("settings.html", cfg=cfg, error=error,
                               service_username=username,
                               service_error=service_error), 200

    @app.route("/settings", methods=["GET", "POST"])
    @require_local
    def settings():
        if request.method == "GET":
            return _render_settings(_cfg())
        session = _get_session()
        base_cfg = _cfg()
        cfg = dict(base_cfg)
        form = request.form
        error = None
        service_changed = False
        service_username = None

        if "ad_service_user" in form or "ad_service_pass" in form:
            submitted_user = form.get("ad_service_user", "").strip()
            submitted_pass = form.get("ad_service_pass", "")
            current_user = ad_service.current_username() or ""
            if submitted_pass:
                if not submitted_user:
                    error = "Username service account wajib diisi"
                else:
                    try:
                        conn = ad_module.connect(
                            base_cfg, submitted_user, submitted_pass)
                    except ad_module.AdError as e:
                        error = f"Uji bind service account gagal: {e.message}"
                    else:
                        try:
                            conn.unbind()
                        except Exception:
                            pass
                        try:
                            ad_service.save_credentials(
                                submitted_user, submitted_pass)
                        except ad_service.AdServiceError as e:
                            error = e.message
                        else:
                            service_changed = True
                            service_username = submitted_user
            elif submitted_user != current_user:
                error = "Password service account wajib diisi saat mengubah username"

        if error is None and "dc_host" in form:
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
                if field not in form:
                    continue
                if field == "http_port" and config.is_container():
                    cfg["http_port"] = 8080
                    continue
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
            elif len(new_password) < 8:
                error = "Password baru minimal 8 karakter"
        if error is None and new_password:
            old_password = form.get("old_password", "")
            if not admin_store.change_own_password(
                    session.local_admin, old_password, new_password):
                error = "Password lama salah atau password baru tidak valid"

        if error is not None:
            return _render_settings(base_cfg, error)

        changed = [
            field for field in ("dc_host", "ldaps_port", "base_dn",
                                "http_port", "session_timeout_min",
                                "ldaps_verify")
            if cfg.get(field) != base_cfg.get(field)
        ]
        if service_changed:
            changed.append("ad_service_account")
            session.ad_user = service_username
            _record_ad_status(True, service_username, "")
        if new_password:
            changed.append("own_password")
        config.save_config(cfg)
        current_app.extensions["sessions"].timeout_min = cfg["session_timeout_min"]
        audit.record(audit.ACTION_SETTINGS, session.local_admin,
                     session.ad_user or ad_service.current_username() or "",
                     "", ",".join(changed), "ok")
        if service_changed:
            return redirect("/")
        return redirect("/settings")

    def _remote_setup_open() -> bool:
        return config.is_container() and config.allow_remote_setup()

    def _setup_allowed() -> bool:
        if config.is_configured():
            return False
        return request.remote_addr in _LOCAL_ADDRS or _remote_setup_open()

    def _setup_done_allowed() -> bool:
        return request.remote_addr in _LOCAL_ADDRS or _remote_setup_open()

    def _setup_defaults() -> dict:
        d = dict(config.DEFAULTS)
        d.update(admin1_user="", admin2_user="", ad_service_user="")
        return d

    def _setup_done_location(http_port: int) -> str:
        # After setup the server rebinds: keep the relative 302 when the
        # port is unchanged, otherwise point at the new origin so the
        # browser follows the redirect to the freshly bound server.
        if config.is_container() or http_port == 8080:
            return "/setup/done"
        host = request.host or "localhost"
        if host.startswith("["):
            host = host[1:].split("]", 1)[0]
        elif host.count(":") == 1:
            host = host.rsplit(":", 1)[0]
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{http_port}/setup/done"

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if not _setup_allowed():
            return "Forbidden", 403
        if request.method == "GET":
            return render_template("setup.html", form=_setup_defaults(),
                                   error=None), 200

        form = request.form
        values = {
            "dc_host": form.get("dc_host", "").strip(),
            "ldaps_port": form.get("ldaps_port", "").strip(),
            "base_dn": form.get("base_dn", "").strip(),
            "http_port": form.get("http_port", "").strip(),
            "ldaps_verify": form.get("ldaps_verify", ""),
            "ad_service_user": form.get("ad_service_user", "").strip(),
            "admin1_user": form.get("admin1_user", "").strip(),
            "admin2_user": form.get("admin2_user", "").strip(),
        }
        ad_service_pass = form.get("ad_service_pass", "")
        admin1_pass = form.get("admin1_pass", "")
        admin2_pass = form.get("admin2_pass", "")
        if config.is_container():
            values["http_port"] = "8080"

        error = None
        if not values["dc_host"]:
            error = "dc_host tidak boleh kosong"
        elif not values["base_dn"]:
            error = "base_dn tidak boleh kosong"
        elif values["ldaps_verify"] not in {"full", "none"}:
            error = "ldaps_verify harus full atau none"
        if error is None:
            for field in ("ldaps_port", "http_port"):
                value = _parse_int(values[field])
                if value is None or not 1 <= value <= 65535:
                    error = f"{field} harus bilangan bulat 1-65535"
                    break
                values[field] = value
        if error is None:
            if not values["admin1_user"] or not values["admin2_user"]:
                error = "Username admin tidak boleh kosong"
            elif values["admin1_user"] == values["admin2_user"]:
                error = "Username admin harus berbeda"
            elif len(admin1_pass) < 8 or len(admin2_pass) < 8:
                error = "Password admin minimal 8 karakter"
        if error is None:
            if not values["ad_service_user"] or not ad_service_pass:
                error = "Username dan password service account AD wajib diisi"

        cfg = {
            "dc_host": values["dc_host"],
            "ldaps_port": values["ldaps_port"],
            "base_dn": values["base_dn"],
            "http_port": values["http_port"],
            "ldaps_verify": values["ldaps_verify"],
            "session_timeout_min": config.DEFAULTS["session_timeout_min"],
        }
        if error is None:
            try:
                conn = ad_module.connect(
                    cfg, values["ad_service_user"], ad_service_pass)
            except ad_module.AdError as e:
                error = f"Uji bind service account gagal: {e.message}"
            else:
                try:
                    conn.unbind()
                except Exception:
                    pass

        if error is None:
            try:
                admin_store.create_admins([
                    (values["admin1_user"], admin1_pass),
                    (values["admin2_user"], admin2_pass),
                ])
            except ValueError:
                error = "Data admin tidak valid (username duplikat atau password terlalu panjang)"

        if error is None:
            try:
                ad_service.save_credentials(
                    values["ad_service_user"], ad_service_pass)
            except ad_service.AdServiceError as e:
                error = e.message

        if error is not None:
            return render_template("setup.html", form=values, error=error), 200

        config.save_config(cfg)
        _record_ad_status(True, values["ad_service_user"], "")
        audit.record(audit.ACTION_SETUP, "setup", None, "", "", "ok")
        rebind_event.set()
        return redirect(_setup_done_location(values["http_port"]))

    @app.route("/setup/done", methods=["GET"])
    def setup_done():
        if not _setup_done_allowed():
            return "Forbidden", 403
        cfg = _cfg()
        try:
            lan_ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            lan_ip = "<ip-laptop>"
        return render_template("setup_done.html", lan_ip=lan_ip,
                               http_port=cfg["http_port"]), 200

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
            token = current_app.extensions["sessions"].create_local(
                username, ad_service.current_username() or "")
            audit.record(audit.ACTION_LOGIN_LOCAL, username, None,
                         username, "", "ok")
            limiter.reset(key)
            resp = make_response(redirect("/"))
            resp.set_cookie("s", token, httponly=True, samesite="Lax")
            return resp
        limiter.record_failure(key)
        return render_template("login.html",
                               error="Username atau password salah"), 200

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

    if config.is_container():
        Thread(target=probe_ad, args=(app,), daemon=True).start()

    return app


app = create_app()


if __name__ == "__main__":
    serve()
