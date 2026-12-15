PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS branches (
 id TEXT PRIMARY KEY, name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff (
 id TEXT PRIMARY KEY, role TEXT NOT NULL, branch_id TEXT REFERENCES branches(id),
 active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS patients (
 id TEXT PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
 birth_date TEXT NOT NULL, address TEXT
);
CREATE TABLE IF NOT EXISTS patient_identifiers (
 patient_id TEXT PRIMARY KEY REFERENCES patients(id), encrypted_ssn BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS branch_patients (
 branch_id TEXT NOT NULL REFERENCES branches(id), patient_id TEXT NOT NULL REFERENCES patients(id),
 PRIMARY KEY(branch_id, patient_id)
);
CREATE TABLE IF NOT EXISTS staff_patients (
 staff_id TEXT NOT NULL REFERENCES staff(id), patient_id TEXT NOT NULL REFERENCES patients(id),
 PRIMARY KEY(staff_id, patient_id)
);
CREATE TABLE IF NOT EXISTS staff_sessions (
 digest TEXT PRIMARY KEY, staff_id TEXT NOT NULL REFERENCES staff(id), expires REAL NOT NULL,
 revoked INTEGER NOT NULL DEFAULT 0, new_network INTEGER NOT NULL DEFAULT 0,
 new_device INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS vendors (
 id TEXT PRIMARY KEY, credential_digest TEXT UNIQUE NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS encounters (
 id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(id),
 branch_id TEXT NOT NULL REFERENCES branches(id), clinician_id TEXT NOT NULL REFERENCES staff(id),
 summary TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS lab_orders (
 id TEXT PRIMARY KEY, encounter_id TEXT NOT NULL REFERENCES encounters(id),
 vendor_id TEXT NOT NULL REFERENCES vendors(id), order_ref TEXT NOT NULL,
 specimen_ref TEXT UNIQUE NOT NULL, status TEXT NOT NULL CHECK(status IN ('ORDERED','COLLECTED','CANCELLED')),
 test_code TEXT NOT NULL, specimen_type TEXT NOT NULL, UNIQUE(vendor_id,order_ref)
);
CREATE TABLE IF NOT EXISTS reference_map (
 vendor_id TEXT NOT NULL REFERENCES vendors(id), lookup_token TEXT NOT NULL,
 external_ref TEXT UNIQUE NOT NULL, encrypted_patient_id BLOB NOT NULL,
 PRIMARY KEY(vendor_id,lookup_token)
);
CREATE TABLE IF NOT EXISTS audit (
 id TEXT PRIMARY KEY, at REAL NOT NULL, actor TEXT, action TEXT NOT NULL,
 decision TEXT NOT NULL CHECK(decision IN ('ALLOWED','DENIED','FLAGGED','DEFERRED','ERROR')),
 reason TEXT NOT NULL, evidence TEXT NOT NULL, policy_version TEXT NOT NULL, model_version TEXT
);
CREATE TABLE IF NOT EXISTS vendor_attempts (
 request_id TEXT PRIMARY KEY REFERENCES audit(id) DEFERRABLE INITIALLY DEFERRED,
 vendor_id TEXT NOT NULL REFERENCES vendors(id), at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS review_cases (
 id TEXT PRIMARY KEY, subject_kind TEXT NOT NULL, subject_id TEXT NOT NULL,
 trigger_request TEXT NOT NULL REFERENCES audit(id), opened REAL NOT NULL,
 closed REAL, reviewer TEXT REFERENCES staff(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_hold ON review_cases(subject_kind,subject_id) WHERE closed IS NULL;
CREATE INDEX IF NOT EXISTS vendor_window ON vendor_attempts(vendor_id,at);
CREATE INDEX IF NOT EXISTS audit_history ON audit(actor,action,at);
CREATE INDEX IF NOT EXISTS encounters_patient ON encounters(patient_id,created);
