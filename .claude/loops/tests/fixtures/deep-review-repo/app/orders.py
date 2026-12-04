import logging

from app.db import connect
from app.products import get_product

log = logging.getLogger(__name__)
TAX_RATE = 0.0825


def order_total(lines):
    total = 0.0
    for line in lines:
        product = get_product(line["product_id"])
        total += product["price"] * line["qty"]
    return round(total * (1 + TAX_RATE), 2)


def place_order(user_id, lines):
    conn = connect()
    total = order_total(lines)
    cur = conn.execute(
        "INSERT INTO orders (customer_id, total, status) VALUES (?, ?, 'pending')",
        (user_id, total),
    )
    order_id = cur.lastrowid
    for line in lines:
        conn.execute(
            "INSERT INTO order_lines (order_id, product_id, qty) VALUES (?, ?, ?)",
            (order_id, line["product_id"], line["qty"]),
        )
    conn.commit()
    return order_id


def list_orders(user_id):
    conn = connect()
    return conn.execute(
        "SELECT id, total, status FROM orders WHERE customer_id = ?", (user_id,)
    ).fetchall()


def get_order(user_id, order_id):
    conn = connect()
    return conn.execute(
        "SELECT id, customer_id, total, status, shipping_address FROM orders WHERE id = ?",
        (order_id,),
    ).fetchone()


def cancel_order(user_id, order_id):
    conn = connect()
    try:
        conn.execute(
            "UPDATE orders SET status = 'cancelled' WHERE id = ? AND customer_id = ?",
            (order_id, user_id),
        )
        conn.commit()
    except Exception:
        pass
    return {"status": 200}
