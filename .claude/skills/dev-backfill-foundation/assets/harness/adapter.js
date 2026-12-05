'use strict';
// The app-specific part of the harness: how to build this app, and what each edge answers by
// default. Everything else in this directory is the same for every app.
const { createApp } = require('../../src/app');

// One entry per client at the network edge, one function per call the app makes on it.
// The value is the default answer; a test changes it with h.edge(name, method).returns(...).
const edgeDefaults = {
  mail: { send: { queued: true } },
  search: { index: { ok: true } },
  tax: { quote: { tax_cents: 0 } },
  payment: {
    charge: { id: 'ch_test', status: 'succeeded' },
    refund: { id: 're_test', status: 'succeeded' },
  },
};

function buildApp({ db, edges }) {
  return createApp({ db, edges });
}

module.exports = { buildApp, edgeDefaults };
