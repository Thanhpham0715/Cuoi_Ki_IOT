import os
import re
import secrets
import sqlite3
import string
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote
from uuid import UUID

from dotenv import dotenv_values, load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(MODULE_DIR, ".env")
load_dotenv(ENV_PATH)

PORT = int(os.getenv("PORT", "4000"))
SEPAY_API_KEY = os.getenv("SEPAY_API_KEY", "").strip()
SERVICE_KEY = os.getenv("PHOTOBOOTH_PAYMENT_SERVICE_KEY", "").strip()

DB_PATH = os.path.join(MODULE_DIR, "payments.db")


def init_db() -> None:
    with get_db() as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                order_code TEXT PRIMARY KEY,
                booth_id TEXT NOT NULL,
                package_name TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING',
                created_at TEXT NOT NULL
            )
            """
        )
        columns = {column[1] for column in conn.execute("PRAGMA table_info(orders)")}
        for name in ("booking_id", "bank_id", "account_no", "account_name", "sepay_transaction_id"):
            if name not in columns:
                conn.execute(f"ALTER TABLE orders ADD COLUMN {name} TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS orders_booking ON orders(booking_id)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS orders_sepay_tx ON orders(sepay_transaction_id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS transfer_journal (
            sequence INTEGER PRIMARY KEY, reference TEXT NOT NULL UNIQUE, order_code TEXT,
            amount INTEGER NOT NULL, occurred_at REAL NOT NULL, status TEXT NOT NULL
        )""")


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def generate_order_code(length: int = 6) -> str:
    alphabet = string.ascii_uppercase + string.digits
    suffix = "".join(secrets.choice(alphabet) for _ in range(length))
    return f"PB{suffix}"


def build_vietqr_url(order_code: str, amount: int, bank_id: str, account_no: str, account_name: str) -> str:
    encoded_info = quote(order_code)
    encoded_name = quote(account_name)
    return (
        f"https://img.vietqr.io/image/{bank_id}-{account_no}-compact2.png"
        f"?amount={amount}&addInfo={encoded_info}&accountName={encoded_name}"
    )


init_db()

app = FastAPI(title="Photobooth Payment Backend", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class CreatePaymentRequest(BaseModel):
    booth_id: str = Field(..., min_length=1)
    package_name: str = Field(..., min_length=1)
    amount: int = Field(..., gt=0)


class CreatePaymentResponse(BaseModel):
    order_code: str
    booth_id: str
    package_name: str
    amount: int
    status: str
    qr_url: str
    bank_id: str
    account_no: str
    account_name: str
    created_at: str


@app.get("/")
def health_check():
    return {"status": "ok", "service": "photobooth-payment-backend"}


@app.post("/api/payments/create", response_model=CreatePaymentResponse)
def create_payment(payload: CreatePaymentRequest):
    return create_order(payload)


def order_response(row: sqlite3.Row) -> CreatePaymentResponse:
    fields = dict(row)
    fields["qr_url"] = build_vietqr_url(
        row["order_code"], row["amount"], row["bank_id"], row["account_no"], row["account_name"]
    )
    return CreatePaymentResponse(**fields)


def create_order(payload: CreatePaymentRequest, booking_id: str | None = None):
    with get_db() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM orders WHERE booking_id = ?", (booking_id,)).fetchone()
        if existing:
            if any(existing[field] != getattr(payload, field) for field in ("booth_id", "package_name", "amount")):
                raise HTTPException(status_code=409, detail="Booking already has a different payment")
            return order_response(existing)
        return insert_order(conn, payload, booking_id)


def insert_order(conn: sqlite3.Connection, payload: CreatePaymentRequest, booking_id: str | None):
    settings = dotenv_values(ENV_PATH)
    bank_id = (settings.get("BANK_ID") or "").strip()
    account_no = (settings.get("ACCOUNT_NO") or "").strip()
    account_name = (settings.get("ACCOUNT_NAME") or "").strip()
    if (
        not re.fullmatch(r"[A-Za-z0-9]+", bank_id)
        or not re.fullmatch(r"[A-Za-z0-9]{1,19}", account_no)
        or not account_name
    ):
        raise HTTPException(status_code=503, detail="Kiểm tra BANK_ID, ACCOUNT_NO và ACCOUNT_NAME trong ThanhToan_Ref/.env.")
    created_at = datetime.now(timezone.utc).isoformat()
    order_code = generate_order_code(6)

    while conn.execute("SELECT 1 FROM orders WHERE order_code = ?", (order_code,)).fetchone():
        order_code = generate_order_code(6)
    conn.execute(
        """INSERT INTO orders (order_code, booth_id, package_name, amount, status, created_at,
                               booking_id, bank_id, account_no, account_name)
           VALUES (?, ?, ?, ?, 'PENDING', ?, ?, ?, ?, ?)""",
        (order_code, payload.booth_id, payload.package_name, payload.amount, created_at,
         booking_id, bank_id, account_no, account_name),
    )
    return order_response(conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone())


def require_service_key(authorization: str | None):
    if not SERVICE_KEY or not secrets.compare_digest(
        (authorization or "").encode(), f"Bearer {SERVICE_KEY}".encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid payment service credentials")


@app.post("/api/internal/photobooth/orders/{booking_id}", response_model=CreatePaymentResponse)
def create_booking_order(booking_id: UUID, payload: CreatePaymentRequest, authorization: str | None = Header(None)):
    require_service_key(authorization)
    if not SEPAY_API_KEY:
        raise HTTPException(status_code=503, detail="SePay webhook authentication is not configured")
    return create_order(payload, str(booking_id))


@app.get("/api/internal/photobooth/orders/{booking_id}", response_model=CreatePaymentResponse)
def get_booking_order(booking_id: UUID, authorization: str | None = Header(None)):
    require_service_key(authorization)
    with get_db() as conn:
        order = conn.execute("SELECT * FROM orders WHERE booking_id = ?", (str(booking_id),)).fetchone()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order_response(order)


@app.post("/api/payments/sepay-webhook")
async def sepay_webhook(
    request: Request,
    authorization: Optional[str] = Header(default=None),
):
    if not SEPAY_API_KEY or not secrets.compare_digest(
        (authorization or "").strip().encode(), f"Apikey {SEPAY_API_KEY}".encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid SePay API key")

    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook JSON") from exc
    if not isinstance(body, dict) or body.get("transferType") != "in":
        return {"success": False, "message": "Expected an incoming transfer"}
    transfer_amount = body.get("transferAmount")
    transaction_id = body.get("id")
    if type(transfer_amount) is not int or transfer_amount <= 0 or type(transaction_id) is not int or transaction_id <= 0:
        return {"success": False, "message": "Invalid transfer amount or transaction ID"}

    codes = set(re.findall(r"(?<![A-Z0-9])PB[A-Z0-9]{6}(?![A-Z0-9])", " ".join(
        str(body.get(field) or "") for field in ("code", "content", "description")
    ).upper()))
    order_code = codes.pop() if len(codes) == 1 else None
    recipients = {str(body.get(field) or "").strip().upper() for field in ("accountNumber", "subAccount")} - {""}
    try:
        timestamp = datetime.strptime(str(body.get("transactionDate")), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone(timedelta(hours=7))).timestamp()
    except ValueError:
        timestamp = datetime.now(timezone.utc).timestamp()

    with get_db() as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM orders WHERE order_code = ?",
            (order_code,),
        ).fetchone()

        expected = row["account_no"] if row else dotenv_values(ENV_PATH).get("ACCOUNT_NO") or os.getenv("ACCOUNT_NO")
        if not expected or expected.strip().upper() not in recipients:
            return {"success": False, "message": "Transfer recipient does not match the order"}
        reference = str(transaction_id)
        if conn.execute("SELECT reference FROM transfer_journal WHERE reference=?", (reference,)).fetchone():
            return {"success": True}
        if not row:
            classification = "unmatched"
        elif row["status"] != "PENDING":
            classification = "matched" if reference == row["sepay_transaction_id"] else "late"
        elif transfer_amount < row["amount"]:
            classification = "short"
        elif conn.execute("SELECT order_code FROM orders WHERE sepay_transaction_id=?", (reference,)).fetchone():
            return {"success": False, "message": "Transfer already belongs to another order"}
        else:
            classification = "extra" if transfer_amount > row["amount"] else "matched"
            conn.execute(
                "UPDATE orders SET status = 'PAID', sepay_transaction_id = ? WHERE order_code = ?",
                (reference, order_code),
            )
        conn.execute("INSERT INTO transfer_journal(reference,order_code,amount,occurred_at,status) VALUES(?,?,?,?,?)",
                     (reference, order_code, transfer_amount, timestamp, classification))
    return {"success": True}


@app.get("/api/internal/photobooth/transfers")
def get_transfer_journal(after: int = 0, authorization: str | None = Header(None)):
    require_service_key(authorization)
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM transfer_journal WHERE sequence>? ORDER BY sequence LIMIT 100", (after,))
        return {"transfers": [dict(row) for row in rows]}


@app.get("/api/payments/status/{order_code}")
def get_payment_status(order_code: str):
    code = order_code.strip().upper()
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT order_code, booth_id, package_name, amount, status, created_at
            FROM orders
            WHERE order_code = ?
            """,
            (code,),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Order not found")

    return dict(row)


@app.post("/api/payments/mock-paid/{order_code}")
def mock_paid(order_code: str):
    code = order_code.strip().upper()
    with get_db() as conn:
        row = conn.execute(
            "SELECT order_code, status FROM orders WHERE order_code = ? AND booking_id IS NULL",
            (code,),
        ).fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Order not found")

        conn.execute(
            "UPDATE orders SET status = 'PAID' WHERE order_code = ?",
            (code,),
        )
        conn.commit()

    return {"success": True, "order_code": code, "status": "PAID"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=PORT, reload=True)
