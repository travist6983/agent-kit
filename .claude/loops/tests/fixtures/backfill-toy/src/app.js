'use strict';
const Koa = require('koa');
const bodyParser = require('koa-bodyparser');
const Router = require('@koa/router');
const orders = require('./routes/orders');
const accounts = require('./routes/accounts');

// Builds the app and listens on nothing. `db` is anything with query() and connect();
// `edges` holds the clients for the services outside this process.
function createApp({ db, edges }) {
  const app = new Koa();
  app.context.db = db;
  app.context.edges = edges;

  app.use(async (ctx, next) => {
    try {
      await next();
    } catch (err) {
      ctx.status = err.status || 500;
      ctx.body = { error: err.code || 'internal' };
    }
  });
  app.use(bodyParser());

  const router = new Router();
  router.get('/health', (ctx) => {
    ctx.body = { ok: true };
  });
  orders.mount(router);
  accounts.mount(router);
  app.use(router.routes());
  app.use(router.allowedMethods());
  return app;
}

module.exports = { createApp };
