'use strict';
const { fail, toId } = require('../lib/http');
const pricing = require('../lib/pricing');

function mount(router) {
  router.post('/orders', async (ctx) => {
    const body = ctx.request.body || {};
    const items = Array.isArray(body.items) ? body.items : [];
    if (items.length === 0) throw fail(400, 'no_items');
    for (const item of items) {
      if (!Number.isInteger(item.qty) || item.qty < 1) throw fail(400, 'bad_qty');
    }
    const account = await ctx.db.query('SELECT id, customer_id FROM accounts WHERE id = $1', [body.account_id]);
    if (account.rows.length === 0) throw fail(404, 'account_not_found');
    const customer = await ctx.db.query('SELECT id, email FROM customers WHERE id = $1', [account.rows[0].customer_id]);
    const region = await ctx.db.query('SELECT code FROM regions WHERE code = $1', [body.region]);
    if (region.rows.length === 0) throw fail(422, 'unknown_region');

    const quote = await ctx.edges.tax.quote({ region: body.region, amount_cents: pricing.subtotal(items) });
    const totals = pricing.price(items, quote.tax_cents);
    const charge = await ctx.edges.payment.charge({ account_id: body.account_id, amount_cents: totals.total_cents });
    if (charge.status !== 'succeeded') throw fail(402, 'payment_declined');

    const client = await ctx.db.connect();
    let orderId;
    try {
      await client.query('BEGIN');
      const inserted = await client.query(
        `INSERT INTO orders (customer_id, account_id, region, status, subtotal_cents, discount_cents, tax_cents, total_cents, charge_id)
         VALUES ($1, $2, $3, 'paid', $4, $5, $6, $7, $8) RETURNING id`,
        [customer.rows[0].id, body.account_id, body.region, totals.subtotal_cents, totals.discount_cents, totals.tax_cents, totals.total_cents, charge.id]
      );
      orderId = Number(inserted.rows[0].id);
      for (const item of items) {
        await client.query('INSERT INTO order_items (order_id, sku, qty, unit_cents) VALUES ($1, $2, $3, $4)', [orderId, item.sku, item.qty, item.unit_cents]);
      }
      await client.query('COMMIT');
    } catch (err) {
      await client.query('ROLLBACK');
      throw err;
    } finally {
      client.release();
    }

    await ctx.edges.mail.send({ to: customer.rows[0].email, template: 'order-confirmation', order_id: orderId });
    await ctx.edges.search.index({ type: 'order', id: orderId, status: 'paid' });
    ctx.status = 201;
    ctx.body = { id: orderId, status: 'paid', ...totals };
  });

  router.post('/orders/:id/cancel', async (ctx) => {
    const id = toId(ctx.params.id);
    const found = await ctx.db.query('SELECT id, status, subtotal_cents, total_cents, charge_id, customer_id FROM orders WHERE id = $1', [id]);
    if (found.rows.length === 0) throw fail(404, 'order_not_found');
    const order = found.rows[0];
    if (order.status !== 'paid') throw fail(409, 'not_cancellable');

    await ctx.db.query("UPDATE orders SET status = 'cancelled' WHERE id = $1", [id]);
    await ctx.edges.payment.refund({ charge_id: order.charge_id, amount_cents: order.subtotal_cents });
    const customer = await ctx.db.query('SELECT email FROM customers WHERE id = $1', [order.customer_id]);
    await ctx.edges.mail.send({ to: customer.rows[0].email, template: 'order-cancelled', order_id: id });
    ctx.body = { id, status: 'cancelled' };
  });

  router.get('/customers/:id/orders', async (ctx) => {
    const id = toId(ctx.params.id);
    const { rows } = await ctx.db.query(
      'SELECT id, status, total_cents FROM orders WHERE customer_id = $1 ORDER BY created_at DESC, id DESC',
      [id]
    );
    ctx.body = { orders: rows.map((row) => ({ id: Number(row.id), status: row.status, total_cents: row.total_cents })) };
  });
}

module.exports = { mount };
