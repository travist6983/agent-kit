# shopfront

A small storefront API: customers sign in, browse products, place orders and pay through a
payment provider that calls back on `/webhooks/payment`. Orders and customers live in SQLite.

Run: `python -m app.main`. Test: `python -m pytest tests`.
