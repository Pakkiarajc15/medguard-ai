import hmac
import os
import secrets
import sqlite3
import time
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for

from .db import connection_scope
from .explain import explain
from .policy import staff_session
from .report import ReportGovernor
from .risk import MODEL_VERSION, fit_demo_models
from .service import MedGuard


def create_app(path=None, secret=None, clock=time.time):
    app = Flask(__name__)
    app.secret_key = secret or os.environ.get("MEDGUARD_SESSION_SECRET")
    if not app.secret_key:
        raise RuntimeError("Set MEDGUARD_SESSION_SECRET before starting.")
    app.config.update(MAX_CONTENT_LENGTH=16384, SESSION_COOKIE_SAMESITE="Strict")
    path = Path(path or os.environ.get("MEDGUARD_DB", "instance/medguard.sqlite3"))
    models, metrics = fit_demo_models()
    service = MedGuard(path, models, clock)
    reporter = ReportGovernor(path)

    def token():
        return session.get("demo_token")

    def current_staff(db):
        return staff_session(db, token(), clock())

    @app.before_request
    def protect_forms():
        if request.method == "POST" and request.endpoint != "lab":
            stored = session.get("csrf")
            supplied = request.form.get("csrf", "")
            if not stored or not hmac.compare_digest(stored, supplied):
                abort(400)

    @app.after_request
    def no_store(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(sqlite3.Error)
    def database_unavailable(_error):
        app.logger.warning("MedGuard database operation failed")
        return jsonify(decision="ERROR", reason="STORAGE_UNAVAILABLE", request_id=secrets.token_hex(16)), 503

    @app.get("/")
    def home():
        session.setdefault("csrf", secrets.token_urlsafe(24))
        with connection_scope(path) as db:
            staff = current_staff(db)
            assignments = []
            if staff and staff["role"] == "clinician":
                assignments = db.execute(
                    "SELECT patient_id FROM branch_patients WHERE branch_id=? ORDER BY patient_id LIMIT 25",
                    (staff["branch_id"],),
                ).fetchall()
            elif staff and staff["role"] in {"specialist", "new_hire"}:
                assignments = db.execute(
                    "SELECT patient_id FROM staff_patients WHERE staff_id=? ORDER BY patient_id",
                    (staff["id"],),
                ).fetchall()
        return render_template("home.html", staff=staff, patients=assignments)

    @app.post("/session")
    def sign_in():
        session.clear()
        session["demo_token"] = request.form.get("token", "")[:256]
        return redirect(url_for("home"))

    @app.post("/sign-out")
    def sign_out():
        session.clear()
        return redirect(url_for("home"))

    @app.post("/staff/<action>")
    def staff_action(action):
        actions = {"patient_read", "export", "encounter_create", "order_create", "specimen_collect", "clear_hold"}
        if action not in actions:
            abort(404)
        outcome = service.staff_request(token(), action, request.form)
        return render_template("result.html", outcome=outcome)

    @app.post("/reports")
    def report():
        outcome = reporter.run(token(), request.form.get("after", ""), clock)
        return render_template("result.html", outcome=outcome)

    @app.post("/api/v1/lab/order-lookup")
    def lab():
        scheme, _, key = request.headers.get("Authorization", "").partition(" ")
        payload = request.get_json(silent=True)
        order_ref = payload.get("order_ref") if isinstance(payload, dict) and set(payload) == {"order_ref"} else None
        outcome = service.lab_lookup(key if scheme.lower() == "bearer" else None, order_ref)
        if "data" in outcome:
            data = outcome["data"]
            return jsonify(decision="ALLOWED", request_id=outcome["request_id"],
                           order_ref=data["order_ref"], specimen_ref=data["specimen_ref"],
                           specimen_type=data["specimen_type"],
                           tests=[{"code": data["test_code"], "name": "Complete blood count"}])
        status = {"INVALID_CREDENTIAL": 401, "INVALID_INPUT": 400}.get(outcome["reason"], 403)
        return jsonify(decision="DENIED", request_id=outcome["request_id"]), status

    @app.get("/audit")
    def audit():
        with connection_scope(path) as db:
            staff = current_staff(db)
            if not staff or staff["role"] != "reviewer":
                abort(403)
            decision = request.args.get("decision", "")
            events = db.execute(
                "SELECT * FROM audit WHERE (?='' OR decision=?) ORDER BY at DESC LIMIT 100",
                (decision, decision),
            ).fetchall()
            counts = db.execute("SELECT decision,count(*) AS total FROM audit GROUP BY decision").fetchall()
            cases = db.execute(
                """SELECT c.id,c.subject_kind,c.trigger_request,a.reason FROM review_cases c
                JOIN audit a ON a.id=c.trigger_request WHERE c.closed IS NULL ORDER BY c.opened DESC"""
            ).fetchall()
        return render_template("audit.html", events=events, counts=counts, cases=cases)

    @app.route("/audit/<event_id>", methods=["GET", "POST"])
    def detail(event_id):
        with connection_scope(path) as db:
            staff = current_staff(db)
            if not staff or staff["role"] != "reviewer":
                abort(403)
            event = db.execute("SELECT * FROM audit WHERE id=?", (event_id,)).fetchone()
        if not event:
            abort(404)
        explanation = explain(event, os.environ.get("MEDGUARD_OLLAMA_MODEL")) if request.method == "POST" else None
        return render_template("detail.html", event=event, explanation=explanation)

    @app.get("/evaluation")
    def evaluation():
        with connection_scope(path) as db:
            staff = current_staff(db)
            if not staff or staff["role"] != "reviewer":
                abort(403)
        return render_template("evaluation.html", metrics=metrics, version=MODEL_VERSION)

    return app
