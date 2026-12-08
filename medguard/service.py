import json
import time
from uuid import uuid4

from .db import transaction
from .policy import patient_assigned, staff_session, vendor_identity
from .risk import MODEL_VERSION, score

POLICY_VERSION = "1.0"


def result(db, now, actor, action, decision, reason, evidence=None, data=None,
           request_id=None, model_version=None):
    request_id = request_id or uuid4().hex
    db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?,?,?)", (
        request_id, now, actor, action, decision, reason, json.dumps(evidence or {}),
        POLICY_VERSION, model_version,
    ))
    response = {"request_id": request_id, "decision": decision, "reason": reason}
    if data is not None:
        response["data"] = data
    return response


def held(db, kind, subject):
    return db.execute(
        "SELECT 1 FROM review_cases WHERE subject_kind=? AND subject_id=? AND closed IS NULL",
        (kind, subject),
    ).fetchone()


def open_hold(db, now, kind, subject, request_id):
    db.execute(
        "INSERT INTO review_cases VALUES (?,?,?,?,?,NULL,NULL)",
        (uuid4().hex, kind, subject, request_id, now),
    )


class MedGuard:
    def __init__(self, db_path, models, clock=time.time):
        self.db_path = db_path
        self.models = models
        self.clock = clock

    def staff_request(self, token, action, fields):
        with transaction(self.db_path) as db:
            now = self.clock()
            staff = staff_session(db, token, now)
            if not staff:
                return result(db, now, None, action, "DENIED", "INVALID_SESSION")
            actor = staff["id"]
            if action == "export":
                return result(db, now, actor, action, "DENIED", "EXPORT_NOT_PERMITTED")
            if action == "clear_hold":
                return self.clear_hold(db, now, staff, fields)
            patient = fields.get("patient_id")
            if not patient_assigned(db, staff, patient):
                return result(db, now, actor, action, "DENIED", "PATIENT_NOT_ASSIGNED")

            hold = self.staff_hold(db, now, staff, action)
            if hold:
                return hold
            if action == "patient_read":
                return result(db, now, actor, action, "ALLOWED", "PATIENT_ASSIGNED",
                              data=self.patient_view(db, staff, patient))
            if staff["role"] != "clinician":
                return result(db, now, actor, action, "DENIED", "ROLE_NOT_PERMITTED")
            if action == "encounter_create":
                summary = fields.get("summary", "").strip()
                if not summary or len(summary) > 250:
                    return result(db, now, actor, action, "DENIED", "INVALID_INPUT")
                encounter_id = uuid4().hex
                db.execute("INSERT INTO encounters VALUES (?,?,?,?,?,?)",
                           (encounter_id, patient, staff["branch_id"], actor, summary, now))
                return result(db, now, actor, action, "ALLOWED", "ENCOUNTER_CREATED",
                              data={"encounter_id": encounter_id})
            if action == "order_create":
                return self.order_create(db, now, staff, patient, fields)
            if action == "specimen_collect":
                return self.collect(db, now, staff, patient, fields)
            raise ValueError("Unknown staff action")

    def staff_hold(self, db, now, staff, action):
        actor = staff["id"]
        subject = staff["digest"]
        if held(db, "session", subject):
            return result(db, now, actor, action, "FLAGGED", "SESSION_REVIEW_ACTIVE")
        counts = [db.execute(
            "SELECT count(*) FROM audit WHERE actor=? AND action=? AND at>? AND at<=?",
            (actor, action, now - seconds, now),
        ).fetchone()[0] + 1 for seconds in (30, 60)]
        features = [*counts, staff["new_network"], staff["new_device"]]
        risk, unusual = score(self.models, "staff", features)
        suspicious_context = staff["new_network"] and staff["new_device"]
        if suspicious_context or (unusual and (staff["new_device"] or counts[0] > 5)):
            evidence = {"new_network": bool(staff["new_network"]), "new_device": bool(staff["new_device"]),
                        "requests_30s": counts[0], "requests_60s": counts[1], "risk": round(risk, 4)}
            response = result(db, now, actor, action, "FLAGGED", "SUSPICIOUS_SESSION",
                              evidence=evidence, model_version=MODEL_VERSION)
            open_hold(db, now, "session", subject, response["request_id"])
            return response
        return None

    @staticmethod
    def patient_view(db, staff, patient_id):
        role = staff["role"]
        columns = "first_name,last_name"
        if role in {"specialist", "clinician"}:
            columns += ",birth_date"
        if role == "specialist":
            columns += ",address"
        record = dict(db.execute(f"SELECT {columns} FROM patients WHERE id=?", (patient_id,)).fetchone())
        record["ssn_status"] = "Restricted"
        if role == "new_hire":
            record["encounter_count"] = db.execute(
                "SELECT count(*) FROM encounters WHERE patient_id=?", (patient_id,)
            ).fetchone()[0]
        else:
            query = "SELECT id,summary,created FROM encounters WHERE patient_id=?"
            params = [patient_id]
            if role == "clinician":
                query += " AND branch_id=?"
                params.append(staff["branch_id"])
            record["encounters"] = [dict(row) for row in db.execute(
                query + " ORDER BY created DESC LIMIT 20", params
            )]
            record["lab_orders"] = [dict(row) for row in db.execute(
                """SELECT o.test_code,o.status FROM lab_orders o JOIN encounters e ON e.id=o.encounter_id
                WHERE e.patient_id=? AND (? IS NULL OR e.branch_id=?) ORDER BY e.created DESC LIMIT 20""",
                (patient_id, staff["branch_id"], staff["branch_id"]),
            )]
        return record

    @staticmethod
    def order_create(db, now, staff, patient, fields):
        encounter = db.execute(
            "SELECT id FROM encounters WHERE id=? AND patient_id=? AND branch_id=?",
            (fields.get("encounter_id"), patient, staff["branch_id"]),
        ).fetchone()
        vendor = db.execute("SELECT 1 FROM vendors WHERE id='demo-lab' AND active=1").fetchone()
        if not encounter or not vendor:
            return result(db, now, staff["id"], "order_create", "DENIED", "ORDER_NOT_PERMITTED")
        order_ref, specimen_ref = uuid4().hex, uuid4().hex
        db.execute("INSERT INTO lab_orders VALUES (?,?,?,?,?,'ORDERED','CBC','Whole blood')",
                   (uuid4().hex, encounter["id"], "demo-lab", order_ref, specimen_ref))
        return result(db, now, staff["id"], "order_create", "ALLOWED", "ORDER_CREATED",
                      data={"order_ref": order_ref, "specimen_ref": specimen_ref})

    @staticmethod
    def collect(db, now, staff, patient, fields):
        updated = db.execute(
            """UPDATE lab_orders SET status='COLLECTED' WHERE order_ref=? AND status='ORDERED'
            AND encounter_id IN (SELECT id FROM encounters WHERE patient_id=? AND branch_id=?)""",
            (fields.get("order_ref"), patient, staff["branch_id"]),
        )
        decision, reason = ("ALLOWED", "SPECIMEN_COLLECTED") if updated.rowcount else ("DENIED", "ORDER_NOT_PERMITTED")
        return result(db, now, staff["id"], "specimen_collect", decision, reason)

    @staticmethod
    def clear_hold(db, now, staff, fields):
        if staff["role"] != "reviewer":
            return result(db, now, staff["id"], "clear_hold", "DENIED", "ROLE_NOT_PERMITTED")
        case = db.execute(
            "SELECT subject_kind,subject_id FROM review_cases WHERE id=? AND closed IS NULL",
            (fields.get("case_id"),),
        ).fetchone()
        if not case:
            return result(db, now, staff["id"], "clear_hold", "DENIED", "CASE_NOT_OPEN")
        if case["subject_kind"] == "session":
            db.execute("UPDATE staff_sessions SET revoked=1 WHERE digest=?", (case["subject_id"],))
        db.execute("UPDATE review_cases SET closed=?,reviewer=? WHERE id=?",
                   (now, staff["id"], fields["case_id"]))
        return result(db, now, staff["id"], "clear_hold", "ALLOWED", "REVIEW_CLOSED")

    def lab_lookup(self, token, order_ref):
        action = "lab_lookup"
        with transaction(self.db_path) as db:
            now = self.clock()
            vendor = vendor_identity(db, token)
            if not vendor:
                return result(db, now, None, action, "DENIED", "INVALID_CREDENTIAL")
            if not isinstance(order_ref, str) or not 1 <= len(order_ref) <= 128:
                return result(db, now, vendor, action, "DENIED", "INVALID_INPUT")
            if held(db, "vendor", vendor):
                return result(db, now, vendor, action, "FLAGGED", "VENDOR_REVIEW_ACTIVE")
            order = db.execute(
                """SELECT order_ref,specimen_ref,specimen_type,test_code FROM lab_orders
                WHERE vendor_id=? AND order_ref=? AND status='COLLECTED'""", (vendor, order_ref),
            ).fetchone()
            if not order:
                return result(db, now, vendor, action, "DENIED", "ORDER_UNAVAILABLE")
            request_id = uuid4().hex
            db.execute("INSERT INTO vendor_attempts VALUES (?,?,?)", (request_id, vendor, now))
            counts = [db.execute(
                "SELECT count(*) FROM vendor_attempts WHERE vendor_id=? AND at>? AND at<=?",
                (vendor, now - seconds, now),
            ).fetchone()[0] for seconds in (30, 60)]
            risk, _ = score(self.models, "vendor", [*counts, 0, 0])
            evidence = {"attempts_30s": counts[0], "attempts_60s": counts[1],
                        "threshold_30s": 6, "threshold_60s": 11, "risk": round(risk, 4)}
            if counts[0] >= 6 or counts[1] >= 11:
                response = result(db, now, vendor, action, "FLAGGED", "VENDOR_LOOKUP_BURST", evidence,
                                  request_id=request_id, model_version=MODEL_VERSION)
                open_hold(db, now, "vendor", vendor, request_id)
                return response
            return result(db, now, vendor, action, "ALLOWED", "ORDER_ASSIGNED", evidence, dict(order),
                          request_id=request_id, model_version=MODEL_VERSION)
