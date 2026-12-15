import sqlite3
import time
from contextlib import closing

from .db import connection_scope, transaction
from .policy import staff_session
from .service import result


class ReportBusy(Exception):
    pass


class ReportTimedOut(Exception):
    pass


class ReportGovernor:
    """Use a separate SQLite lock file so a report cannot lock out routine writes."""

    def __init__(self, path, budget=0.5):
        self.path = str(path)
        self.budget = budget

    def query(self, branch, after):
        with closing(sqlite3.connect(self.path + ".report-lock", timeout=0, isolation_level=None)) as slot:
            try:
                slot.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    raise ReportBusy from exc
                raise
            # Closing the lock connection releases the slot after the query stops,
            # including when the worker process exits.
            with connection_scope(self.path) as db:
                deadline = time.monotonic() + self.budget
                db.execute("PRAGMA busy_timeout=0")
                db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 50)
                try:
                    rows = db.execute(
                        """SELECT p.id,p.first_name,p.last_name FROM branch_patients b
                        JOIN patients p ON p.id=b.patient_id WHERE b.branch_id=? AND b.patient_id>?
                        ORDER BY b.patient_id LIMIT 21""", (branch, after),
                    ).fetchall()
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                        raise ReportTimedOut from exc
                    if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise ReportBusy from exc
                    raise
                if time.monotonic() >= deadline:
                    raise ReportTimedOut
                return {
                    "patients": [{"first_name": r["first_name"], "last_name": r["last_name"]} for r in rows[:20]],
                    "next_cursor": rows[19]["id"] if len(rows) > 20 else None,
                }

    def run(self, token, after="", clock=time.time):
        with connection_scope(self.path) as db:
            staff = staff_session(db, token, clock())
        data = None
        evidence = {}
        if not staff or staff["role"] != "reporter":
            decision, reason = "DENIED", "REPORT_NOT_PERMITTED"
        elif staff["new_network"] and staff["new_device"]:
            decision, reason = "DENIED", "REPORT_SESSION_REVERIFICATION_REQUIRED"
        elif not isinstance(after, str) or len(after) > 128:
            decision, reason = "DENIED", "INVALID_INPUT"
        else:
            try:
                data = self.query(staff["branch_id"], after)
                decision, reason = "ALLOWED", "REPORT_COMPLETED"
                evidence = {"returned_rows": len(data["patients"]), "page_limit": 20}
            except ReportBusy:
                decision, reason = "DEFERRED", "SERVER_BUSY"
                evidence = {"report_slot_available": False}
            except ReportTimedOut:
                decision, reason = "DEFERRED", "QUERY_TIMEOUT"
                evidence = {"execution_budget_seconds": self.budget}
        with transaction(self.path) as db:
            current = staff_session(db, token, clock())
            if decision == "ALLOWED" and (current is None or dict(current) != dict(staff)):
                decision, reason, evidence, data = "DENIED", "SESSION_CHANGED", {}, None
            return result(db, clock(), staff["id"] if staff else None, "report", decision, reason,
                          evidence=evidence, data=data)
