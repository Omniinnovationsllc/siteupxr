"""
SiteUpXR - Website Monitoring Dashboard
"""
import os
import json
import logging
import threading
from datetime import datetime, timezone
from functools import wraps

from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, jsonify, send_from_directory, session
)
from flask_socketio import SocketIO
import bcrypt

from config import Config
from models import (
    init_db, get_db,
    create_site, get_all_sites, get_site, update_site, delete_site,
    get_latest_check, get_checks_for_site, get_all_latest_checks,
    get_uptime_history, get_health_events, resolve_health_event,
    delete_health_event, get_notifications, set_setting, get_setting,
    create_health_event,
)
from monitor import run_all_checks, run_check_for_site, set_baseline
from notifier import (
    notify_site_down, notify_site_recovered,
    notify_visual_change, notify_ssl_issue
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config.from_object(Config)
socketio = SocketIO(app, async_mode="threading", cors_allowed_origins="*")

# Ensure dirs exist
os.makedirs(Config.SCREENSHOTS_DIR, exist_ok=True)
os.makedirs(Config.BASELINES_DIR, exist_ok=True)

# Initialize database
init_db()

# Ensure admin user exists
def ensure_admin():
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE username = ?",
                        (Config.ADMIN_USERNAME,)).fetchone()
    if not user:
        pw_hash = bcrypt.hashpw(Config.ADMIN_PASSWORD.encode(), bcrypt.gensalt()).decode()
        conn.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)",
                     (Config.ADMIN_USERNAME, pw_hash))
        conn.commit()
    conn.close()

ensure_admin()


# --- Auth ---

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE username = ?",
                            (username,)).fetchone()
        conn.close()
        if user and bcrypt.checkpw(password.encode(), user["password_hash"].encode()):
            session["logged_in"] = True
            session["username"] = username
            return redirect(url_for("dashboard"))
        flash("Invalid credentials", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# --- Dashboard ---

@app.route("/")
@login_required
def dashboard():
    sites = get_all_sites()
    latest_checks = get_all_latest_checks()
    unresolved_events = get_health_events(unresolved_only=True)
    return render_template("dashboard.html",
                           sites=sites,
                           latest_checks=latest_checks,
                           events=unresolved_events)


# --- API endpoints ---

@app.route("/api/status")
@login_required
def api_status():
    """Get current status of all sites for live updates."""
    latest = get_all_latest_checks()
    sites = get_all_sites()
    data = []
    for site in sites:
        check = None
        for c in latest:
            if c["site_id"] == site["id"]:
                check = c
                break
        site_data = {
            "id": site["id"],
            "name": site["name"],
            "url": site["url"],
            "is_active": bool(site["is_active"]),
            "status_code": check["status_code"] if check else None,
            "response_time_ms": check["response_time_ms"] if check else None,
            "is_up": bool(check["is_up"]) if check else None,
            "ssl_valid": bool(check["ssl_valid"]) if check else None,
            "screenshot_path": check["screenshot_path"] if check else None,
            "diff_percent": check["diff_percent"] if check else None,
            "diff_flagged": bool(check["diff_flagged"]) if check else None,
            "error_message": check["error_message"] if check else None,
            "checked_at": check["checked_at"] if check else None,
        }
        data.append(site_data)
    return jsonify(data)


@app.route("/api/site/<int:site_id>/history")
@login_required
def api_site_history(site_id):
    """Get check history for uptime bar visualization."""
    hours = request.args.get("hours", 72, type=int)
    history = get_uptime_history(site_id, hours)
    return jsonify([{"is_up": bool(h["is_up"]), "checked_at": h["checked_at"]} for h in history])


@app.route("/api/site/<int:site_id>/checks")
@login_required
def api_site_checks(site_id):
    """Get detailed check history."""
    limit = request.args.get("limit", 50, type=int)
    checks = get_checks_for_site(site_id, limit)
    return jsonify([dict(c) for c in checks])


@app.route("/api/events")
@login_required
def api_events():
    """Get health events."""
    unresolved = request.args.get("unresolved", "false") == "true"
    events = get_health_events(unresolved_only=unresolved, limit=100)
    return jsonify([dict(e) for e in events])


@app.route("/api/notifications")
@login_required
def api_notifications():
    notifications = get_notifications(limit=50)
    return jsonify([dict(n) for n in notifications])


# --- Site CRUD ---

@app.route("/sites")
@login_required
def sites_list():
    sites = get_all_sites()
    return render_template("sites.html", sites=sites)


@app.route("/sites/add", methods=["POST"])
@login_required
def site_add():
    name = request.form.get("name", "").strip()
    url = request.form.get("url", "").strip()
    interval = request.form.get("check_interval", 30, type=int)
    threshold = request.form.get("diff_threshold", 5.0, type=float)

    if not name or not url:
        flash("Name and URL are required", "error")
        return redirect(url_for("sites_list"))

    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    site = create_site(name, url, interval, threshold)
    if site:
        flash(f"Site '{name}' added successfully", "success")
    else:
        flash(f"Site with URL '{url}' already exists", "error")
    return redirect(url_for("sites_list"))


@app.route("/sites/<int:site_id>/edit", methods=["POST"])
@login_required
def site_edit(site_id):
    data = request.form.to_dict()
    if "is_active" in data:
        data["is_active"] = 1 if data["is_active"] == "on" else 0
    else:
        data["is_active"] = 0
    if "check_interval" in data:
        data["check_interval"] = int(data["check_interval"])
    if "diff_threshold" in data:
        data["diff_threshold"] = float(data["diff_threshold"])
    update_site(site_id, **data)
    flash("Site updated", "success")
    return redirect(url_for("site_detail", site_id=site_id))


@app.route("/sites/<int:site_id>/delete", methods=["POST"])
@login_required
def site_delete(site_id):
    delete_site(site_id)
    flash("Site deleted", "success")
    return redirect(url_for("sites_list"))


@app.route("/sites/<int:site_id>")
@login_required
def site_detail(site_id):
    site = get_site(site_id)
    if not site:
        flash("Site not found", "error")
        return redirect(url_for("sites_list"))
    checks = get_checks_for_site(site_id, limit=50)
    latest = get_latest_check(site_id)
    events = get_health_events(site_id=site_id, limit=20)
    return render_template("site_detail.html", site=site, checks=checks,
                           latest=latest, events=events)


@app.route("/sites/<int:site_id>/set-baseline", methods=["POST"])
@login_required
def site_set_baseline(site_id):
    latest = get_latest_check(site_id)
    if latest and latest["screenshot_path"]:
        if set_baseline(site_id, latest["screenshot_path"]):
            flash("Baseline screenshot set successfully", "success")
        else:
            flash("Failed to set baseline", "error")
    else:
        flash("No screenshot available to use as baseline", "error")
    return redirect(url_for("site_detail", site_id=site_id))


# --- Health Events CRUD ---

@app.route("/health")
@login_required
def health_tracker():
    events = get_health_events(limit=100)
    return render_template("health.html", events=events)


@app.route("/health/<int:event_id>/resolve", methods=["POST"])
@login_required
def health_resolve(event_id):
    resolve_health_event(event_id)
    flash("Event resolved", "success")
    return redirect(url_for("health_tracker"))


@app.route("/health/<int:event_id>/delete", methods=["POST"])
@login_required
def health_delete(event_id):
    delete_health_event(event_id)
    flash("Event deleted", "success")
    return redirect(url_for("health_tracker"))


# --- Settings ---

@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings_page():
    if request.method == "POST":
        for key in ["check_interval", "diff_threshold", "smtp_server", "smtp_port",
                     "smtp_username", "smtp_password", "notification_email", "webhook_url"]:
            val = request.form.get(key)
            if val is not None:
                set_setting(key, val)
        flash("Settings saved", "success")
        return redirect(url_for("settings_page"))

    settings = {
        "check_interval": get_setting("check_interval", str(Config.CHECK_INTERVAL)),
        "diff_threshold": get_setting("diff_threshold", str(Config.DIFF_THRESHOLD)),
        "smtp_server": get_setting("smtp_server", Config.SMTP_SERVER),
        "smtp_port": get_setting("smtp_port", str(Config.SMTP_PORT)),
        "smtp_username": get_setting("smtp_username", Config.SMTP_USERNAME),
        "notification_email": get_setting("notification_email", Config.NOTIFICATION_EMAIL),
        "webhook_url": get_setting("webhook_url", Config.WEBHOOK_URL),
    }
    return render_template("settings.html", settings=settings)


# --- Manual check trigger ---

@app.route("/api/check/all", methods=["POST"])
@login_required
def trigger_check_all():
    def _run():
        results = run_all_checks()
        # Send notifications based on results
        for r in results:
            if "error" in r:
                continue
            site = get_site(r["site_id"])
            if not site:
                continue
            if not r.get("is_up"):
                notify_site_down(site["name"], site["url"],
                                 r.get("error_message", "Unknown error"))
            if r.get("diff_flagged"):
                notify_visual_change(site["name"], site["url"],
                                     r.get("diff_percent", 0),
                                     site["diff_threshold"])
        socketio.emit("checks_updated", {"status": "complete"})

    thread = threading.Thread(target=_run)
    thread.daemon = True
    thread.start()
    return jsonify({"status": "started"})


@app.route("/api/check/<int:site_id>", methods=["POST"])
@login_required
def trigger_check_single(site_id):
    site = get_site(site_id)
    if not site:
        return jsonify({"error": "Site not found"}), 404

    def _run():
        result = run_check_for_site(dict(site))
        if not result.get("is_up"):
            notify_site_down(site["name"], site["url"],
                             result.get("error_message", "Unknown"))
        if result.get("diff_flagged"):
            notify_visual_change(site["name"], site["url"],
                                 result.get("diff_percent", 0),
                                 site["diff_threshold"])
        socketio.emit("checks_updated", {"site_id": site_id})

    thread = threading.Thread(target=_run)
    thread.daemon = True
    thread.start()
    return jsonify({"status": "started"})


# --- Down Detector page ---

@app.route("/down-detector")
@login_required
def down_detector():
    sites = get_all_sites(active_only=True)
    return render_template("down_detector.html", sites=sites)


# --- Notifications page ---

@app.route("/notifications")
@login_required
def notifications_page():
    notifs = get_notifications(limit=100)
    return render_template("notifications.html", notifications=notifs)


# --- SocketIO ---

@socketio.on("connect")
def handle_connect():
    logger.info("Client connected to WebSocket")


@socketio.on("request_status")
def handle_request_status():
    """Client requests current status data."""
    latest = get_all_latest_checks()
    sites = get_all_sites()
    data = []
    for site in sites:
        check = None
        for c in latest:
            if c["site_id"] == site["id"]:
                check = c
                break
        data.append({
            "id": site["id"],
            "name": site["name"],
            "url": site["url"],
            "is_up": bool(check["is_up"]) if check else None,
            "response_time_ms": check["response_time_ms"] if check else None,
            "checked_at": check["checked_at"] if check else None,
            "diff_percent": check["diff_percent"] if check else None,
            "diff_flagged": bool(check["diff_flagged"]) if check else None,
            "screenshot_path": check["screenshot_path"] if check else None,
        })
    socketio.emit("status_update", data)


# --- Scheduler for periodic checks ---

def start_scheduler():
    """Background thread to run periodic checks."""
    import time as _time

    def _scheduler_loop():
        while True:
            interval = int(get_setting("check_interval", str(Config.CHECK_INTERVAL)))
            _time.sleep(interval * 60)
            logger.info("Running scheduled checks...")
            try:
                results = run_all_checks()
                for r in results:
                    if "error" in r:
                        continue
                    site = get_site(r["site_id"])
                    if not site:
                        continue
                    if not r.get("is_up"):
                        notify_site_down(site["name"], site["url"],
                                         r.get("error_message", "Unknown"))
                    if r.get("diff_flagged"):
                        notify_visual_change(site["name"], site["url"],
                                             r.get("diff_percent", 0),
                                             site["diff_threshold"])
                socketio.emit("checks_updated", {"status": "scheduled_complete"})
            except Exception as e:
                logger.error(f"Scheduled check error: {e}")

    t = threading.Thread(target=_scheduler_loop)
    t.daemon = True
    t.start()


# Start the scheduler when app loads
start_scheduler()


if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000, debug=False)
