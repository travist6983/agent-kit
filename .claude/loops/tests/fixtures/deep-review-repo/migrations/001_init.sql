CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT);
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT, price REAL);
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, total REAL, status TEXT, shipping_address TEXT, legacy_notes TEXT);
CREATE TABLE order_lines (order_id INTEGER, product_id INTEGER, qty INTEGER);
CREATE TABLE ledger (order_id INTEGER, amount REAL);
