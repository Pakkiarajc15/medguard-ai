import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from cryptography.fernet import Fernet

from medguard.db import connection_scope, initialize, transaction
from medguard.policy import digest
from medguard.references import patient_reference
from medguard.report import ReportGovernor
from medguard.risk import fit_demo_models
from medguard.seed import seed
from medguard.service import MedGuard
from medguard.web import create_app

KEY = "synthetic-test-key-with-length-greater-than-32"


@pytest.fixture(scope="module")
def models():
    return fit_demo_models()[0]


@pytest.fixture
def demo(tmp_path, models):
    path = tmp_path / "test.sqlite3"
    initialize(path)
    seed(path, KEY, Fernet(Fernet.generate_key()))
    with transaction(path) as db:
        for token, user, unusual in [
            ("normal", "new-hire", 0), ("suspicious", "new-hire", 1),
            ("report", "reporter", 0), ("branch", "clinician", 0),
            ("records", "specialist", 0), ("review", "reviewer", 0),
        ]:
            db.execute("INSERT INTO staff_sessions VALUES (?,?,99999,0,?,?)",
                       (digest(token), user, unusual, unusual))
    now = [1000]
    return MedGuard(path, models, lambda: now[0]), now


def test_impersonation_invalid_suspicious_and_legitimate(demo):
    service, _ = demo
    fields = {"patient_id": "patient-0001"}
    invalid = service.staff_request("invalid", "patient_read", fields)
    assert invalid["reason"] == "INVALID_SESSION"
    assert "data" not in invalid
    suspicious = service.staff_request("suspicious", "patient_read", fields)
    assert suspicious["decision"] == "FLAGGED"
    assert "data" not in suspicious
    assert service.staff_request("suspicious", "patient_read", fields)["reason"] == "SESSION_REVIEW_ACTIVE"
    legitimate = service.staff_request("normal", "patient_read", fields)["data"]
    specialist = service.staff_request("records", "patient_read", fields)["data"]
    assert "address" not in legitimate and "address" in specialist
    assert specialist["ssn_status"] == "Restricted"
    assert "000-00-0001" not in str(specialist)
    with connection_scope(service.db_path) as db:
        case_id = db.execute("SELECT id FROM review_cases").fetchone()[0]
    assert service.staff_request("review", "clear_hold", {"case_id": case_id})["decision"] == "ALLOWED"
    assert service.staff_request("suspicious", "patient_read", fields)["reason"] == "INVALID_SESSION"


def test_lab_short_window_and_concurrency(demo):
    service, _ = demo
    assert service.lab_lookup(KEY, "missing")["reason"] == "ORDER_UNAVAILABLE"
    for n in range(1, 6):
        response = service.lab_lookup(KEY, f"demo-order-{n:02}")
        assert response["decision"] == "ALLOWED"
        assert set(response["data"]) == {"order_ref", "specimen_ref", "specimen_type", "test_code"}
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(lambda n: service.lab_lookup(KEY, f"demo-order-{n:02}"), [6, 7]))
    assert {r["reason"] for r in outcomes} == {"VENDOR_LOOKUP_BURST", "VENDOR_REVIEW_ACTIVE"}
    assert all("data" not in r for r in outcomes)
    with connection_scope(service.db_path) as db:
        assert db.execute("SELECT count(*) FROM review_cases").fetchone()[0] == 1


def test_lab_long_window(demo):
    service, now = demo
    # At most five in any half-open 30-second window until the last attempt:
    # for the 11th at 59s, the sixth-short-window rule also fires if all 11 are
    # distributed across two disjoint half-windows. Check both measured counts.
    for n in range(1, 11):
        now[0] = 1000 + (n - 1) * 6
        assert service.lab_lookup(KEY, f"demo-order-{n:02}")["decision"] == "ALLOWED"
    now[0] = 1059
    outcome = service.lab_lookup(KEY, "demo-order-11")
    assert outcome["reason"] == "VENDOR_LOOKUP_BURST"
    with connection_scope(service.db_path) as db:
        evidence = db.execute("SELECT evidence FROM audit WHERE id=?", (outcome["request_id"],)).fetchone()[0]
    assert '"attempts_60s": 11' in evidence


def test_report_busy_retry_timeout_and_scope(demo):
    service, _ = demo
    governor = ReportGovernor(service.db_path)
    assert governor.run("normal", clock=service.clock)["decision"] == "DENIED"
    with closing(sqlite3.connect(str(service.db_path) + ".report-lock")) as slot:
        slot.execute("BEGIN IMMEDIATE")
        deferred = governor.run("report", clock=service.clock)
        assert deferred["decision"] == "DEFERRED" and deferred["reason"] == "SERVER_BUSY"
        assert "data" not in deferred
    allowed = governor.run("report", clock=service.clock)
    assert allowed["decision"] == "ALLOWED"
    assert len(allowed["data"]["patients"]) == 20
    assert all(set(row) == {"first_name", "last_name"} for row in allowed["data"]["patients"])
    assert len(governor.run("report", allowed["data"]["next_cursor"], service.clock)["data"]["patients"]) == 5
    timed_out = ReportGovernor(service.db_path, budget=0).run("report", clock=service.clock)
    assert timed_out["reason"] == "QUERY_TIMEOUT" and "data" not in timed_out
    assert governor.run("report", clock=service.clock)["decision"] == "ALLOWED"


def test_branch_to_lab(demo):
    service, _ = demo
    fields = {"patient_id": "patient-0002", "summary": "Synthetic visit"}
    encounter = service.staff_request("branch", "encounter_create", fields)
    fields.update(encounter["data"])
    order = service.staff_request("branch", "order_create", fields)["data"]
    assert service.lab_lookup(KEY, order["order_ref"])["decision"] == "DENIED"
    fields.update(order)
    assert service.staff_request("branch", "specimen_collect", fields)["decision"] == "ALLOWED"
    assert service.lab_lookup(KEY, order["order_ref"])["data"]["specimen_ref"] == order["specimen_ref"]


def test_mapping_app_scope_and_ciphertext(demo):
    service, _ = demo
    cipher = Fernet(Fernet.generate_key())
    with transaction(service.db_path) as db:
        def ref(vendor):
            return patient_reference(db, vendor, "patient-0001", b"test-key", cipher)

        assert ref("demo-lab") == ref("demo-lab")
        assert ref("demo-lab") != ref("other-lab")
        for row in db.execute("SELECT encrypted_patient_id FROM reference_map"):
            assert row[0] != b"patient-0001"
            assert cipher.decrypt(row[0]) == b"patient-0001"


def test_ui_audit_and_lab_api(demo):
    service, _ = demo
    app = create_app(service.db_path, "test-secret", service.clock)
    client = app.test_client()
    assert client.get("/").status_code == 200
    assert client.get("/audit").status_code == 403
    assert client.post("/reports").status_code == 400
    path = "/api/v1/lab/order-lookup"
    assert client.post(path, json={}).status_code == 401
    request = client.post(path, json={"order_ref": "demo-order-01"},
                          headers={"Authorization": f"Bearer {KEY}"})
    assert request.status_code == 200
    assert "patient_id" not in request.json
    with client.session_transaction() as browser:
        browser["demo_token"] = "review"
        csrf = browser["csrf"]
    assert client.get("/audit").status_code == 200
    assert client.get("/evaluation").status_code == 200
    event_path = "/audit/" + request.json["request_id"]
    assert b"ORDER_ASSIGNED" in client.get(event_path).data
    assert b"Recorded decision" in client.post(event_path, data={"csrf": csrf}).data
