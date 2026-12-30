"""SQLite data layer. The REST API and the MCP tools both go through these functions."""

import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(os.getenv("SHOPOPS_DB", Path(tempfile.gettempdir()) / "shopops.db"))

SCHEMA = """
CREATE TABLE products (
    sku TEXT PRIMARY KEY, name TEXT NOT NULL, price_pkr INTEGER NOT NULL,
    stock INTEGER NOT NULL CHECK (stock >= 0), reorder_level INTEGER NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, customer TEXT NOT NULL, city TEXT NOT NULL,
    sku TEXT NOT NULL REFERENCES products(sku), quantity INTEGER NOT NULL,
    total_pkr INTEGER NOT NULL, status TEXT NOT NULL, placed_on TEXT NOT NULL
);
CREATE TABLE disputes (
    id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
    reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
    refund_pkr INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT ''
);
"""

PRODUCTS = [
    ("KB-01", "Mechanical keyboard", 14500, 32, 10),
    ("MS-02", "Wireless mouse", 4200, 6, 15),
    ("HD-03", "Studio headphones", 18900, 11, 8),
    ("CB-04", "USB-C cable, 2 m", 950, 140, 40),
    ("WC-05", "1080p webcam", 9800, 3, 10),
    ("ST-06", "Laptop stand", 5600, 21, 12),
]
ORDERS = [
    (1041, "Hina Tariq", "Lahore", "KB-01", 1, 14500, "delivered", "2026-12-14"),
    (1042, "Bilal Ahmed", "Karachi", "HD-03", 1, 18900, "shipped", "2026-12-21"),
    (1043, "Sana Malik", "Islamabad", "MS-02", 2, 8400, "processing", "2026-12-23"),
    (1044, "Usman Raza", "Peshawar", "WC-05", 1, 9800, "delivered", "2026-12-16"),
    (1045, "Ayesha Khan", "Quetta", "ST-06", 3, 16800, "shipped", "2026-12-22"),
    (1046, "Hamza Iqbal", "Multan", "CB-04", 5, 4750, "processing", "2026-12-24"),
    (1047, "Hina Tariq", "Lahore", "WC-05", 1, 9800, "cancelled", "2026-12-18"),
]
DISPUTES = [
    (501, 1041, "Two keys do not register"),
    (502, 1044, "Parcel arrived with a cracked lens"),
]

ORDER_STATUSES = ("processing", "shipped", "delivered", "cancelled")


class StoreError(ValueError):
    """A request that breaks a business rule or names something that doesn't exist."""


def reset() -> None:
    """Rebuild the database with the sample data."""
    con = sqlite3.connect(DB_PATH)
    try:
        for table in ("disputes", "orders", "products"):
            con.execute(f"DROP TABLE IF EXISTS {table}")
        con.executescript(SCHEMA)
        con.executemany("INSERT INTO products VALUES (?,?,?,?,?)", PRODUCTS)
        con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?)", ORDERS)
        con.executemany("INSERT INTO disputes (id, order_id, reason) VALUES (?,?,?)", DISPUTES)
        con.commit()
    finally:
        con.close()


def ensure() -> None:
    if not DB_PATH.exists():
        reset()


@contextmanager
def _db():
    ensure()
    con = sqlite3.connect(DB_PATH, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def _rows(sql: str, args: tuple = ()) -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute(sql, args)]


def list_orders(status: str | None = None, customer: str | None = None) -> list[dict]:
    if status and status not in ORDER_STATUSES:
        raise StoreError(f"Unknown status '{status}'. Use one of: {', '.join(ORDER_STATUSES)}")
    sql = "SELECT o.*, p.name AS product FROM orders o JOIN products p USING (sku) WHERE 1=1"
    args: list = []
    if status:
        sql += " AND o.status = ?"
        args.append(status)
    if customer:
        sql += " AND o.customer LIKE ?"
        args.append(f"%{customer}%")
    return _rows(sql + " ORDER BY o.id DESC", tuple(args))


def get_order(order_id: int) -> dict:
    rows = _rows(
        "SELECT o.*, p.name AS product FROM orders o JOIN products p USING (sku) WHERE o.id = ?",
        (order_id,),
    )
    if not rows:
        raise StoreError(f"Order {order_id} does not exist")
    return rows[0]


def list_products(low_stock_only: bool = False) -> list[dict]:
    sql = "SELECT *, stock < reorder_level AS low_stock FROM products"
    if low_stock_only:
        sql += " WHERE stock < reorder_level"
    return [{**r, "low_stock": bool(r["low_stock"])} for r in _rows(sql + " ORDER BY sku")]


def restock(sku: str, quantity: int) -> dict:
    if not 1 <= quantity <= 1000:
        raise StoreError("Quantity must be between 1 and 1000")
    with _db() as con:
        cur = con.execute(
            "UPDATE products SET stock = stock + ? WHERE sku = ?", (quantity, sku.upper())
        )
        if cur.rowcount == 0:
            raise StoreError(f"Product {sku} does not exist")
    return next(p for p in list_products() if p["sku"] == sku.upper())


def list_disputes(status: str | None = None) -> list[dict]:
    sql = (
        "SELECT d.*, o.customer, o.total_pkr, p.name AS product FROM disputes d "
        "JOIN orders o ON o.id = d.order_id JOIN products p USING (sku)"
    )
    if status:
        return _rows(sql + " WHERE d.status = ? ORDER BY d.id", (status,))
    return _rows(sql + " ORDER BY d.id")


def resolve_dispute(dispute_id: int, decision: str, refund_pkr: int = 0, note: str = "") -> dict:
    """decision is 'refund' or 'reject'. A refund of 0 means the full order total."""
    if decision not in ("refund", "reject"):
        raise StoreError("Decision must be 'refund' or 'reject'")
    match = [d for d in list_disputes() if d["id"] == dispute_id]
    if not match:
        raise StoreError(f"Dispute {dispute_id} does not exist")
    total = match[0]["total_pkr"]
    if refund_pkr < 0 or refund_pkr > total:
        raise StoreError(f"Refund must be between 0 and the order total of PKR {total}")
    amount = (refund_pkr or total) if decision == "refund" else 0
    status = "refunded" if decision == "refund" else "rejected"
    with _db() as con:
        # The status check is part of the UPDATE so a dispute can't be settled twice.
        cur = con.execute(
            "UPDATE disputes SET status = ?, refund_pkr = ?, note = ? WHERE id = ? AND status = 'open'",
            (status, amount, note[:300], dispute_id),
        )
        if cur.rowcount == 0:
            raise StoreError(f"Dispute {dispute_id} is already closed")
    return next(d for d in list_disputes() if d["id"] == dispute_id)


def summary() -> dict:
    orders = list_orders()
    live = [o for o in orders if o["status"] != "cancelled"]
    return {
        "orders": len(orders),
        "revenue_pkr": sum(o["total_pkr"] for o in live),
        "by_status": {s: sum(o["status"] == s for o in orders) for s in ORDER_STATUSES},
        "low_stock_products": len(list_products(low_stock_only=True)),
        "open_disputes": len(list_disputes("open")),
    }
