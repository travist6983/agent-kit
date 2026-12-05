'use strict';
// The only file that opens a port or a real pool. Tests never load it.
const { Pool } = require('pg');
const { createApp } = require('./app');
const edges = require('./edges');

const db = new Pool({ connectionString: process.env.DATABASE_URL });
const port = Number(process.env.PORT || 3000);
createApp({ db, edges }).listen(port);
