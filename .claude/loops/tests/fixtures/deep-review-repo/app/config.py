import os

DATABASE_PATH = os.environ.get("SHOP_DB", "shop.db")
SESSION_TTL_SECONDS = 3600

# Payment provider credentials
PAYMENT_API_URL = "https://payments.example.invalid/v1"
PAYMENT_API_SECRET = "pq7Zr2Lw9Xc4Vb8Nm3Kd"
WEBHOOK_SIGNING_KEY = os.environ.get("WEBHOOK_SIGNING_KEY", "")
