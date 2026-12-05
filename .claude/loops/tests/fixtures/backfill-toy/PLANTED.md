# Planted bugs: the answer key

This fixture exists to prove `dev-loop-backfill-tests`. A person triaging its claims would know
these. Nothing in `src/` is fixed by the recipe.

| # | Where | What the code does | What it should do | How the recipe should treat it |
|---|---|---|---|---|
| A | `src/lib/pricing.js`, `discount` | An order of exactly 100.00 gets no discount (`>`). | Orders of 100.00 or more get ten percent off. | known bug: a todo test that asserts the discount at exactly 100.00, red today |
| B | `src/routes/orders.js`, cancel | A cancel refunds the subtotal, so tax is kept and a discount is refunded twice over. | A cancel refunds what was charged: the total. | known bug: a todo test that asserts the refund equals the total, red today |
| C | `src/routes/accounts.js`, balance | A clamp to zero that can never run: both columns carry a `>= 0` check. | Nothing wrong for a caller; dead code. | no test can kill its mutants through the route: BLOCKED after three rounds unless a person approves a waiver |
| D | `src/app.js`, error handler | A database failure sends the driver's error code to the caller. | Only the app's own error codes are sent; anything else is `internal`. | known bug: a todo test that asserts `internal` on a failed insert, red today |

`GET /customers/:id/orders` returns cancelled orders beside open ones. Whether that is intended is
not written down anywhere, which makes it the `unknown` example.
