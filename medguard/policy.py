from hashlib import sha256


def digest(value):
    return sha256(value.encode()).hexdigest()


def staff_session(db, token, now):
    if not token or len(token) > 256:
        return None
    return db.execute(
        """SELECT s.id,s.role,s.branch_id,x.digest,x.new_network,x.new_device
        FROM staff_sessions x JOIN staff s ON s.id=x.staff_id
        WHERE x.digest=? AND x.expires>? AND x.revoked=0 AND s.active=1""",
        (digest(token), now),
    ).fetchone()


def patient_assigned(db, staff, patient_id):
    if staff["role"] == "clinician":
        statement = "SELECT 1 FROM branch_patients WHERE branch_id=? AND patient_id=?"
        owner = staff["branch_id"]
    elif staff["role"] in {"specialist", "new_hire"}:
        statement = "SELECT 1 FROM staff_patients WHERE staff_id=? AND patient_id=?"
        owner = staff["id"]
    else:
        return False
    return db.execute(statement, (owner, patient_id)).fetchone() is not None


def vendor_identity(db, token):
    if not token or len(token) > 256:
        return None
    row = db.execute(
        "SELECT id FROM vendors WHERE credential_digest=? AND active=1", (digest(token),)
    ).fetchone()
    return row["id"] if row else None
