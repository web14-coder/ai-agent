import json
import logging
import re
import sqlite3
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Annotated, Callable, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.auth import CurrentUser, create_access_token, revoke_current_token, verify_password
from app.database import (
    create_agent_run,
    database,
    finish_agent_run,
    isolated_database_path,
    local_sqlite_workspace,
    utc_now,
)
from app.settings import setting

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=255)

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("The email field must be a valid email address.")
        return value.lower()


class ProductCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    price: Decimal = Field(ge=0, le=Decimal("9999999999.99"))
    cost: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("9999999999.99"))
    stock: int = Field(default=0, ge=0, le=2_147_483_647)
    low_stock_threshold: int = Field(default=5, ge=0, le=2_147_483_647)
    is_demo: bool = False


class ProductUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    sku: str | None = Field(default=None, min_length=1, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=5000)
    price: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.99"))
    cost: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.99"))
    stock: int | None = Field(default=None, ge=0, le=2_147_483_647)
    low_stock_threshold: int | None = Field(default=None, ge=0, le=2_147_483_647)
    is_demo: bool | None = None

    @model_validator(mode="after")
    def reject_null_non_nullable_fields(self) -> "ProductUpdate":
        nullable = {"category", "description"}
        invalid = [field for field in self.model_fields_set - nullable if getattr(self, field) is None]
        if invalid:
            raise ValueError(f"{', '.join(sorted(invalid))} cannot be null.")
        return self


class ProductAnalysisOptions(BaseModel):
    product_ids: list[int] | None = Field(default=None, max_length=20)

    @field_validator("product_ids")
    @classmethod
    def unique_product_ids(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Product IDs must be unique.")
        return value


class ProductCreationOptions(BaseModel):
    automatic: bool = False
    test_cycle: bool = False

    @model_validator(mode="after")
    def reject_conflicting_modes(self) -> "ProductCreationOptions":
        if self.automatic and self.test_cycle:
            raise ValueError("Automatic scheduling and a manual TEST cycle cannot run together.")
        return self


class CustomerCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=40)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("email", mode="before")
    @classmethod
    def valid_optional_email(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if isinstance(value, str):
            value = value.strip().lower()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
                raise ValueError("The email field must be a valid email address.")
        return value


class InboxMessageCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    customer_id: int | None = Field(default=None, gt=0)
    sender: str = Field(min_length=1, max_length=255)
    subject: str = Field(min_length=1, max_length=255)
    message: str = Field(min_length=1, max_length=5000)


class TaskUpdate(BaseModel):
    status: Literal["open", "done"]


class AgentTaskGenerationRequest(BaseModel):
    test_sale_id: int | None = Field(default=None, gt=0)


class ApprovalDecision(BaseModel):
    decision: Literal["approved", "rejected"]


class WorkspaceReportRequest(BaseModel):
    report_type: Literal["overview", "inventory", "sales"]


class SaleLineCreate(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=10_000)


class SaleCreate(BaseModel):
    payment_method: Literal["cash", "card", "other"]
    items: list[SaleLineCreate] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def unique_products(self) -> "SaleCreate":
        ids = [item.product_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Each product can only appear once per sale.")
        return self


def _validation_error(field: str, message: str, status: int = 422) -> HTTPException:
    return HTTPException(
        status_code=status,
        detail={
            "message": "The given data was invalid.",
            "errors": {field: [message]},
        },
    )


def _decimal(value: object) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _product_resource(row: sqlite3.Row) -> dict[str, object]:
    stock = int(row["stock"])
    threshold = int(row["low_stock_threshold"])
    status = "out_of_stock" if stock == 0 else (
        "low_stock" if stock <= threshold else "in_stock"
    )
    return {
        "id": int(row["id"]),
        "sku": row["sku"],
        "name": row["name"],
        "category": row["category"],
        "description": row["description"],
        "price": float(row["price"]),
        "cost": float(row["cost"]),
        "stock": stock,
        "low_stock_threshold": threshold,
        "stock_status": status,
        "is_demo": bool(row["is_demo"]),
        "created_at": row["created_at"] or utc_now(),
    }


def _sale_resource(connection: sqlite3.Connection, row: sqlite3.Row) -> dict[str, object]:
    items = connection.execute(
        "SELECT product_id, product_name, product_sku, quantity, unit_price, line_total "
        "FROM sale_items WHERE sale_id = ? ORDER BY id",
        (row["id"],),
    ).fetchall()
    return {
        "id": int(row["id"]),
        "receipt_number": row["receipt_number"],
        "payment_method": row["payment_method"],
        "subtotal": float(row["subtotal"]),
        "total": float(row["total"]),
        "is_demo": bool(row["is_demo"]),
        "sold_at": row["sold_at"],
        "items": [
            {
                "product_id": int(item["product_id"]),
                "name": item["product_name"],
                "sku": item["product_sku"],
                "quantity": int(item["quantity"]),
                "unit_price": float(item["unit_price"]),
                "line_total": float(item["line_total"]),
            }
            for item in items
        ],
    }


def _customer_resource(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "email": row["email"],
        "phone": row["phone"],
        "notes": row["notes"],
        "created_at": row["created_at"],
    }


def _inbox_resource(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "customer_id": int(row["customer_id"]) if row["customer_id"] is not None else None,
        "sender": row["sender"],
        "subject": row["subject"],
        "message": row["message"],
        "reply_draft": row["reply_draft"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


def _task_resource(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "source_agent": row["source_agent"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "created_at": row["created_at"],
    }


def _approval_resource(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "source_id": int(row["source_id"]),
        "title": row["title"],
        "content": json.loads(row["content"]),
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _report_resource(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "report_type": row["report_type"],
        "title": row["title"],
        "content": json.loads(row["content"]),
        "created_at": row["created_at"],
    }


def _paginated(data: list[dict[str, object]], page: int, per_page: int, total: int) -> dict[str, object]:
    last_page = max(1, (total + per_page - 1) // per_page)
    return {
        "data": data,
        "links": {"first": "?page=1", "last": f"?page={last_page}", "prev": None, "next": None},
        "meta": {
            "current_page": page,
            "from": (page - 1) * per_page + 1 if data else None,
            "last_page": last_page,
            "path": "/api",
            "per_page": per_page,
            "to": (page - 1) * per_page + len(data) if data else None,
            "total": total,
        },
    }


def _record_agent_failure(run_id: int, message: str) -> None:
    with database() as connection:
        finish_agent_run(connection, run_id, status="failed", error_message=message)


def _ensure_local_demo_workspace() -> None:
    if not local_sqlite_workspace():
        raise HTTPException(
            status_code=403,
            detail="AI-generated products are restricted to the local SQLite demo workspace.",
        )


def _loopback_request(request: Request) -> bool:
    return request.client is not None and request.client.host in {"127.0.0.1", "::1", "localhost"}


@router.get("/health")
def api_health() -> dict[str, str]:
    return {"status": "ok"}


@router.post("/login")
def login(credentials: LoginRequest) -> dict[str, object]:
    with database() as connection:
        user = connection.execute(
            "SELECT id, name, email, password FROM users WHERE lower(email) = ?",
            (credentials.email,),
        ).fetchone()
        if user is None or not verify_password(credentials.password, user["password"]):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "The given data was invalid.",
                    "errors": {"email": ["The provided credentials are incorrect."]},
                },
            )
        token = create_access_token(connection, int(user["id"]), "cms-session")

    return {
        "token": token,
        "user": {"id": int(user["id"]), "name": user["name"], "email": user["email"]},
    }


@router.post("/demo-login")
def demo_login(request: Request) -> dict[str, object]:
    if setting("APP_ENV", "local") != "local" or not local_sqlite_workspace() or not _loopback_request(request):
        raise HTTPException(status_code=404, detail="Not found.")

    with database() as connection:
        user = connection.execute(
            "SELECT id, name, email FROM users WHERE email = ?",
            ("owner@ledgerly.test",),
        ).fetchone()
        if user is None:
            raise HTTPException(
                status_code=404,
                detail="Demo owner not found. Run the Python demo seed command first.",
            )
        token = create_access_token(
            connection,
            int(user["id"]),
            "local-demo-session",
            expires_in=timedelta(hours=12),
        )

    return {
        "token": token,
        "user": {"id": int(user["id"]), "name": user["name"], "email": user["email"]},
    }


@router.get("/user")
def get_user(user: CurrentUser) -> dict[str, object]:
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


@router.delete("/logout")
def logout(request: Request, user: CurrentUser) -> dict[str, str]:
    authorization = request.headers.get("authorization", "")
    token = authorization.partition(" ")[2]
    if not revoke_current_token(token):
        raise HTTPException(status_code=401, detail="Unauthenticated.")
    return {"message": "Signed out."}


@router.get("/products")
def list_products(
    user: CurrentUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    demo: bool | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
) -> dict[str, object]:
    del user
    clauses: list[str] = []
    parameters: list[object] = []
    if q and q.strip():
        clauses.append("(name LIKE ? OR sku LIKE ?)")
        search = f"%{q.strip()}%"
        parameters.extend([search, search])
    if demo is not None:
        clauses.append("is_demo = ?")
        parameters.append(int(demo))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    per_page = 20

    with database() as connection:
        total = int(connection.execute(f"SELECT COUNT(*) FROM products{where}", parameters).fetchone()[0])
        rows = connection.execute(
            f"SELECT * FROM products{where} ORDER BY name LIMIT ? OFFSET ?",
            [*parameters, per_page, (page - 1) * per_page],
        ).fetchall()
        return _paginated([_product_resource(row) for row in rows], page, per_page, total)


@router.post("/products", status_code=201)
def create_product(product: ProductCreate, user: CurrentUser) -> dict[str, object]:
    values = product.model_dump()
    now = utc_now()
    with database() as connection:
        try:
            cursor = connection.execute(
                """
                INSERT INTO products
                    (sku, name, category, description, price, cost, stock,
                     low_stock_threshold, is_demo, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    values["sku"], values["name"], values["category"], values["description"],
                    str(values["price"]), str(values["cost"]), values["stock"],
                    values["low_stock_threshold"], int(values["is_demo"]), now, now,
                ),
            )
        except sqlite3.IntegrityError as error:
            if "products.sku" in str(error):
                raise _validation_error("sku", "The sku has already been taken.") from None
            raise
        connection.commit()
        row = connection.execute("SELECT * FROM products WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return {"data": _product_resource(row)}


@router.put("/products/{product_id}")
@router.patch("/products/{product_id}")
def update_product(
    product_id: int,
    changes: ProductUpdate,
    user: CurrentUser,
) -> dict[str, object]:
    values = changes.model_dump(exclude_unset=True)
    if not values:
        raise _validation_error("product", "At least one product field is required.")

    with database() as connection:
        existing = connection.execute("SELECT id FROM products WHERE id = ?", (product_id,)).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Product not found.")
        if "sku" in values:
            duplicate = connection.execute(
                "SELECT id FROM products WHERE sku = ? AND id != ?",
                (values["sku"], product_id),
            ).fetchone()
            if duplicate is not None:
                raise _validation_error("sku", "The sku has already been taken.")

        updated_at = utc_now()
        assignments = [f"{field} = ?" for field in values]
        parameters: list[object] = [
            int(value) if isinstance(value, bool) else str(value) if isinstance(value, Decimal) else value
            for value in values.values()
        ]
        assignments.append("updated_at = ?")
        parameters.extend([updated_at, product_id])
        connection.execute(
            f"UPDATE products SET {', '.join(assignments)} WHERE id = ?",
            parameters,
        )
        connection.commit()
        row = connection.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        return {"data": _product_resource(row)}


@router.get("/sales")
def list_sales(
    user: CurrentUser,
    page: Annotated[int, Query(ge=1)] = 1,
) -> dict[str, object]:
    del user
    per_page = 20
    with database() as connection:
        total = int(connection.execute("SELECT COUNT(*) FROM sales").fetchone()[0])
        rows = connection.execute(
            "SELECT * FROM sales ORDER BY sold_at DESC, id DESC LIMIT ? OFFSET ?",
            (per_page, (page - 1) * per_page),
        ).fetchall()
        return _paginated(
            [_sale_resource(connection, row) for row in rows],
            page,
            per_page,
            total,
        )


@router.get("/sales/summary")
def sales_summary(user: CurrentUser) -> dict[str, int | float]:
    del user
    with database() as connection:
        summary = connection.execute(
            """
            SELECT COUNT(*) AS sales_count, COALESCE(SUM(total), 0) AS revenue
            FROM sales
            WHERE is_demo = 0 AND datetime(sold_at) >= datetime('now', '-30 days')
            """
        ).fetchone()
        units_sold = connection.execute(
            """
            SELECT COALESCE(SUM(items.quantity), 0)
            FROM sale_items AS items
            JOIN sales ON sales.id = items.sale_id
            WHERE sales.is_demo = 0 AND datetime(sales.sold_at) >= datetime('now', '-30 days')
            """
        ).fetchone()[0]
    return {
        "period_days": 30,
        "sales_count": int(summary["sales_count"]),
        "revenue": float(summary["revenue"]),
        "units_sold": int(units_sold),
    }


@router.post("/sales", status_code=201)
def create_sale(sale: SaleCreate, user: CurrentUser) -> dict[str, object]:
    now = utc_now()
    connection_context = database()
    connection = connection_context.__enter__()
    try:
        connection.execute("BEGIN IMMEDIATE")
        lines: list[dict[str, object]] = []
        subtotal_cents = 0
        is_demo = False
        for item in sale.items:
            product = connection.execute(
                "SELECT * FROM products WHERE id = ?",
                (item.product_id,),
            ).fetchone()
            if product is None:
                raise _validation_error("items", "A selected product is no longer available.")
            if int(product["stock"]) < item.quantity:
                raise _validation_error("items", f"Insufficient stock for {product['name']}.")

            unit_price = _decimal(product["price"])
            unit_cost = _decimal(product["cost"])
            line_total = unit_price * item.quantity
            subtotal_cents += int(line_total * 100)
            if subtotal_cents > 999_999_999_999:
                raise _validation_error("items", "The sale total exceeds the supported amount.")
            is_demo = is_demo or bool(product["is_demo"])
            lines.append({
                "product": product,
                "quantity": item.quantity,
                "unit_price": unit_price,
                "unit_cost": unit_cost,
                "line_total": line_total,
            })

        total = Decimal(subtotal_cents) / 100
        receipt_number = f"SALE-{uuid.uuid4().hex.upper()}"
        cursor = connection.execute(
            """
            INSERT INTO sales
                (receipt_number, payment_method, subtotal, total, is_demo, sold_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (receipt_number, sale.payment_method, str(total), str(total), int(is_demo), now, now, now),
        )
        sale_id = int(cursor.lastrowid)

        for line in lines:
            product = line["product"]
            connection.execute(
                """
                INSERT INTO sale_items
                    (sale_id, product_id, product_name, product_sku, quantity,
                     unit_price, unit_cost, line_total, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sale_id, product["id"], product["name"], product["sku"], line["quantity"],
                    str(line["unit_price"]), str(line["unit_cost"]), str(line["line_total"]), now, now,
                ),
            )
            connection.execute(
                "UPDATE products SET stock = stock - ?, updated_at = ? WHERE id = ?",
                (line["quantity"], now, product["id"]),
            )
        connection.commit()
        row = connection.execute("SELECT * FROM sales WHERE id = ?", (sale_id,)).fetchone()
        return {"data": _sale_resource(connection, row)}
    except Exception:
        connection.rollback()
        raise
    finally:
        connection_context.__exit__(None, None, None)


@router.post("/agents/product-analysis")
def analyze_products(
    user: CurrentUser,
    options: ProductAnalysisOptions = ProductAnalysisOptions(),
) -> dict[str, object]:
    with database() as connection:
        if options.product_ids is not None:
            placeholders = ",".join("?" for _ in options.product_ids)
            rows = (
                connection.execute(
                    f"SELECT * FROM products WHERE id IN ({placeholders}) ORDER BY id LIMIT 20",
                    options.product_ids,
                ).fetchall()
                if options.product_ids
                else []
            )
        else:
            rows = connection.execute("SELECT * FROM products ORDER BY id LIMIT 20").fetchall()
        if not rows:
            raise HTTPException(status_code=422, detail="There are no saved products to analyze.")

        snapshot = [
            {
                "sku": row["sku"],
                "name": row["name"],
                "category": row["category"],
                "stock": int(row["stock"]),
                "low_stock_threshold": int(row["low_stock_threshold"]),
                "price": str(row["price"]),
                "is_demo": bool(row["is_demo"]),
            }
            for row in rows
        ]
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "product_manager",
            "Analyze product inventory and recommend stock follow-up.",
            snapshot,
        )

    try:
        from app.main import ProductSnapshot, generate_inventory_analysis

        result = generate_inventory_analysis([ProductSnapshot.model_validate(product) for product in snapshot])
        if not result.strip():
            raise HTTPException(status_code=502, detail="The AI service returned an empty analysis.")
    except HTTPException as error:
        _record_agent_failure(run_id, str(error.detail))
        raise
    except Exception as error:
        logger.exception("Inventory analysis failed for run %s (%s).", run_id, type(error).__name__)
        message = "The AI agent encountered an unexpected error. Check the AI service logs and retry."
        _record_agent_failure(run_id, message)
        raise HTTPException(status_code=502, detail=message) from None

    with database() as connection:
        finish_agent_run(connection, run_id, status="succeeded", output=result)
    return {
        "run_id": run_id,
        "agent": "product_manager",
        "status": "succeeded",
        "product_count": len(snapshot),
        "analysis": result,
        "completed_at": utc_now(),
    }


@router.post("/agents/product-create")
def create_product_draft(
    user: CurrentUser,
    options: ProductCreationOptions = ProductCreationOptions(),
) -> dict[str, object]:
    _ensure_local_demo_workspace()
    task = (
        "Automatically generate one TEST product on the 1-minute demo schedule."
        if options.automatic
        else "Create a TEST product for the local end-to-end CMS test cycle."
        if options.test_cycle
        else "Generate and add one synthetic TEST product to the local catalog."
    )

    with database() as connection:
        if options.automatic:
            count = connection.execute(
                """
                SELECT COUNT(*) FROM agent_runs
                WHERE agent = 'product_manager' AND task = ? AND status = 'succeeded'
                """,
                (task,),
            ).fetchone()[0]
            if count >= 10:
                raise HTTPException(
                    status_code=429,
                    detail="The 10-product automatic demo limit has been reached. Pause the schedule or remove demo data before starting a new demo.",
                )
        existing_names = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM products WHERE is_demo = 1 ORDER BY id LIMIT 100"
            ).fetchall()
        ]
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "product_manager",
            task,
            {
                "existing_demo_names": existing_names,
                "automatic": options.automatic,
                "test_cycle": options.test_cycle,
            },
        )

    try:
        from app.main import ExistingProductName, generate_demo_product, generate_local_demo_product

        product_names = [ExistingProductName(name=name) for name in existing_names]
        if options.automatic or options.test_cycle:
            draft = generate_local_demo_product(product_names)
            generation_source = "local_automatic" if options.automatic else "local_test_cycle"
        else:
            generation_source = "gemini"
            try:
                draft = generate_demo_product(product_names)
            except HTTPException as error:
                if error.status_code != 429:
                    raise
                draft = generate_local_demo_product(product_names)
                generation_source = "local_quota_fallback"

        attributes = draft.model_dump()
        if float(attributes["cost"]) > float(attributes["price"]):
            raise HTTPException(status_code=502, detail="The AI service returned a product whose cost exceeds its price.")
        name = str(attributes["name"]).strip()
        if not name.upper().startswith("TEST -"):
            name = f"TEST - {name}"

        with database() as connection:
            if connection.execute(
                "SELECT 1 FROM products WHERE lower(name) = lower(?)",
                (name,),
            ).fetchone():
                raise HTTPException(status_code=502, detail="The AI service returned a product name that already exists.")

            product_draft = {
                **attributes,
                "sku": (
                    "TEST-AI-AUTO-"
                    if options.automatic
                    else "TEST-AI-CYCLE-"
                    if options.test_cycle
                    else "TEST-AI-"
                ) + uuid.uuid4().hex.upper(),
                "name": name,
                "is_demo": True,
            }
            run = connection.execute("SELECT input FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
            run_input = json.loads(run["input"])
            run_input["draft"] = product_draft
            run_input["generation_source"] = generation_source
            connection.execute(
                "UPDATE agent_runs SET status = 'drafted', input = ?, output = ?, updated_at = ? WHERE id = ?",
                (
                    json.dumps(run_input),
                    json.dumps({
                        "message": (
                            "Prepared the product locally for the full TEST cycle without waiting for Gemini."
                            if generation_source == "local_test_cycle"
                            else "The automatic schedule prepared this synthetic TEST draft locally without waiting for Gemini."
                            if generation_source == "local_automatic"
                            else "Gemini quota was reached; the local synthetic TEST generator prepared this draft."
                            if generation_source == "local_quota_fallback"
                            else "Generated a synthetic TEST product draft for the dashboard form."
                        ),
                        "generation_source": generation_source,
                    }),
                    utc_now(),
                    run_id,
                ),
            )
            connection.commit()
    except HTTPException as error:
        _record_agent_failure(run_id, str(error.detail))
        raise
    except Exception as error:
        logger.exception("Product generation failed for run %s (%s).", run_id, type(error).__name__)
        message = "The AI agent encountered an unexpected error. Check the AI service logs and retry."
        _record_agent_failure(run_id, message)
        raise HTTPException(status_code=502, detail=message) from None

    return {
        "run_id": run_id,
        "agent": "product_manager",
        "status": "drafted",
        "message": (
            "A local TEST draft is ready for the full CMS test cycle."
            if generation_source == "local_test_cycle"
            else "The automatic schedule created a local TEST draft for Product Reviewer approval without a Gemini wait."
            if generation_source == "local_automatic"
            else "Gemini quota was reached. A local synthetic TEST draft is ready for Product Reviewer approval."
            if generation_source == "local_quota_fallback"
            else "The Product Manager drafted one synthetic TEST product. The dashboard form will save it."
        ),
        "generation_source": generation_source,
        "product_draft": product_draft,
    }


@router.post("/agents/product-create/{run_id}/save", status_code=201)
def save_product_draft(run_id: int, user: CurrentUser) -> dict[str, object]:
    _ensure_local_demo_workspace()
    with database() as connection:
        run = connection.execute(
            "SELECT * FROM agent_runs WHERE id = ? AND user_id = ?",
            (run_id, user["id"]),
        ).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="Not found.")

        automatic = run["task"] == "Automatically generate one TEST product on the 1-minute demo schedule."
        test_cycle = run["task"] == "Create a TEST product for the local end-to-end CMS test cycle."
        expected_task = (
            "Automatically generate one TEST product on the 1-minute demo schedule."
            if automatic
            else "Create a TEST product for the local end-to-end CMS test cycle."
            if test_cycle
            else "Generate and add one synthetic TEST product to the local catalog."
        )
        if run["agent"] != "product_manager" or run["task"] != expected_task or run["status"] != "approved":
            raise HTTPException(status_code=409, detail="This product draft must be approved by the Product Reviewer before it can be saved.")

        run_input = json.loads(run["input"])
        draft = run_input.get("draft")
        required_fields = {
            "sku", "name", "category", "description", "price", "cost",
            "stock", "low_stock_threshold", "is_demo",
        }
        if not isinstance(draft, dict) or not required_fields.issubset(draft):
            finish_agent_run(connection, run_id, status="failed", error_message="The saved product draft is invalid.")
            raise HTTPException(status_code=502, detail="The saved product draft is invalid.")

        sku_prefix = "TEST-AI-AUTO-" if automatic else "TEST-AI-CYCLE-" if test_cycle else "TEST-AI-"
        if (
            not str(draft["sku"]).startswith(sku_prefix)
            or (not automatic and str(draft["sku"]).startswith("TEST-AI-AUTO-"))
            or (not test_cycle and str(draft["sku"]).startswith("TEST-AI-CYCLE-"))
            or draft["is_demo"] is not True
            or not str(draft["name"]).upper().startswith("TEST -")
        ):
            finish_agent_run(connection, run_id, status="failed", error_message="The saved product draft is not a valid TEST product.")
            raise HTTPException(status_code=502, detail="The saved product draft is not a valid TEST product.")

        try:
            price = Decimal(str(draft["price"]))
            cost = Decimal(str(draft["cost"]))
            stock = int(draft["stock"])
            threshold = int(draft["low_stock_threshold"])
            if (
                not price.is_finite()
                or not cost.is_finite()
                or price <= 0
                or cost < 0
                or cost > price
                or stock < 0
                or threshold < 0
                or stock > 10_000
                or threshold > 10_000
                or len(str(draft["sku"])) > 64
                or len(str(draft["name"])) > 200
                or len(str(draft["category"])) > 120
                or len(str(draft["description"])) > 1000
            ):
                raise ValueError
        except (InvalidOperation, TypeError, ValueError):
            finish_agent_run(connection, run_id, status="failed", error_message="The saved product draft has invalid fields.")
            raise HTTPException(status_code=502, detail="The saved product draft has invalid fields.") from None

        duplicate = connection.execute(
            "SELECT 1 FROM products WHERE sku = ? OR lower(name) = lower(?)",
            (draft["sku"], draft["name"]),
        ).fetchone()
        if duplicate:
            finish_agent_run(connection, run_id, status="failed", error_message="The saved product draft duplicates an existing catalog item.")
            raise HTTPException(status_code=502, detail="The saved product draft duplicates an existing catalog item.")

        if automatic:
            succeeded_count = connection.execute(
                "SELECT COUNT(*) FROM agent_runs WHERE agent = 'product_manager' AND task = ? AND status = 'succeeded'",
                (expected_task,),
            ).fetchone()[0]
            if succeeded_count >= 10:
                finish_agent_run(connection, run_id, status="failed", error_message="The 10-product automatic demo limit has been reached.")
                raise HTTPException(status_code=429, detail="The 10-product automatic demo limit has been reached.")

        now = utc_now()
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            """
            INSERT INTO products
                (sku, name, category, description, price, cost, stock,
                 low_stock_threshold, is_demo, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                draft["sku"], draft["name"], draft["category"], draft["description"],
                str(price), str(cost), stock, threshold, now, now,
            ),
        )
        product = connection.execute("SELECT * FROM products WHERE id = ?", (cursor.lastrowid,)).fetchone()
        generation_source = run_input.get("generation_source", "gemini")
        if generation_source == "local_automatic":
            message = "Saved a locally generated synthetic TEST product from the automatic schedule; Gemini was skipped to keep it fast."
        elif generation_source == "local_test_cycle":
            message = "Saved a local TEST product for the end-to-end CMS test cycle."
        elif generation_source == "local_quota_fallback":
            message = "Saved a synthetic TEST product using the local generator because Gemini quota was reached."
        else:
            message = "Created one synthetic TEST product through the dashboard form."
        output = json.dumps({
            "message": message,
            "generation_source": generation_source,
            "product_id": int(product["id"]),
            "sku": product["sku"],
        })
        finish_agent_run(connection, run_id, status="succeeded", output=output)
        result = _product_resource(product)

    return {
        "run_id": run_id,
        "agent": "product_manager",
        "status": "succeeded",
        "message": message,
        "product": result,
        "completed_at": utc_now(),
    }


@router.post("/agents/product-create/{run_id}/review")
def review_product_draft(run_id: int, user: CurrentUser) -> dict[str, object]:
    _ensure_local_demo_workspace()
    with database() as connection:
        run = connection.execute(
            "SELECT * FROM agent_runs WHERE id = ? AND user_id = ?",
            (run_id, user["id"]),
        ).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail="Not found.")

        automatic = run["task"] == "Automatically generate one TEST product on the 1-minute demo schedule."
        test_cycle = run["task"] == "Create a TEST product for the local end-to-end CMS test cycle."
        expected_task = (
            "Automatically generate one TEST product on the 1-minute demo schedule."
            if automatic
            else "Create a TEST product for the local end-to-end CMS test cycle."
            if test_cycle
            else "Generate and add one synthetic TEST product to the local catalog."
        )
        if run["agent"] != "product_manager" or run["task"] != expected_task or run["status"] != "drafted":
            raise HTTPException(status_code=409, detail="This product draft is no longer available for review.")

        run_input = json.loads(run["input"])
        draft = run_input.get("draft")
        if not isinstance(draft, dict):
            raise HTTPException(status_code=502, detail="The saved product draft is invalid.")

        updated = connection.execute(
            "UPDATE agent_runs SET status = 'reviewing', updated_at = ? WHERE id = ? AND status = 'drafted'",
            (utc_now(), run_id),
        )
        if updated.rowcount != 1:
            raise HTTPException(status_code=409, detail="This product draft is already being reviewed.")
        review_run_id = create_agent_run(
            connection,
            int(user["id"]),
            "product_reviewer",
            "Independently review a Product Manager TEST draft.",
            {"product_draft": draft, "product_manager_run_id": run_id},
        )

    try:
        from pydantic import ValidationError

        from app.main import ProductDraft, ProductReview, review_demo_product

        try:
            validated_draft = ProductDraft.model_validate({
                key: draft[key]
                for key in (
                    "name",
                    "category",
                    "description",
                    "price",
                    "cost",
                    "stock",
                    "low_stock_threshold",
                )
                if key in draft
            })
        except ValidationError:
            review = ProductReview(
                approved=False,
                feedback="Rejected: one or more required product fields are missing or invalid.",
            )
        else:
            expected_sku_prefix = (
                "TEST-AI-AUTO-"
                if automatic
                else "TEST-AI-CYCLE-"
                if test_cycle
                else "TEST-AI-"
            )
            sku = draft.get("sku")
            is_test_product = (
                isinstance(sku, str)
                and sku.startswith(expected_sku_prefix)
                and (automatic or not sku.startswith("TEST-AI-AUTO-"))
                and (test_cycle or not sku.startswith("TEST-AI-CYCLE-"))
                and draft.get("is_demo") is True
                and validated_draft.name.upper().startswith("TEST -")
            )
            with database() as connection:
                duplicate = connection.execute(
                    "SELECT 1 FROM products WHERE sku = ? OR lower(name) = lower(?)",
                    (sku, validated_draft.name),
                ).fetchone()
            if not is_test_product:
                review = ProductReview(
                    approved=False,
                    feedback="Rejected: the draft is not correctly marked as a TEST product.",
                )
            elif validated_draft.cost > validated_draft.price:
                review = ProductReview(
                    approved=False,
                    feedback="Rejected: unit cost cannot be greater than the selling price.",
                )
            elif duplicate is not None:
                review = ProductReview(
                    approved=False,
                    feedback="Rejected: a product with this SKU or name already exists.",
                )
            else:
                review = review_demo_product(draft)

        review_output = json.dumps(review.model_dump())
        manager_status = "approved" if review.approved else "rejected"
        with database() as connection:
            run_input["review"] = {
                **review.model_dump(),
                "review_run_id": review_run_id,
            }
            connection.execute(
                "UPDATE agent_runs SET status = ?, input = ?, output = ?, updated_at = ? WHERE id = ?",
                (manager_status, json.dumps(run_input), review_output, utc_now(), run_id),
            )
            finish_agent_run(
                connection,
                review_run_id,
                status="succeeded",
                output=review_output,
            )
    except HTTPException as error:
        _record_agent_failure(review_run_id, str(error.detail))
        with database() as connection:
            connection.execute(
                "UPDATE agent_runs SET status = 'failed', error_message = ?, updated_at = ? WHERE id = ?",
                (str(error.detail)[:1000], utc_now(), run_id),
            )
            connection.commit()
        raise
    except Exception as error:
        logger.exception("Product review failed for run %s (%s).", run_id, type(error).__name__)
        message = "The Product Reviewer encountered an unexpected error. Check the AI service logs and retry."
        _record_agent_failure(review_run_id, message)
        with database() as connection:
            connection.execute(
                "UPDATE agent_runs SET status = 'failed', error_message = ?, updated_at = ? WHERE id = ?",
                (message, utc_now(), run_id),
            )
            connection.commit()
        raise HTTPException(status_code=502, detail=message) from None

    return {
        "run_id": run_id,
        "review_run_id": review_run_id,
        "agent": "product_reviewer",
        "status": manager_status,
        "approved": review.approved,
        "feedback": review.feedback,
    }


@router.post("/agents/sales-analysis")
def analyze_sales_records(user: CurrentUser) -> dict[str, object]:
    with database() as connection:
        rows = connection.execute(
            """
            SELECT * FROM sales
            WHERE datetime(sold_at) >= datetime('now', '-30 days')
            ORDER BY sold_at LIMIT 100
            """
        ).fetchall()
        if not rows:
            raise HTTPException(
                status_code=422,
                detail="No completed sales were found in the last 30 days. The Sales Manager will not invent sales data.",
            )

        snapshot: list[dict[str, object]] = []
        for row in rows:
            items = connection.execute(
                "SELECT * FROM sale_items WHERE sale_id = ? ORDER BY id",
                (row["id"],),
            ).fetchall()
            snapshot.append({
                "receipt_number": row["receipt_number"],
                "sold_at": row["sold_at"],
                "total": float(row["total"]),
                "is_demo": bool(row["is_demo"]),
                "items": [{
                    "name": item["product_name"],
                    "sku": item["product_sku"],
                    "quantity": int(item["quantity"]),
                    "unit_price": float(item["unit_price"]),
                    "unit_cost": float(item["unit_cost"]),
                    "line_total": float(item["line_total"]),
                } for item in items],
            })
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "sales_manager",
            "Analyze verified sales from the last 30 days.",
            {"sales": snapshot},
        )

    try:
        from app.main import SaleSnapshot, analyze_sales

        result = analyze_sales([SaleSnapshot.model_validate(sale) for sale in snapshot])
        if not result.strip():
            raise HTTPException(status_code=502, detail="The AI service returned an empty sales analysis.")
    except HTTPException as error:
        _record_agent_failure(run_id, str(error.detail))
        raise
    except Exception as error:
        logger.exception("Sales analysis failed for run %s (%s).", run_id, type(error).__name__)
        message = "The AI agent encountered an unexpected error. Check the AI service logs and retry."
        _record_agent_failure(run_id, message)
        raise HTTPException(status_code=502, detail=message) from None

    with database() as connection:
        finish_agent_run(connection, run_id, status="succeeded", output=result)
    return {
        "run_id": run_id,
        "agent": "sales_manager",
        "status": "succeeded",
        "sales_count": len(snapshot),
        "analysis": result,
        "completed_at": utc_now(),
    }


@router.post("/agents/marketing-draft")
def create_marketing_draft(user: CurrentUser) -> dict[str, object]:
    with database() as connection:
        product_rows = connection.execute(
            "SELECT * FROM products WHERE stock > 0 ORDER BY id LIMIT 20"
        ).fetchall()
        if not product_rows:
            raise HTTPException(status_code=422, detail="No in-stock products are available for a campaign draft.")
        products = [{
            "sku": row["sku"],
            "name": row["name"],
            "category": row["category"],
            "price": float(row["price"]),
            "stock": int(row["stock"]),
            "is_demo": bool(row["is_demo"]),
        } for row in product_rows]

        top_sellers = connection.execute(
            """
            SELECT items.product_sku AS sku, items.product_name AS name, sales.is_demo,
                   SUM(items.quantity) AS quantity_sold, SUM(items.line_total) AS revenue
            FROM sale_items AS items
            JOIN sales ON sales.id = items.sale_id
            WHERE datetime(sales.sold_at) >= datetime('now', '-30 days')
            GROUP BY items.product_sku, items.product_name, sales.is_demo
            ORDER BY quantity_sold DESC LIMIT 10
            """
        ).fetchall()
        sellers = [{
            "sku": row["sku"],
            "name": row["name"],
            "quantity_sold": int(row["quantity_sold"]),
            "revenue": float(row["revenue"]),
            "is_demo": bool(row["is_demo"]),
        } for row in top_sellers]
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "marketing_manager",
            "Prepare an owner-reviewable marketing campaign draft.",
            {"products": products, "top_sellers": sellers, "sales_period_days": 30},
        )

    try:
        from app.main import MarketingDraftRequest, draft_marketing_campaign

        request = MarketingDraftRequest.model_validate({"products": products, "top_sellers": sellers})
        draft = draft_marketing_campaign(request)
        campaign = draft.model_dump()
        if campaign["product_sku"] not in {product["sku"] for product in products}:
            raise HTTPException(status_code=502, detail="The AI service selected a product outside the available catalog.")
    except HTTPException as error:
        _record_agent_failure(run_id, str(error.detail))
        raise
    except Exception as error:
        logger.exception("Marketing draft failed for run %s (%s).", run_id, type(error).__name__)
        message = "The AI agent encountered an unexpected error. Check the AI service logs and retry."
        _record_agent_failure(run_id, message)
        raise HTTPException(status_code=502, detail=message) from None

    real_sales_available = any(not seller["is_demo"] for seller in sellers)
    demo_sales_available = any(seller["is_demo"] for seller in sellers)
    with database() as connection:
        finish_agent_run(connection, run_id, status="succeeded", output=json.dumps(campaign))
        now = utc_now()
        connection.execute(
            """
            INSERT INTO agent_approvals
                (user_id, kind, source_id, title, content, status, created_at, updated_at)
            VALUES (?, 'marketing_campaign', ?, ?, ?, 'pending', ?, ?)
            """,
            (
                int(user["id"]),
                run_id,
                str(campaign["campaign_name"]),
                json.dumps(campaign),
                now,
                now,
            ),
        )
        connection.commit()
    return {
        "run_id": run_id,
        "agent": "marketing_manager",
        "status": "succeeded",
        "campaign": campaign,
        "sales_data_available": bool(sellers),
        "real_sales_data_available": real_sales_available,
        "demo_sales_data_available": demo_sales_available,
        "published": False,
        "completed_at": utc_now(),
    }


@router.get("/customers")
def list_customers(user: CurrentUser) -> dict[str, list[dict[str, object]]]:
    del user
    with database() as connection:
        rows = connection.execute(
            "SELECT * FROM customers ORDER BY name COLLATE NOCASE, id DESC"
        ).fetchall()
    return {"data": [_customer_resource(row) for row in rows]}


@router.post("/customers", status_code=201)
def create_customer(customer: CustomerCreate, user: CurrentUser) -> dict[str, object]:
    del user
    values = customer.model_dump()
    now = utc_now()
    with database() as connection:
        try:
            cursor = connection.execute(
                """
                INSERT INTO customers (name, email, phone, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    values["name"],
                    values["email"],
                    values["phone"],
                    values["notes"],
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as error:
            if "customers.email" in str(error):
                raise _validation_error("email", "The email has already been added.") from None
            raise
        connection.commit()
        row = connection.execute(
            "SELECT * FROM customers WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    return {"data": _customer_resource(row)}


@router.get("/inbox")
def list_inbox_messages(user: CurrentUser) -> dict[str, list[dict[str, object]]]:
    del user
    with database() as connection:
        rows = connection.execute(
            "SELECT * FROM inbox_messages ORDER BY created_at DESC, id DESC"
        ).fetchall()
    return {"data": [_inbox_resource(row) for row in rows]}


@router.post("/inbox", status_code=201)
def create_inbox_message(message: InboxMessageCreate, user: CurrentUser) -> dict[str, object]:
    del user
    values = message.model_dump()
    now = utc_now()
    with database() as connection:
        if values["customer_id"] is not None and connection.execute(
            "SELECT 1 FROM customers WHERE id = ?",
            (values["customer_id"],),
        ).fetchone() is None:
            raise _validation_error("customer_id", "The selected customer does not exist.")
        cursor = connection.execute(
            """
            INSERT INTO inbox_messages
                (customer_id, sender, subject, message, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'open', ?, ?)
            """,
            (
                values["customer_id"],
                values["sender"],
                values["subject"],
                values["message"],
                now,
                now,
            ),
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM inbox_messages WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    return {"data": _inbox_resource(row)}


@router.post("/agents/form-security-check")
def run_form_security_check(user: CurrentUser) -> dict[str, object]:
    if not local_sqlite_workspace():
        raise HTTPException(
            status_code=403,
            detail="Form security checks are restricted to the local SQLite workspace.",
        )

    task = "Run isolated form SQL-safety regression checks."
    with database() as connection:
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "form_security_tester",
            task,
            {"scope": ["products", "POS", "customers", "inbox"], "database": "temporary SQLite"},
        )

    checks: list[dict[str, object]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="ledgerly-form-security-") as directory:
            isolated_path = Path(directory) / "security-check.sqlite"
            with isolated_database_path(isolated_path):
                with database() as connection:
                    initial_tables = {
                        row["name"]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }

                marker = "Ledgerly SQL safety marker: ' ;--"
                product = create_product(
                    ProductCreate(
                        sku="SECURITY-CHECK-PRODUCT",
                        name=marker,
                        category=marker,
                        description=marker,
                        price=Decimal("3.25"),
                        cost=Decimal("1.10"),
                        stock=2,
                        low_stock_threshold=0,
                        is_demo=True,
                    ),
                    user,
                )["data"]
                updated_product = update_product(
                    int(product["id"]),
                    ProductUpdate(description=marker),
                    user,
                )["data"]
                checks.append({
                    "name": "Product form keeps SQL-shaped text as plain data",
                    "passed": product["name"] == marker and updated_product["description"] == marker,
                    "details": "Create and update handlers stored the marker literally.",
                })

                customer = create_customer(
                    CustomerCreate(
                        name=marker,
                        email="security-check@example.test",
                        notes=marker,
                    ),
                    user,
                )["data"]
                checks.append({
                    "name": "Customer form keeps SQL-shaped text as plain data",
                    "passed": customer["name"] == marker and customer["notes"] == marker,
                    "details": "The customer record was created only in the temporary database.",
                })

                message = create_inbox_message(
                    InboxMessageCreate(
                        customer_id=int(customer["id"]),
                        sender=marker,
                        subject=marker,
                        message=marker,
                    ),
                    user,
                )["data"]
                checks.append({
                    "name": "Inbox form keeps SQL-shaped text as plain data",
                    "passed": (
                        message["sender"] == marker
                        and message["subject"] == marker
                        and message["message"] == marker
                    ),
                    "details": "The local inbox record was created only in the temporary database.",
                })

                search = list_products(
                    user,
                    q="ledgerly-no-match' OR 1=1 --",
                    demo=None,
                    page=1,
                )
                checks.append({
                    "name": "Product search does not turn SQL-shaped text into a query",
                    "passed": search["meta"]["total"] == 0,
                    "details": "A non-matching search value returned no product rows.",
                })

                sale_payload = create_sale(
                    SaleCreate(
                        payment_method="cash",
                        items=[SaleLineCreate(product_id=int(product["id"]), quantity=1)],
                    ),
                    user,
                )["data"]
                try:
                    SaleCreate.model_validate({
                        "payment_method": "cash",
                        "items": [{"product_id": "1 OR 1=1", "quantity": 1}],
                    })
                    invalid_sale_id_rejected = False
                except ValidationError:
                    invalid_sale_id_rejected = True

                with database() as connection:
                    remaining_stock = connection.execute(
                        "SELECT stock FROM products WHERE id = ?",
                        (product["id"],),
                    ).fetchone()["stock"]
                    final_tables = {
                        row["name"]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                checks.extend([
                    {
                        "name": "POS accepts only a validated product ID",
                        "passed": invalid_sale_id_rejected and sale_payload["is_demo"] is True,
                        "details": "The sale used a validated ID and stayed in the isolated TEST workspace.",
                    },
                    {
                        "name": "Isolated checks leave the application database and schema untouched",
                        "passed": remaining_stock == 1 and final_tables == initial_tables,
                        "details": "Only the disposable TEST product stock changed; no schema was altered.",
                    },
                ])

        passed_count = sum(1 for check in checks if check["passed"])
        status = "succeeded" if passed_count == len(checks) else "failed"
        summary = f"{passed_count} of {len(checks)} isolated form SQL-safety checks passed."
        output = json.dumps({"summary": summary, "checks": checks})
        with database() as connection:
            finish_agent_run(
                connection,
                run_id,
                status=status,
                output=output,
                error_message=None if status == "succeeded" else summary,
            )
        return {
            "run_id": run_id,
            "agent": "form_security_tester",
            "status": status,
            "summary": summary,
            "checks": checks,
        }
    except Exception as error:
        logger.exception("Isolated form SQL-safety check failed unexpectedly (run_id=%s)", run_id)
        _record_agent_failure(run_id, str(error))
        raise HTTPException(
            status_code=500,
            detail="The isolated form security check could not complete. See its agent run log.",
        ) from None


@router.post("/inbox/{message_id}/draft-reply")
def draft_inbox_reply(message_id: int, user: CurrentUser) -> dict[str, object]:
    with database() as connection:
        message = connection.execute(
            "SELECT * FROM inbox_messages WHERE id = ?",
            (message_id,),
        ).fetchone()
        if message is None:
            raise HTTPException(status_code=404, detail="Inbox message not found.")
        if message["reply_draft"]:
            raise HTTPException(status_code=409, detail="A reply draft already exists for this message.")

        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "inbox_assistant",
            "Prepare a local owner-reviewable reply draft.",
            {"inbox_message_id": message_id, "subject": message["subject"]},
        )
        reply_draft = (
            "Thanks for reaching out. We have received your message and will review the details. "
            "A team member will follow up after confirming the information."
        )
        now = utc_now()
        connection.execute(
            "UPDATE inbox_messages SET reply_draft = ?, status = 'drafted', updated_at = ? WHERE id = ?",
            (reply_draft, now, message_id),
        )
        connection.execute(
            """
            INSERT INTO agent_approvals
                (user_id, kind, source_id, title, content, status, created_at, updated_at)
            VALUES (?, 'inbox_reply', ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(user_id, kind, source_id) DO UPDATE SET
                title = excluded.title,
                content = excluded.content,
                status = 'pending',
                updated_at = excluded.updated_at
            """,
            (
                int(user["id"]),
                message_id,
                f"Reply draft: {message['subject']}",
                json.dumps({"reply": reply_draft, "sender": message["sender"]}),
                now,
                now,
            ),
        )
        finish_agent_run(
            connection,
            run_id,
            status="succeeded",
            output=json.dumps({"message": "Prepared a local reply draft; nothing was sent."}),
        )
        row = connection.execute(
            "SELECT * FROM inbox_messages WHERE id = ?",
            (message_id,),
        ).fetchone()
        approval = connection.execute(
            "SELECT id FROM agent_approvals WHERE user_id = ? AND kind = 'inbox_reply' AND source_id = ?",
            (user["id"], message_id),
        ).fetchone()
    return {
        "run_id": run_id,
        "approval_id": int(approval["id"]),
        "message": "Prepared a local reply draft for owner review. Nothing was sent.",
        "data": _inbox_resource(row),
    }


@router.get("/tasks")
def list_agent_tasks(user: CurrentUser) -> dict[str, list[dict[str, object]]]:
    with database() as connection:
        rows = connection.execute(
            "SELECT * FROM agent_tasks WHERE user_id = ? ORDER BY status, created_at DESC, id DESC",
            (user["id"],),
        ).fetchall()
    return {"data": [_task_resource(row) for row in rows]}


@router.post("/agents/tasks/generate")
def generate_agent_tasks(
    user: CurrentUser,
    request: AgentTaskGenerationRequest = AgentTaskGenerationRequest(),
) -> dict[str, object]:
    with database() as connection:
        low_stock = connection.execute(
            "SELECT id, name, sku, stock, low_stock_threshold, is_demo FROM products WHERE stock <= low_stock_threshold ORDER BY stock, name"
        ).fetchall()
        open_messages = connection.execute(
            "SELECT id, subject, sender FROM inbox_messages WHERE status = 'open' ORDER BY created_at"
        ).fetchall()
        test_sale = None
        if request.test_sale_id is not None:
            test_sale = connection.execute(
                "SELECT id, receipt_number, is_demo FROM sales WHERE id = ?",
                (request.test_sale_id,),
            ).fetchone()
            if test_sale is None:
                raise HTTPException(status_code=404, detail="TEST sale not found.")
            if not bool(test_sale["is_demo"]):
                raise HTTPException(status_code=422, detail="Only a clearly marked TEST sale can create this internal task.")
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "operations_coordinator",
            "Create internal task drafts from saved inventory and local inbox records.",
            {
                "low_stock_products": len(low_stock),
                "open_inbox_messages": len(open_messages),
                "test_sale_id": request.test_sale_id,
            },
        )
        now = utc_now()
        created_count = 0
        for product in low_stock:
            product_name = str(product["name"])
            product_label = (
                f"TEST - {product_name}"
                if product["is_demo"] and not product_name.upper().startswith("TEST")
                else product_name
            )
            state = "out of stock" if int(product["stock"]) == 0 else "at or below threshold"
            inserted = connection.execute(
                """
                INSERT OR IGNORE INTO agent_tasks
                    (user_id, source_key, source_agent, title, description, status, created_at, updated_at)
                VALUES (?, ?, 'inventory_manager', ?, ?, 'open', ?, ?)
                """,
                (
                    user["id"],
                    f"{user['id']}:inventory:{product['id']}",
                    f"Review stock: {product_label}",
                    f"{product_label} ({product['sku']}) is {state}: {product['stock']} units remain and the saved threshold is {product['low_stock_threshold']}. Review replenishment manually; no order was placed.",
                    now,
                    now,
                ),
            )
            created_count += inserted.rowcount
        if test_sale is not None:
            inserted = connection.execute(
                """
                INSERT OR IGNORE INTO agent_tasks
                    (user_id, source_key, source_agent, title, description, status, created_at, updated_at)
                VALUES (?, ?, 'sales_manager', ?, ?, 'open', ?, ?)
                """,
                (
                    user["id"],
                    f"{user['id']}:test-sale:{test_sale['id']}",
                    f"Review TEST sale: {test_sale['receipt_number']}",
                    f"TEST sale {test_sale['receipt_number']} is saved locally. Check its linked TEST product stock and include it only in demo reporting; no real revenue is affected.",
                    now,
                    now,
                ),
            )
            created_count += inserted.rowcount
        for message in open_messages:
            inserted = connection.execute(
                """
                INSERT OR IGNORE INTO agent_tasks
                    (user_id, source_key, source_agent, title, description, status, created_at, updated_at)
                VALUES (?, ?, 'inbox_assistant', ?, ?, 'open', ?, ?)
                """,
                (
                    user["id"],
                    f"{user['id']}:inbox:{message['id']}",
                    f"Review inbox message: {message['subject']}",
                    f"Local message from {message['sender']} needs owner review and a reply draft. No message was sent.",
                    now,
                    now,
                ),
            )
            created_count += inserted.rowcount
        connection.commit()
        rows = connection.execute(
            "SELECT * FROM agent_tasks WHERE user_id = ? ORDER BY status, created_at DESC, id DESC",
            (user["id"],),
        ).fetchall()
        tasks = [_task_resource(row) for row in rows]
        finish_agent_run(
            connection,
            run_id,
            status="succeeded",
            output=json.dumps({
                "created_tasks": created_count,
                "total_tasks": len(tasks),
                "message": "Generated internal task drafts from saved stock and local inbox records.",
            }),
        )
    return {
        "run_id": run_id,
        "created_count": created_count,
        "message": "Generated internal task drafts from saved stock and local inbox records.",
        "data": tasks,
    }


@router.patch("/tasks/{task_id}")
def update_agent_task(task_id: int, update: TaskUpdate, user: CurrentUser) -> dict[str, object]:
    with database() as connection:
        existing = connection.execute(
            "SELECT id FROM agent_tasks WHERE id = ? AND user_id = ?",
            (task_id, user["id"]),
        ).fetchone()
        if existing is None:
            raise HTTPException(status_code=404, detail="Task not found.")
        connection.execute(
            "UPDATE agent_tasks SET status = ?, updated_at = ? WHERE id = ? AND user_id = ?",
            (update.status, utc_now(), task_id, user["id"]),
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM agent_tasks WHERE id = ? AND user_id = ?",
            (task_id, user["id"]),
        ).fetchone()
    return {"data": _task_resource(row)}


@router.get("/approvals")
def list_agent_approvals(user: CurrentUser) -> dict[str, list[dict[str, object]]]:
    with database() as connection:
        rows = connection.execute(
            """
            SELECT * FROM agent_approvals
            WHERE user_id = ?
            ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC, id DESC
            LIMIT 100
            """,
            (user["id"],),
        ).fetchall()
    return {"data": [_approval_resource(row) for row in rows]}


@router.post("/approvals/{approval_id}/decision")
def decide_agent_approval(
    approval_id: int,
    decision: ApprovalDecision,
    user: CurrentUser,
) -> dict[str, object]:
    with database() as connection:
        approval = connection.execute(
            "SELECT * FROM agent_approvals WHERE id = ? AND user_id = ?",
            (approval_id, user["id"]),
        ).fetchone()
        if approval is None:
            raise HTTPException(status_code=404, detail="Approval not found.")
        if approval["status"] != "pending":
            raise HTTPException(status_code=409, detail="This item has already been reviewed.")
        now = utc_now()
        connection.execute(
            "UPDATE agent_approvals SET status = ?, updated_at = ? WHERE id = ?",
            (decision.decision, now, approval_id),
        )
        if approval["kind"] == "inbox_reply":
            connection.execute(
                "UPDATE inbox_messages SET status = ?, updated_at = ? WHERE id = ?",
                (decision.decision, now, approval["source_id"]),
            )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM agent_approvals WHERE id = ?",
            (approval_id,),
        ).fetchone()
    return {
        "data": _approval_resource(row),
        "message": (
            "Approved draft is still local and has not been sent or published."
            if decision.decision == "approved"
            else "Draft rejected. No external action was taken."
        ),
    }


@router.get("/reports")
def list_agent_reports(user: CurrentUser) -> dict[str, list[dict[str, object]]]:
    with database() as connection:
        rows = connection.execute(
            "SELECT * FROM agent_reports WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 50",
            (user["id"],),
        ).fetchall()
    return {"data": [_report_resource(row) for row in rows]}


@router.post("/agents/reports")
def generate_workspace_report(
    request: WorkspaceReportRequest,
    user: CurrentUser,
) -> dict[str, object]:
    with database() as connection:
        inventory = connection.execute(
            """
            SELECT COUNT(*) AS product_count,
                   SUM(CASE WHEN stock <= low_stock_threshold THEN 1 ELSE 0 END) AS low_stock_count,
                   SUM(CASE WHEN stock = 0 THEN 1 ELSE 0 END) AS out_of_stock_count,
                   COALESCE(SUM(stock), 0) AS units_in_stock,
                   COALESCE(SUM(stock * cost), 0) AS inventory_cost_value
            FROM products
            """
        ).fetchone()
        sales = connection.execute(
            """
            SELECT SUM(CASE WHEN is_demo = 0 THEN 1 ELSE 0 END) AS real_sales_count,
                   COALESCE(SUM(CASE WHEN is_demo = 0 THEN total ELSE 0 END), 0) AS real_revenue,
                   SUM(CASE WHEN is_demo = 1 THEN 1 ELSE 0 END) AS test_sales_count,
                   COALESCE(SUM(CASE WHEN is_demo = 1 THEN total ELSE 0 END), 0) AS test_revenue
            FROM sales
            WHERE datetime(sold_at) >= datetime('now', '-30 days')
            """
        ).fetchone()
        customers_count = int(connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0])
        open_inbox_count = int(connection.execute(
            "SELECT COUNT(*) FROM inbox_messages WHERE status IN ('open', 'drafted')"
        ).fetchone()[0])
        pending_approval_count = int(connection.execute(
            "SELECT COUNT(*) FROM agent_approvals WHERE user_id = ? AND status = 'pending'",
            (user["id"],),
        ).fetchone()[0])
        open_task_count = int(connection.execute(
            "SELECT COUNT(*) FROM agent_tasks WHERE user_id = ? AND status = 'open'",
            (user["id"],),
        ).fetchone()[0])

        metrics: dict[str, int | float] = {
            "products": int(inventory["product_count"] or 0),
            "low_stock_products": int(inventory["low_stock_count"] or 0),
            "out_of_stock_products": int(inventory["out_of_stock_count"] or 0),
            "units_in_stock": int(inventory["units_in_stock"] or 0),
            "inventory_cost_value": round(float(inventory["inventory_cost_value"] or 0), 2),
            "real_sales_last_30_days": int(sales["real_sales_count"] or 0),
            "real_revenue_last_30_days": round(float(sales["real_revenue"] or 0), 2),
            "test_sales_last_30_days": int(sales["test_sales_count"] or 0),
            "test_revenue_last_30_days": round(float(sales["test_revenue"] or 0), 2),
            "customers": customers_count,
            "open_or_drafted_inbox_messages": open_inbox_count,
            "pending_approvals": pending_approval_count,
            "open_tasks": open_task_count,
        }
        report_titles = {
            "overview": "Business overview report",
            "inventory": "Inventory health report",
            "sales": "Sales activity report",
        }
        selected_metrics = (
            metrics
            if request.report_type == "overview"
            else {
                key: value
                for key, value in metrics.items()
                if key in (
                    {"products", "low_stock_products", "out_of_stock_products", "units_in_stock", "inventory_cost_value"}
                    if request.report_type == "inventory"
                    else {"real_sales_last_30_days", "real_revenue_last_30_days", "test_sales_last_30_days", "test_revenue_last_30_days"}
                )
            }
        )
        highlights: list[str] = []
        if request.report_type in {"overview", "inventory"}:
            low_stock_count = int(inventory["low_stock_count"] or 0)
            if low_stock_count:
                highlights.append(f"{low_stock_count} saved product(s) are at or below their stock threshold.")
            if not int(inventory["product_count"] or 0):
                highlights.append("No products have been saved yet.")
        if request.report_type in {"overview", "sales"} and not int(sales["real_sales_count"] or 0):
            highlights.append("No non-TEST sales were recorded in the last 30 days.")
        summary = (
            f"Based on saved local records: {selected_metrics.get('products', 0)} products, "
            f"{selected_metrics.get('low_stock_products', 0)} low-stock products, "
            f"{selected_metrics.get('real_sales_last_30_days', 0)} real sales in the last 30 days."
        )
        content = {
            "summary": summary,
            "metrics": selected_metrics,
            "highlights": highlights,
            "data_note": "Derived from saved local SQLite records only. TEST sales are separated; no external data or business actions are included.",
        }
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "business_analyst",
            f"Prepare a local {request.report_type} report from saved records.",
            {"report_type": request.report_type, "metrics": selected_metrics},
        )
        now = utc_now()
        cursor = connection.execute(
            """
            INSERT INTO agent_reports (user_id, report_type, title, content, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                request.report_type,
                report_titles[request.report_type],
                json.dumps(content),
                now,
            ),
        )
        finish_agent_run(
            connection,
            run_id,
            status="succeeded",
            output=json.dumps(content),
        )
        row = connection.execute(
            "SELECT * FROM agent_reports WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
    report = _report_resource(row)
    return {
        "run_id": run_id,
        "agent": "business_analyst",
        "message": "Generated a report from saved local data; no records were changed.",
        "data": report,
    }


@router.post("/agents/cms-qa")
def run_cms_qa(user: CurrentUser) -> dict[str, object]:
    if not local_sqlite_workspace():
        raise HTTPException(
            status_code=403,
            detail="CMS QA is restricted to the local SQLite workspace.",
        )

    task = "Run isolated functional QA checks across the Ledgerly CMS."
    marker = uuid.uuid4().hex.upper()
    product_sku = f"CMS-QA-{marker}"
    product_name = f"TEST - CMS QA {marker}"
    customer_email = f"cms-qa-{marker.lower()}@example.test"
    inbox_subject = f"CMS QA {marker}"
    business_tables = (
        "products",
        "sales",
        "sale_items",
        "customers",
        "inbox_messages",
        "agent_tasks",
        "agent_approvals",
    )

    with database() as connection:
        initial_schema = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        run_id = create_agent_run(
            connection,
            int(user["id"]),
            "cms_qa_agent",
            task,
            {
                "scope": [
                    "products",
                    "POS",
                    "customers",
                    "inbox",
                    "approvals",
                    "tasks",
                    "reports",
                    "form safety",
                ],
                "database": "temporary SQLite",
                "external_ai_calls": False,
            },
        )

    checks: list[dict[str, object]] = []
    product: dict[str, object] | None = None
    sale: dict[str, object] | None = None
    customer: dict[str, object] | None = None
    message: dict[str, object] | None = None

    def add_check(
        module: str,
        name: str,
        status: Literal["passed", "failed", "skipped"],
        details: str,
    ) -> None:
        checks.append({
            "module": module,
            "name": name,
            "status": status,
            "details": details,
        })

    def run_module(module: str, operation: Callable[[], None]) -> None:
        starting_count = len(checks)
        try:
            operation()
        except Exception as error:
            logger.exception(
                "CMS QA workflow failed (module=%s, run_id=%s).",
                module,
                run_id,
            )
            add_check(
                module,
                f"{module} workflow execution",
                "failed",
                f"{type(error).__name__}: {str(error)[:300]}",
            )
        if len(checks) == starting_count:
            add_check(module, f"{module} workflow execution", "failed", "No check result was produced.")

    qa_user = {
        "id": int(user["id"]),
        "name": "Temporary CMS QA owner",
        "email": f"cms-qa-owner-{marker.lower()}@example.test",
    }

    try:
        with tempfile.TemporaryDirectory(prefix="ledgerly-cms-qa-") as directory:
            isolated_path = Path(directory) / "cms-qa.sqlite"
            with isolated_database_path(isolated_path):
                with database() as connection:
                    connection.execute(
                        """
                        INSERT INTO users (id, name, email, password, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            qa_user["id"],
                            qa_user["name"],
                            qa_user["email"],
                            "temporary-qa-placeholder",
                            utc_now(),
                            utc_now(),
                        ),
                    )
                    connection.commit()
                    isolated_schema = {
                        row["name"]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }

                required_tables = {
                    "products",
                    "sales",
                    "sale_items",
                    "customers",
                    "inbox_messages",
                    "agent_tasks",
                    "agent_approvals",
                    "agent_reports",
                    "agent_runs",
                }
                missing_tables = sorted(required_tables - isolated_schema)
                add_check(
                    "Platform",
                    "Core CMS database schema",
                    "passed" if not missing_tables else "failed",
                    "All required module tables are available."
                    if not missing_tables
                    else f"Missing tables: {', '.join(missing_tables)}.",
                )

                def check_catalog() -> None:
                    nonlocal product
                    created = create_product(
                        ProductCreate(
                            sku=product_sku,
                            name=product_name,
                            category="CMS QA",
                            description="Temporary QA fixture",
                            price=Decimal("3.25"),
                            cost=Decimal("1.10"),
                            stock=2,
                            low_stock_threshold=5,
                            is_demo=True,
                        ),
                        qa_user,
                    )["data"]
                    search = list_products(qa_user, q=product_sku, demo=True, page=1)
                    updated = update_product(
                        int(created["id"]),
                        ProductUpdate(description="Updated temporary QA fixture"),
                        qa_user,
                    )["data"]
                    product = updated
                    passed = (
                        created["sku"] == product_sku
                        and created["is_demo"] is True
                        and search["meta"]["total"] == 1
                        and updated["description"] == "Updated temporary QA fixture"
                    )
                    add_check(
                        "Products",
                        "Create, search, and update product",
                        "passed" if passed else "failed",
                        "Product fields and filtered search behaved as expected in the disposable database.",
                    )

                run_module("Products", check_catalog)

                def check_pos() -> None:
                    nonlocal sale
                    if product is None:
                        add_check("Sales & POS", "TEST checkout and stock update", "skipped", "Skipped because the Products check did not produce a fixture.")
                        return
                    created_sale = create_sale(
                        SaleCreate(
                            payment_method="cash",
                            items=[SaleLineCreate(product_id=int(product["id"]), quantity=1)],
                        ),
                        qa_user,
                    )["data"]
                    sale = created_sale
                    with database() as connection:
                        remaining_stock = connection.execute(
                            "SELECT stock FROM products WHERE id = ?",
                            (product["id"],),
                        ).fetchone()["stock"]
                    summary = sales_summary(qa_user)
                    sales = list_sales(qa_user, page=1)
                    passed = (
                        created_sale["is_demo"] is True
                        and len(created_sale["items"]) == 1
                        and remaining_stock == 1
                        and summary["sales_count"] == 0
                        and summary["revenue"] == 0
                        and sales["meta"]["total"] == 1
                    )
                    add_check(
                        "Sales & POS",
                        "TEST checkout, stock, and real-sales separation",
                        "passed" if passed else "failed",
                        "POS saved one TEST receipt, decremented only the fixture stock, and excluded it from real-sales totals.",
                    )

                run_module("Sales & POS", check_pos)

                def check_customers() -> None:
                    nonlocal customer
                    created = create_customer(
                        CustomerCreate(
                            name=f"CMS QA {marker}",
                            email=customer_email,
                            phone="5550100",
                            notes="Temporary QA fixture",
                        ),
                        qa_user,
                    )["data"]
                    listed = list_customers(qa_user)["data"]
                    customer = created
                    passed = any(
                        row["id"] == created["id"] and row["email"] == customer_email
                        for row in listed
                    )
                    add_check(
                        "Customers",
                        "Create and list customer",
                        "passed" if passed else "failed",
                        "Customer creation and listing returned the saved fixture.",
                    )

                run_module("Customers", check_customers)

                approval_id: int | None = None

                def check_inbox_and_approvals() -> None:
                    nonlocal message, approval_id
                    created = create_inbox_message(
                        InboxMessageCreate(
                            customer_id=int(customer["id"]) if customer is not None else None,
                            sender=f"CMS QA {marker}",
                            subject=inbox_subject,
                            message="Temporary local QA message.",
                        ),
                        qa_user,
                    )["data"]
                    message = created
                    drafted = draft_inbox_reply(int(created["id"]), qa_user)
                    approval_id = int(drafted["approval_id"])
                    pending = list_agent_approvals(qa_user)["data"]
                    pending_reply = next(
                        (
                            row
                            for row in pending
                            if row["id"] == approval_id and row["status"] == "pending"
                        ),
                        None,
                    )
                    decision = decide_agent_approval(
                        approval_id,
                        ApprovalDecision(decision="approved"),
                        qa_user,
                    )["data"]
                    inbox_after = list_inbox_messages(qa_user)["data"]
                    saved_message = next(
                        (row for row in inbox_after if row["id"] == created["id"]),
                        None,
                    )
                    passed = (
                        pending_reply is not None
                        and decision["status"] == "approved"
                        and saved_message is not None
                        and saved_message["status"] == "approved"
                        and bool(saved_message["reply_draft"])
                    )
                    add_check(
                        "Inbox & Approvals",
                        "Draft and approve local inbox reply",
                        "passed" if passed else "failed",
                        "Reply remained a local draft and approval updated the saved status without sending anything.",
                    )

                run_module("Inbox & Approvals", check_inbox_and_approvals)

                def check_tasks() -> None:
                    if product is None or sale is None:
                        add_check("Tasks", "Inventory and TEST-sale follow-up tasks", "skipped", "Skipped because the Products or POS check did not produce a fixture.")
                        return
                    generated = generate_agent_tasks(
                        qa_user,
                        AgentTaskGenerationRequest(test_sale_id=int(sale["id"])),
                    )
                    repeated = generate_agent_tasks(
                        qa_user,
                        AgentTaskGenerationRequest(test_sale_id=int(sale["id"])),
                    )
                    titles = {task["title"] for task in generated["data"]}
                    passed = (
                        generated["created_count"] >= 2
                        and repeated["created_count"] == 0
                        and any(product_sku in task["description"] for task in generated["data"])
                        and any(str(sale["receipt_number"]) in title for title in titles)
                    )
                    add_check(
                        "Tasks",
                        "Generate idempotent inventory and TEST-sale tasks",
                        "passed" if passed else "failed",
                        "Low-stock and TEST-sale follow-ups were created once and did not duplicate on retry.",
                    )

                run_module("Tasks", check_tasks)

                def check_reports() -> None:
                    generated_reports = [
                        generate_workspace_report(
                            WorkspaceReportRequest(report_type=report_type),
                            qa_user,
                        )["data"]
                        for report_type in ("overview", "inventory", "sales")
                    ]
                    listed = list_agent_reports(qa_user)["data"]
                    generated_types = {report["report_type"] for report in generated_reports}
                    listed_types = {report["report_type"] for report in listed}
                    add_check(
                        "Reports",
                        "Generate and list overview, inventory, and sales reports",
                        "passed"
                        if generated_types == {"overview", "inventory", "sales"}
                        and {"overview", "inventory", "sales"}.issubset(listed_types)
                        else "failed",
                        "All three local report types were saved and returned by the Reports list.",
                    )
                    overview = next(
                        (report for report in generated_reports if report["report_type"] == "overview"),
                        None,
                    )
                    overview_metrics = overview["content"]["metrics"] if overview else {}
                    expected_sales_metrics = sale is not None and (
                        overview_metrics.get("real_sales_last_30_days") == 0
                        and overview_metrics.get("test_sales_last_30_days") == 1
                    )
                    add_check(
                        "Reports",
                        "Overview report separates TEST from real sales",
                        "passed" if expected_sales_metrics else "failed",
                        "Overview metrics excluded the fixture TEST sale from real sales and revenue.",
                    )

                run_module("Reports", check_reports)

                def check_form_security() -> None:
                    security_report = run_form_security_check(qa_user)
                    for check in security_report["checks"]:
                        passed = bool(check["passed"])
                        add_check(
                            "Forms & Security",
                            str(check["name"]),
                            "passed" if passed else "failed",
                            str(check["details"]),
                        )

                run_module("Forms & Security", check_form_security)

                with database() as connection:
                    final_isolated_schema = {
                        row["name"]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                schema_unchanged = final_isolated_schema == isolated_schema
                add_check(
                    "Isolation",
                    "Temporary QA database schema unchanged",
                    "passed" if schema_unchanged else "failed",
                    "QA workflows used the existing local schema."
                    if schema_unchanged
                    else "A QA workflow changed the temporary database schema.",
                )

        with database() as connection:
            final_main_schema = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            live_fixtures = [
                connection.execute("SELECT 1 FROM products WHERE sku = ?", (product_sku,)).fetchone(),
                connection.execute("SELECT 1 FROM customers WHERE email = ?", (customer_email,)).fetchone(),
                connection.execute("SELECT 1 FROM inbox_messages WHERE subject = ?", (inbox_subject,)).fetchone(),
                connection.execute(
                    "SELECT 1 FROM agent_tasks WHERE title LIKE ? OR description LIKE ?",
                    (f"%{marker}%", f"%{marker}%"),
                ).fetchone(),
                connection.execute(
                    "SELECT 1 FROM agent_approvals WHERE title LIKE ?",
                    (f"%{marker}%",),
                ).fetchone(),
            ]
            if sale is not None:
                live_fixtures.append(
                    connection.execute(
                        "SELECT 1 FROM sales WHERE receipt_number = ?",
                        (sale["receipt_number"],),
                    ).fetchone()
                )
        no_live_fixture_data = all(row is None for row in live_fixtures)
        add_check(
            "Isolation",
            "Saved business data untouched",
            "passed"
            if no_live_fixture_data and final_main_schema == initial_schema
            else "failed",
            "Unique QA fixtures remained outside the live business database and its schema was unchanged."
            if no_live_fixture_data and final_main_schema == initial_schema
            else "QA fixture data appeared in the live database or its schema changed.",
        )

        add_check(
            "AI integrations",
            "Gemini and external channels",
            "skipped",
            "Sales/Marketing generation and external messaging were not invoked; no external calls or messages were made.",
        )

        passed_count = sum(check["status"] == "passed" for check in checks)
        failed_count = sum(check["status"] == "failed" for check in checks)
        skipped_count = sum(check["status"] == "skipped" for check in checks)
        status = "failed" if failed_count else "succeeded"
        summary = (
            f"CMS QA finished: {passed_count} passed, {failed_count} failed, "
            f"{skipped_count} skipped ({len(checks)} checks)."
        )
        report_content = {
            "summary": summary,
            "metrics": {
                "total_checks": len(checks),
                "passed_checks": passed_count,
                "failed_checks": failed_count,
                "skipped_checks": skipped_count,
            },
            "highlights": [
                f"{check['status'].upper()} | {check['module']}: {check['name']} - {check['details']}"
                for check in checks
            ],
            "data_note": (
                "Functional checks ran only against a disposable SQLite database. "
                "Live business data was not modified. Gemini-backed generation and external channels were skipped."
            ),
        }
        with database() as connection:
            cursor = connection.execute(
                """
                INSERT INTO agent_reports (user_id, report_type, title, content, created_at)
                VALUES (?, 'qa', 'CMS QA report', ?, ?)
                """,
                (int(user["id"]), json.dumps(report_content), utc_now()),
            )
            report_row = connection.execute(
                "SELECT * FROM agent_reports WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
            report = _report_resource(report_row)
            finish_agent_run(
                connection,
                run_id,
                status=status,
                output=json.dumps({
                    "summary": summary,
                    "checks": checks,
                    "report_id": report["id"],
                }),
                error_message=summary if failed_count else None,
            )
        return {
            "run_id": run_id,
            "agent": "cms_qa_agent",
            "status": status,
            "summary": summary,
            "checks": checks,
            "report_id": report["id"],
        }
    except Exception as error:
        logger.exception("CMS QA run failed unexpectedly (run_id=%s).", run_id)
        _record_agent_failure(run_id, str(error))
        raise HTTPException(
            status_code=500,
            detail="CMS QA could not complete. See its agent run log.",
        ) from None
