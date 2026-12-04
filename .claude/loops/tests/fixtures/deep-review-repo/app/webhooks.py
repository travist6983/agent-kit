import json

from app.db import connect


def payment_webhook(request):
    event = json.loads(request["body"])
    conn = connect()
    try:
        if event["type"] == "payment.succeeded":
            conn.execute(
                "UPDATE orders SET status = 'paid' WHERE id = ?", (event["order_id"],)
            )
            conn.execute(
                "INSERT INTO ledger (order_id, amount) VALUES (?, ?)",
                (event["order_id"], event["amount"]),
            )
            conn.commit()
    except Exception:
        pass
    return {"status": 200}
