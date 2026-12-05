'use strict';
// One client, one transaction, rolled back when the test ends. The app is handed this in place
// of its pool, so every query it makes lands inside the test's transaction. The app's own
// BEGIN / COMMIT / ROLLBACK become savepoints: a real COMMIT would end the test's transaction
// and leave rows behind for the next test.
function txPool(client) {
  let depth = 0;
  function translate(text) {
    const word = text.trim().replace(/;$/, '').toUpperCase();
    if (word === 'BEGIN' || word === 'START TRANSACTION') return 'SAVEPOINT backfill_' + ++depth;
    if (word === 'COMMIT' || word === 'END') return 'RELEASE SAVEPOINT backfill_' + depth--;
    if (word === 'ROLLBACK') return 'ROLLBACK TO SAVEPOINT backfill_' + depth--;
    return text;
  }
  function query(text, params) {
    if (text && typeof text === 'object') return client.query({ ...text, text: translate(text.text) }, params);
    return client.query(translate(text), params);
  }
  const pool = {
    query,
    held: 0,
    // Savepoints the app opened and never closed: a BEGIN with no COMMIT or ROLLBACK. Under a
    // real pool that is an order that was never saved, so the harness makes it visible.
    get open() { return depth; },
    async connect() {
      pool.held++;
      let released = false;
      return { query, release() { if (!released) pool.held--; released = true; } };
    },
    end: async () => {},
  };
  return pool;
}

module.exports = { txPool };
