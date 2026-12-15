import sqlite3
from contextlib import contextmanager
from pathlib import Path


def connect(path):
    connection = sqlite3.connect(path, timeout=2, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


@contextmanager
def transaction(path):
    with connection_scope(path) as db:
        db.execute("BEGIN IMMEDIATE")
        with db:
            yield db


@contextmanager
def connection_scope(path):
    db = connect(path)
    try:
        yield db
    finally:
        db.close()


def initialize(path):
    with connection_scope(path) as db:
        db.executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
