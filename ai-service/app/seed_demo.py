import secrets
import sys

import bcrypt

from app.database import DATABASE_PATH, database, local_sqlite_workspace, utc_now
from app.settings import setting


def main() -> int:
    if setting("APP_ENV", "local") != "local" or not local_sqlite_workspace():
        print("Demo data can only be created in the local SQLite database.", file=sys.stderr)
        return 1

    password = secrets.token_urlsafe(21)
    password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")
    now = utc_now()
    with database() as connection:
        owner = connection.execute(
            "SELECT id FROM users WHERE email = ?",
            ("owner@ledgerly.test",),
        ).fetchone()
        owner_created = owner is None
        if owner_created:
            connection.execute(
                """
                INSERT INTO users (name, email, password, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("TEST Demo Owner", "owner@ledgerly.test", password_hash, now, now),
            )

        connection.execute(
            """
            INSERT INTO products
                (sku, name, category, description, price, cost, stock,
                 low_stock_threshold, is_demo, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(sku) DO UPDATE SET
                name = excluded.name,
                category = excluded.category,
                description = excluded.description,
                price = excluded.price,
                cost = excluded.cost,
                stock = excluded.stock,
                low_stock_threshold = excluded.low_stock_threshold,
                is_demo = 1,
                updated_at = excluded.updated_at
            """,
            (
                "TEST-GEMINI-001",
                "TEST - Gemini Inventory Sample",
                "Demo accessories",
                "Synthetic low-stock record for local agent testing only.",
                29.99,
                12.50,
                3,
                5,
                now,
                now,
            ),
        )
        connection.commit()

    print(f"Added TEST product TEST-GEMINI-001 to {DATABASE_PATH}.")
    if owner_created:
        print("Temporary demo login: owner@ledgerly.test")
        print(f"Temporary demo password: {password}")
        print("This account is local-only; change or delete it before using any non-demo environment.")
    else:
        print("The demo owner already exists; its password was not changed or printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
