'use strict';
// Fake customers, accounts and orders, made per test and gone with its rollback.
// No row here was ever a real one. Lookup tables come from the seeds, never from a factory.
let n = 0;
const unique = () => process.pid + '_' + ++n;

function factories(client) {
  async function insert(table, row) {
    const cols = Object.keys(row);
    const marks = cols.map((_, i) => '$' + (i + 1));
    const sql = 'INSERT INTO ' + table + ' (' + cols.join(', ') + ') VALUES (' + marks.join(', ') + ') RETURNING *';
    const { rows } = await client.query(sql, cols.map((c) => row[c]));
    return rows[0];
  }
  const make = {
    async customer(over = {}) {
      return insert('customers', { email: 'customer_' + unique() + '@example.test', name: 'Test Customer', ...over });
    },
    async account(over = {}) {
      const customer_id = over.customer_id || (await make.customer()).id;
      return insert('accounts', { customer_id, balance_cents: 0, credit_cents: 0, ...over });
    },
    async order(over = {}) {
      const account = over.account_id ? null : await make.account(over.customer_id ? { customer_id: over.customer_id } : {});
      return insert('orders', {
        customer_id: over.customer_id || account.customer_id,
        account_id: over.account_id || account.id,
        region: 'north',
        status: 'paid',
        subtotal_cents: 1000,
        discount_cents: 0,
        tax_cents: 0,
        total_cents: 1000,
        charge_id: 'ch_' + unique(),
        ...over,
      });
    },
  };
  return make;
}

module.exports = { factories };
