"""Synthetic schema-1 inventory fixtures for HSM-023 migration tests."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path


def create_schema1_database(root: Path) -> Path:
    """Create a private, profile-bound empty schema-1 inventory database."""
    root = Path(root)
    (root / "skills").mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    manager = root / "skill-manager"
    state = manager / "state"
    manager.mkdir(exist_ok=True)
    state.mkdir(exist_ok=True)
    manager.chmod(0o700)
    state.chmod(0o700)
    db = state / "inventory.sqlite3"
    if db.exists():
        db.unlink()
    fd = os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    binding = json.dumps([str(root), os.stat(root).st_dev, os.stat(root).st_ino],
                         ensure_ascii=True)
    conn = sqlite3.connect(db)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("CREATE TABLE profile (binding TEXT PRIMARY KEY NOT NULL)")
        conn.execute("INSERT INTO profile VALUES (?)", (binding,))
        conn.execute(
            "CREATE TABLE scans (id INTEGER PRIMARY KEY, observed_at TEXT NOT NULL, "
            "status TEXT NOT NULL, coverage TEXT NOT NULL, summary TEXT NOT NULL)")
        conn.execute("CREATE TABLE packages (id TEXT PRIMARY KEY NOT NULL, path TEXT NOT NULL UNIQUE)")
        conn.execute(
            "CREATE TABLE observations (scan_id INTEGER REFERENCES scans(id), "
            "package_id TEXT REFERENCES packages(id), detail TEXT NOT NULL, "
            "PRIMARY KEY (scan_id, package_id)) WITHOUT ROWID")
        conn.execute("PRAGMA user_version=1")
        conn.commit()
    finally:
        conn.close()
    return db
