'use strict';
const { fail, toId } = require('../lib/http');

function mount(router) {
  router.get('/accounts/:id/balance', async (ctx) => {
    const id = toId(ctx.params.id);
    const { rows } = await ctx.db.query('SELECT balance_cents, credit_cents FROM accounts WHERE id = $1', [id]);
    if (rows.length === 0) throw fail(404, 'account_not_found');
    let available = rows[0].balance_cents + rows[0].credit_cents;
    if (available < 0) {
      available = 0;
    }
    ctx.body = { id, balance_cents: rows[0].balance_cents, available_cents: available };
  });
}

module.exports = { mount };
