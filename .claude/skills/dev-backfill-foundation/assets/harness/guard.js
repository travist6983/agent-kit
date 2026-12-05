'use strict';
// The network guard. Loaded first by the harness, so every test runs under it.
// A test process may talk to the test database and to nothing else, and may not open a port.
// This is what makes "fakes only at the network edge" a fact and not a habit: a client that was
// not faked fails loudly here.
const net = require('node:net');

const allowed = new Set();
const blocked = [];

function allow(host, port) {
  for (const h of host === 'localhost' ? ['localhost', '127.0.0.1', '::1'] : [host]) allowed.add(h + ':' + port);
}

function target(args) {
  const first = Array.isArray(args[0]) ? args[0][0] : args[0];
  if (first && typeof first === 'object') return first.path ? null : (first.host || 'localhost') + ':' + first.port;
  if (typeof first === 'number') return (typeof args[1] === 'string' ? args[1] : 'localhost') + ':' + first;
  return null; // a unix socket or pipe: local by construction
}

const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function guardedConnect(...args) {
  const to = target(args);
  if (to && !allowed.has(to)) {
    blocked.push(to);
    throw new Error('backfill guard: outbound connection to ' + to + ' is not allowed in a test; fake that edge');
  }
  return connect.apply(this, args);
};

net.Server.prototype.listen = function guardedListen() {
  throw new Error('backfill guard: the app tried to listen on a port; tests call it in process');
};

module.exports = { allow, blocked };
