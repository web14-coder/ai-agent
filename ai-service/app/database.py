import json
import sqlite3
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.settings import DEFAULT_DATABASE_PATH, SERVICE_ROOT, setting

_configured_database = Path(setting("LEDGERLY_DATABASE") or DEFAULT_DATABASE_PATH)
DATABASE_PATH = (
    _configured_database
    if _configured_database.is_absolute()
    else SERVICE_ROOT / _configured_database
)

_initialized_paths: set[str] = set()
_initialization_lock = threading.Lock()
_database_path_override: ContextVar[Path | None] = ContextVar(
    "ledgerly_database_path_override",
    default=None,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")


def local_sqlite_workspace() -> bool:
    return (
        setting("APP_ENV", "local") == "local"
        and str(DATABASE_PATH).lower().endswith((".sqlite", ".sqlite3", ".db"))
    )


def _initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name VARCHAR(255) NOT NULL,
            email VARCHAR(255) NOT NULL UNIQUE,
            email_verified_at DATETIME,
            password VARCHAR(255) NOT NULL,
            remember_token VARCHAR(100),
            created_at DATETIME,
            updated_at DATETIME
        );

        CREATE TABLE IF NOT EXISTS personal_access_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tokenable_type VARCHAR(255) NOT NULL,
            tokenable_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            token VARCHAR(64) NOT NULL UNIQUE,
            abilities TEXT,
            last_used_at DATETIME,
            expires_at DATETIME,
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE INDEX IF NOT EXISTS personal_access_tokens_expiry_idx
            ON personal_access_tokens(expires_at);

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku VARCHAR(64) NOT NULL UNIQUE,
            name VARCHAR(255) NOT NULL,
            category VARCHAR(120),
            description TEXT,
            price NUMERIC NOT NULL,
            cost NUMERIC NOT NULL DEFAULT 0,
            stock INTEGER NOT NULL DEFAULT 0,
            low_stock_threshold INTEGER NOT NULL DEFAULT 5,
            is_demo INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME,
            updated_at DATETIME
        );

        CREATE TABLE IF NOT EXISTS sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            receipt_number VARCHAR(40) NOT NULL UNIQUE,
            payment_method VARCHAR(20) NOT NULL,
            subtotal NUMERIC NOT NULL,
            total NUMERIC NOT NULL,
            is_demo INTEGER NOT NULL DEFAULT 0,
            sold_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE INDEX IF NOT EXISTS sales_demo_date_idx ON sales(is_demo, sold_at);

        CREATE TABLE IF NOT EXISTS sale_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
            product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
            product_name VARCHAR(255) NOT NULL,
            product_sku VARCHAR(64) NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price NUMERIC NOT NULL,
            unit_cost NUMERIC NOT NULL,
            line_total NUMERIC NOT NULL,
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE INDEX IF NOT EXISTS sale_items_product_date_idx
            ON sale_items(product_id, created_at);

        CREATE TABLE IF NOT EXISTS agent_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            agent VARCHAR(255) NOT NULL,
            task VARCHAR(255) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'running',
            input TEXT NOT NULL,
            output TEXT,
            error_message TEXT,
            completed_at DATETIME,
            created_at DATETIME,
            updated_at DATETIME
        );

        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name VARCHAR(255) NOT NULL,
            email VARCHAR(255) COLLATE NOCASE UNIQUE,
            phone VARCHAR(40),
            notes TEXT,
            created_at DATETIME,
            updated_at DATETIME
        );

        CREATE TABLE IF NOT EXISTS inbox_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
            sender VARCHAR(255) NOT NULL,
            subject VARCHAR(255) NOT NULL,
            message TEXT NOT NULL,
            reply_draft TEXT,
            status VARCHAR(20) NOT NULL DEFAULT 'open',
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE INDEX IF NOT EXISTS inbox_messages_status_idx
            ON inbox_messages(status, created_at);

        CREATE TABLE IF NOT EXISTS agent_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            source_key VARCHAR(120) NOT NULL UNIQUE,
            source_agent VARCHAR(80) NOT NULL,
            title VARCHAR(255) NOT NULL,
            description TEXT NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'open',
            created_at DATETIME,
            updated_at DATETIME
        );
        CREATE INDEX IF NOT EXISTS agent_tasks_user_status_idx
            ON agent_tasks(user_id, status, created_at);

        CREATE TABLE IF NOT EXISTS agent_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            report_type VARCHAR(40) NOT NULL,
            title VARCHAR(255) NOT NULL,
            content TEXT NOT NULL,
            created_at DATETIME
        );
        CREATE INDEX IF NOT EXISTS agent_reports_user_created_idx
            ON agent_reports(user_id, created_at);

        CREATE TABLE IF NOT EXISTS agent_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind VARCHAR(40) NOT NULL,
            source_id INTEGER NOT NULL,
            title VARCHAR(255) NOT NULL,
            content TEXT NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            created_at DATETIME,
            updated_at DATETIME,
            UNIQUE(user_id, kind, source_id)
        );
        CREATE INDEX IF NOT EXISTS agent_approvals_user_status_idx
            ON agent_approvals(user_id, status, created_at);
        """
    )


def _initialize_once(connection: sqlite3.Connection, path: Path) -> None:
    normalized_path = str(path.resolve())
    if normalized_path in _initialized_paths:
        return

    with _initialization_lock:
        if normalized_path not in _initialized_paths:
            _initialize(connection)
            _initialized_paths.add(normalized_path)


@contextmanager
def isolated_database_path(path: Path) -> Iterator[None]:
    token = _database_path_override.set(path)
    try:
        yield
    finally:
        _database_path_override.reset(token)


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    path = _database_path_override.get() or Path(DATABASE_PATH)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    _initialize_once(connection, path)
    try:
        yield connection
    finally:
        connection.close()


def create_agent_run(
    connection: sqlite3.Connection,
    user_id: int,
    agent: str,
    task: str,
    inputs: object,
) -> int:
    now = utc_now()
    cursor = connection.execute(
        """
        INSERT INTO agent_runs (user_id, agent, task, status, input, created_at, updated_at)
        VALUES (?, ?, ?, 'running', ?, ?, ?)
        """,
        (user_id, agent, task, json.dumps(inputs), now, now),
    )
    connection.commit()
    return int(cursor.lastrowid)


def finish_agent_run(
    connection: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    output: str | None = None,
    error_message: str | None = None,
) -> None:
    now = utc_now()
    connection.execute(
        """
        UPDATE agent_runs
        SET status = ?, output = ?, error_message = ?, completed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (status, output, error_message[:1000] if error_message else None, now, now, run_id),
    )
    connection.commit()
