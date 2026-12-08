import argparse
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet

from .db import initialize, transaction
from .policy import digest
from .risk import MODEL_VERSION, fit_demo_models
from .seed import seed
from .web import create_app


def main():
    parser = argparse.ArgumentParser(description="MedGuard AI synthetic classroom demo")
    parser.add_argument("--db", default=os.environ.get("MEDGUARD_DB", "instance/medguard.sqlite3"))
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    init.add_argument("--synthea-csv")
    run = commands.add_parser("serve")
    run.add_argument("--port", type=int, default=5000)
    busy = commands.add_parser("occupy-report-slot")
    busy.add_argument("--seconds", type=int, default=30)
    commands.add_parser("sessions")
    commands.add_parser("evaluate")
    args = parser.parse_args()
    path = Path(args.db)
    if args.command == "init":
        key = os.environ.get("MEDGUARD_VENDOR_KEY")
        cipher_key = os.environ.get("MEDGUARD_FIELD_KEY")
        if not key or len(key) < 32 or not cipher_key:
            parser.error("Set MEDGUARD_VENDOR_KEY (at least 32 characters) and MEDGUARD_FIELD_KEY.")
        path.parent.mkdir(parents=True, exist_ok=True)
        initialize(path)
        seed(path, key, Fernet(cipher_key.encode()), args.synthea_csv)
        print("Synthetic database initialized.")
    elif args.command == "sessions":
        with transaction(path) as db:
            db.execute("UPDATE staff_sessions SET revoked=1")
            tokens = {}
            for actor, label, unfamiliar in [
                ("clinician", "clinician", 0), ("specialist", "specialist", 0),
                ("new-hire", "new hire", 0), ("new-hire", "suspicious seeded session", 1),
                ("reporter", "reporter", 0), ("reviewer", "reviewer", 0),
            ]:
                token = secrets.token_urlsafe(32)
                db.execute("INSERT INTO staff_sessions VALUES (?,?,?,0,?,?)",
                           (digest(token), actor, time.time() + 3600, unfamiliar, unfamiliar))
                tokens[label] = token
        for label, token in tokens.items():
            print(f"{label}: {token}")
    elif args.command == "serve":
        create_app(path).run(host="127.0.0.1", port=args.port)
    elif args.command == "occupy-report-slot":
        with closing(sqlite3.connect(str(path) + ".report-lock", timeout=0, isolation_level=None)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            print(f"Report slot occupied for {args.seconds} seconds.", flush=True)
            time.sleep(args.seconds)
    else:
        _, metrics = fit_demo_models()
        print(json.dumps({"model_version": MODEL_VERSION, "synthetic": True, "metrics": metrics}, indent=2))


if __name__ == "__main__":
    main()
