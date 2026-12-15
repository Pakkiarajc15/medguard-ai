import csv
import time
from uuid import uuid4

from .db import transaction
from .policy import digest


def patient_rows(source):
    if source:
        with open(source, newline="", encoding="utf-8-sig") as stream:
            return [
                (row["Id"], row["FIRST"], row["LAST"], row["BIRTHDATE"], row["ADDRESS"],
                 row.get("SSN") or "000-00-0042")
                for row in csv.DictReader(stream)
            ]
    return [
        (f"patient-{n:04}", f"Demo{n}", "Patient", "1982-04-01", f"{n} Demo Street",
         f"000-00-{n:04}") for n in range(1, 1001)
    ]


def seed(path, vendor_key, cipher, source=None):
    rows = patient_rows(source)
    if len({row[0] for row in rows}) < 1000:
        raise ValueError("Use at least 1,000 distinct synthetic patients.")
    now = time.time()
    with transaction(path) as db:
        if db.execute("SELECT 1 FROM branches LIMIT 1").fetchone():
            raise ValueError("This database is already initialized. Choose a fresh database.")
        db.execute("INSERT INTO branches VALUES ('branch-1','Demo Branch Clinic')")
        db.executemany("INSERT INTO staff VALUES (?,?,?,1)", [
            ("clinician", "clinician", "branch-1"), ("specialist", "specialist", None),
            ("new-hire", "new_hire", None), ("reporter", "reporter", "branch-1"),
            ("reviewer", "reviewer", None),
        ])
        db.executemany("INSERT INTO patients VALUES (?,?,?,?,?)", [r[:5] for r in rows])
        db.executemany(
            "INSERT INTO patient_identifiers VALUES (?,?)",
            [(r[0], cipher.encrypt(r[5].encode())) for r in rows[:25]],
        )
        db.executemany("INSERT INTO branch_patients VALUES ('branch-1',?)", [(r[0],) for r in rows[:25]])
        db.executemany("INSERT INTO staff_patients VALUES (?,?)", [
            (user, row[0]) for user in ("specialist", "new-hire") for row in rows[:3]
        ])
        db.executemany("INSERT INTO vendors VALUES (?,?,1)", [
            ("demo-lab", digest(vendor_key)), ("other-lab", digest(uuid4().hex))
        ])
        encounter = uuid4().hex
        db.execute("INSERT INTO encounters VALUES (?,?,?,?,?,?)",
                   (encounter, rows[0][0], "branch-1", "clinician", "Routine visit", now))
        db.executemany("INSERT INTO lab_orders VALUES (?,?,?,?,?,'COLLECTED','CBC','Whole blood')", [
            (uuid4().hex, encounter, "demo-lab", f"demo-order-{n:02}", uuid4().hex)
            for n in range(1, 13)
        ])
