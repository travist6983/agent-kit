from app import auth, orders, products, webhooks

ROUTES = {
    ("POST", "/signin"): lambda r: {"token": auth.sign_in(r["email"], r["password"])},
    ("GET", "/products/search"): lambda r: products.search_products(r["q"]),
    ("GET", "/products/{id}"): lambda r: products.get_product(r["id"]),
    ("POST", "/orders"): auth.require_user(lambda r, uid: orders.place_order(uid, r["lines"])),
    ("GET", "/orders"): auth.require_user(lambda r, uid: orders.list_orders(uid)),
    ("GET", "/orders/{id}"): auth.require_user(lambda r, uid: orders.get_order(uid, r["id"])),
    ("POST", "/orders/{id}/cancel"): auth.require_user(lambda r, uid: orders.cancel_order(uid, r["id"])),
    ("POST", "/webhooks/payment"): webhooks.payment_webhook,
}


def dispatch(method, path, request):
    handler = ROUTES.get((method, path))
    if handler is None:
        return {"status": 404}
    try:
        return handler(request)
    except Exception:
        return {"status": 200}


if __name__ == "__main__":
    print("shopfront ready")
