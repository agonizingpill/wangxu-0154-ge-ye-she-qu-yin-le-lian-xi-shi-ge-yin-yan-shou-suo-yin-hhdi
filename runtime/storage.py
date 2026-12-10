"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from threading import Lock

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"
POOL_LIMIT = 4
_POOL = []
_POOL_LOCK = Lock()


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def initialize(conn):
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known and not migrations and conn.execute(
        "SELECT 1 FROM service_metadata WHERE name='schema:domain'"
    ).fetchone():
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def configure(conn):
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    # WAL with NORMAL stays consistent across process crashes; only an OS
    # crash can lose the tail of committed transactions, and the ordered
    # snapshot plus the append-only audit chain do not depend on that tail.
    conn.execute("PRAGMA synchronous=NORMAL")
    # Checkpointing is done explicitly by the storage worker; letting every
    # short-lived read connection trigger a checkpoint serialises readers.
    conn.execute("PRAGMA wal_autocheckpoint=0")


def connect(path=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=8, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        configure(conn)
        initialize(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _checkout(path):
    key = str(path)
    if key != ":memory:":
        with _POOL_LOCK:
            for index, entry in enumerate(_POOL):
                if entry[0] == key:
                    return _POOL.pop(index)[1]
    return connect(path)


def _checkin(path, conn):
    try:
        conn.rollback()
    except sqlite3.Error:
        conn.close()
        return
    if str(path) == ":memory:":
        conn.close()
        return
    with _POOL_LOCK:
        if len(_POOL) >= POOL_LIMIT:
            idle = _POOL.pop(0)[1]
            idle.close()
        _POOL.append((str(path), conn))


def close_pool():
    """Close every idle connection."""
    with _POOL_LOCK:
        while _POOL:
            _POOL.pop()[1].close()


@contextmanager
def transaction(path=None, *, write=True):
    resolved = Path(path) if path is not None else location()
    conn = _checkout(resolved)
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        _checkin(resolved, conn)
