#!/usr/bin/env node
// 生成外部依赖版本清单：解析 server/uv.lock 与 package-lock.json，
// 只输出「直接依赖」的锁定版本，避免刷屏。
// 用法：node scripts/deps-report.mjs [--all]
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const showAll = process.argv.includes('--all');

// ---------- Python：uv.lock（TOML 子集解析） ----------
async function readUvLock() {
  const text = await readFile(path.join(root, 'server', 'uv.lock'), 'utf8');
  const packages = [];
  const blocks = text.split(/^\[\[package\]\]$/m).slice(1);
  for (const b of blocks) {
    const name = b.match(/^name = "([^"]+)"/m)?.[1];
    const version = b.match(/^version = "([^"]+)"/m)?.[1];
    if (name && version) packages.push({ name, version, raw: b });
  }
  return packages;
}

async function readPyproject() {
  const text = await readFile(path.join(root, 'server', 'pyproject.toml'), 'utf8');
  // 用行尾的 "]" 结束，避免被 extras 里的方括号（uvicorn[standard]）提前截断
  const depBlock = text.match(/^dependencies = \[([\s\S]*?)^\]/m)?.[1] ?? '';
  const direct = [...depBlock.matchAll(/"([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?([^"]*)"/g)].map((m) => ({
    name: m[1].toLowerCase().replace(/_/g, '-'),
    constraint: m[2].trim(),
  }));
  const extra = text.match(/\[project\.optional-dependencies\][\s\S]*?(?=\n\[|$)/)?.[0] ?? '';
  const extras = [...extra.matchAll(/"([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?([^"]*)"/g)].map((m) => ({
    name: m[1].toLowerCase().replace(/_/g, '-'),
    constraint: m[2].trim(),
    group: 'train',
  }));
  return [...direct, ...extras];
}

// ---------- Node：package-lock.json ----------
async function readNpm() {
  const lock = JSON.parse(await readFile(path.join(root, 'package-lock.json'), 'utf8'));
  const versions = new Map();
  for (const [key, meta] of Object.entries(lock.packages ?? {})) {
    const name = key.replace(/^.*node_modules\//, '');
    if (name && meta?.version) versions.set(name, meta.version);
  }
  const workspacePkg = async (rel) =>
    JSON.parse(await readFile(path.join(root, rel, 'package.json'), 'utf8'));

  const result = [];
  for (const rel of ['ui', 'ui/packages/aihub-core', 'ui/packages/aihub-canvas', 'ui/packages/aihub-data']) {
    const pkg = await workspacePkg(rel);
    for (const sec of ['dependencies', 'devDependencies']) {
      for (const [name, constraint] of Object.entries(pkg[sec] ?? {})) {
        if (!result.some((r) => r.name === name)) {
          result.push({ name, constraint, locked: versions.get(name) ?? '(workspace)', scope: rel.replace('ui/packages/', '').replace(/^ui$/, 'ui'), kind: sec });
        }
      }
    }
  }
  return result;
}

const [uvPkgs, pyDirect, npm] = await Promise.all([readUvLock(), readPyproject(), readNpm()]);
const uvMap = new Map(uvPkgs.map((p) => [p.name, p.version]));

console.log('## Python（server/uv.lock 实际锁定）\n');
console.log('| 包 | pyproject 约束 | 锁文件版本 |');
console.log('| --- | --- | --- |');
for (const d of pyDirect) {
  console.log(`| ${d.name} | \`${d.constraint || '(无)'}\` | ${uvMap.get(d.name) ?? '⚠ 未锁定'} |`);
}
if (showAll) {
  console.log(`\n锁文件共 ${uvPkgs.length} 个包。`);
}

console.log('\n## Node（package-lock.json 实际锁定）\n');
console.log('| 包 | package.json 约束 | 锁定版本 | 来源 |');
console.log('| --- | --- | --- | --- |');
for (const n of npm) {
  console.log(`| ${n.name} | \`${n.constraint}\` | ${n.locked} | ${n.scope} |`);
}
