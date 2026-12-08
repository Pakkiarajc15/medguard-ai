import hmac
from hashlib import sha256
from uuid import uuid4


def patient_reference(db, vendor_id, patient_id, lookup_key, cipher):
    # Call from an already authorized, serialized transaction.
    scope = f"{vendor_id}\0{patient_id}".encode()
    token = hmac.new(lookup_key, scope, sha256).hexdigest()
    row = db.execute(
        "SELECT external_ref FROM reference_map WHERE vendor_id=? AND lookup_token=?",
        (vendor_id, token),
    ).fetchone()
    if row:
        return row["external_ref"]
    ref = str(uuid4())
    db.execute(
        "INSERT INTO reference_map VALUES (?,?,?,?)",
        (vendor_id, token, ref, cipher.encrypt(patient_id.encode())),
    )
    return ref
