#!/usr/bin/env node
// 创建开发/测试数据库（默认 aihub_dev，可 DB_NAME 覆盖；库已存在则跳过）
// 用法：npm run db:create
// 连接信息默认 postgres/575718@localhost:5432，可用 DB_HOST/DB_PORT/DB_USERNAME/DB_PASSWORD 覆盖
import pg from 'pg';

const { Client } = pg;
const dbName = process.env.DB_NAME ?? 'aihub_dev';
const host = process.env.DB_HOST ?? 'localhost';
const port = process.env.DB_PORT ? Number(process.env.DB_PORT) : 5432;
const user = process.env.DB_USERNAME ?? 'postgres';
const password = process.env.DB_PASSWORD ?? '575718';

const client = new Client({ host, port, user, password, database: 'postgres' });
await client.connect();
const { rowCount } = await client.query('SELECT 1 FROM pg_database WHERE datname = $1', [dbName]);
if (rowCount > 0) {
  console.log(`数据库 ${dbName} 已存在，跳过创建`);
} else {
  await client.query(`CREATE DATABASE "${dbName}"`);
  console.log(`已创建数据库 ${dbName}（${host}:${port}）`);
}
await client.end();
