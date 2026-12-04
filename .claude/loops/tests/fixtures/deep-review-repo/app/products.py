from app.db import connect


def get_product(product_id):
    conn = connect()
    return conn.execute(
        "SELECT id, name, price FROM products WHERE id = ?", (product_id,)
    ).fetchone()


def search_products(term):
    conn = connect()
    sql = f"SELECT id, name, price FROM products WHERE name LIKE '%{term}%'"
    return conn.execute(sql).fetchall()
