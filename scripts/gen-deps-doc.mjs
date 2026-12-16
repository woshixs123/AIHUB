#!/usr/bin/env node
// 生成《依赖版本清单.md》：把实际锁定的版本从 uv.lock / package-lock.json 读出，
// 与已钉死的镜像/运行时合并成一份可审计的清单。
// 依赖变化后重跑本脚本即可，不要手改生成区。
// 用法：node scripts/gen-deps-doc.mjs [--dry-run]
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const outPath = path.join(root, 'docs', '依赖版本清单.md');
const dryRun = process.argv.includes('--dry-run');

// ---------------- Python ----------------
async function readUvLock() {
  const text = await readFile(path.join(root, 'server', 'uv.lock'), 'utf8');
  const map = new Map();
  for (const b of text.split(/^\[\[package\]\]$/m).slice(1)) {
    const name = b.match(/^name = "([^"]+)"/m)?.[1];
    const version = b.match(/^version = "([^"]+)"/m)?.[1];
    if (name && version) map.set(name, version);
  }
  return map;
}

async function readPyproject() {
  const text = await readFile(path.join(root, 'server', 'pyproject.toml'), 'utf8');
  const depBlock = text.match(/^dependencies = \[([\s\S]*?)^\]/m)?.[1] ?? '';
  const parse = (block, group) =>
    [...block.matchAll(/"([A-Za-z0-9_.\-]+)(?:\[[^\]]+\])?([^"]*)"/g)].map((m) => ({
      name: m[1].toLowerCase().replace(/_/g, '-'),
      constraint: m[2].trim(),
      group,
    }));
  const main = parse(depBlock, 'runtime');
  const trainBlock = text.match(/^train = \[([\s\S]*?)^\]/m)?.[1] ?? '';
  return [...main, ...parse(trainBlock, 'train')];
}

// ---------------- Node ----------------
async function readNpm() {
  const lock = JSON.parse(await readFile(path.join(root, 'package-lock.json'), 'utf8'));
  const locked = new Map();
  for (const [key, meta] of Object.entries(lock.packages ?? {})) {
    const name = key.replace(/^.*node_modules\//, '');
    if (name && meta?.version) locked.set(name, meta.version);
  }
  const rows = [];
  for (const rel of ['ui', 'ui/packages/aihub-core', 'ui/packages/aihub-canvas', 'ui/packages/aihub-data']) {
    const pkg = JSON.parse(await readFile(path.join(root, rel, 'package.json'), 'utf8'));
    const scope = rel.replace('ui/packages/', '').replace(/^ui$/, 'ui');
    for (const sec of ['dependencies', 'devDependencies']) {
      for (const [name, constraint] of Object.entries(pkg[sec] ?? {})) {
        if (name.startsWith('aihub-')) continue;
        rows.push({ name, constraint, locked: locked.get(name) ?? 'workspace', scope, kind: sec });
      }
    }
  }
  const seen = new Set();
  return rows.filter((r) => (seen.has(r.name) ? false : (seen.add(r.name), true)));
}

// ---------------- 静态：镜像与运行时（钉死值） ----------------
const IMAGES = [
  ['python:3.12.13-slim', 'sha256:229a2c5bfa27522db7815ea81f9bed70af17ccb9de9fc7ad142b1877b5830d36', '后端运行时基础镜像', 'Dockerfile.server'],
  ['ghcr.io/astral-sh/uv:0.11.21', 'sha256:ff07b86af50d4d9391d9daf4ff89ce427bc544f9aae87057e69a1cc0aa369946', '构建期 uv 二进制', 'Dockerfile.server'],
  ['postgres:18.4-alpine', 'sha256:9a8afca54e7861fd90fab5fdf4c42477a6b1cb7d293595148e674e0a3181de15', '数据库', 'docker-compose.yml'],
  ['nginxinc/nginx-unprivileged:1.30.6-alpine', 'sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03', 'ui 镜像运行阶段', 'Dockerfile.ui'],
  ['node:22.12.0-alpine', '（构建阶段，未固定 digest）', 'ui 镜像构建阶段', 'Dockerfile.ui'],
];

const RUNTIMES = [
  ['Python', '3.12.13', 'server/.python-version；Dockerfile.server FROM'],
  ['uv', '0.11.21', 'Dockerfile.server COPY --from'],
  ['Node.js', '26.13.0（本机）', '.nvmrc；ui 构建阶段固定 node:22.12.0-alpine'],
  ['npm', '11.20.0', 'package.json 的 packageManager'],
  ['Docker Engine', '29.9.2', 'docker compose'],
];

// ---------------- 生成 ----------------
const [uvMap, pyDeps, npmDeps] = await Promise.all([readUvLock(), readPyproject(), readNpm()]);
const today = new Date().toISOString().slice(0, 10);

const pyRows = pyDeps
  .map((d) => `| ${d.name} | \`${d.constraint || '—'}\` | ${uvMap.get(d.name) ?? '⚠ 未锁定'} | ${d.group === 'train' ? '训练' : '运行时'} |`)
  .join('\n');

const groupBy = (rows, key) =>
  rows.reduce((acc, r) => ((acc[r[key]] ??= []).push(r), acc), {});

const npmSections = Object.entries(groupBy(npmDeps, 'scope'))
  .map(([scope, rows]) => {
    const lines = rows
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((r) => `${r.name}@${r.locked}`)
      .join('\n');
    return `**${scope}**（${rows.length}）\n\n\`\`\`\n${lines}\n\`\`\``;
  })
  .join('\n\n');

const md = `# 依赖版本清单

> 由 \`scripts/gen-deps-doc.mjs\` 生成，不要手改。最后生成：${today}
> 来源：Python 取 \`server/uv.lock\`，Node 取 \`package-lock.json\`，镜像取已钉死的 tag。

## 镜像

| 镜像 | digest | 用途 | 位置 |
| --- | --- | --- | --- |
${IMAGES.map(([img, dig, use, file]) => `| \`${img}\` | \`${dig}\` | ${use} | ${file} |`).join('\n')}

## 运行时

| 组件 | 版本 | 约束方式 |
| --- | --- | --- |
${RUNTIMES.map(([n, v, how]) => `| ${n} | ${v} | ${how} |`).join('\n')}

## Python 直接依赖（${pyDeps.length} 个）

| 包 | 约束 | 锁定版本 | 分组 |
| --- | --- | --- | --- |
${pyRows}

> 传递依赖也锁在 \`uv.lock\`（共 ${uvMap.size} 个包）。训练依赖恒装进 server 镜像——本项目只部署在有 NVIDIA 卡的机器上。
> torch / torchvision 由 \`server/pyproject.toml\` 的 \`[[tool.uv.index]]\`（\`pytorch-cu130\`，\`explicit = true\`）
> 钉到 \`download.pytorch.org/whl/cu130\`，不受 UV_INDEX 影响。

## Node 直接依赖（${npmDeps.length} 个）

${npmSections}

> 完整传递依赖见 \`package-lock.json\`。

## 安装与升级

\`\`\`bash
cd server && uv sync --locked     # 严格按 uv.lock
cd ui && npm ci                   # 严格按 package-lock.json
\`\`\`

升级：改声明 → \`uv lock\` / \`npm install\` 重新解析 → \`docker buildx imagetools inspect <tag>\` 取新 digest →
重跑 \`node scripts/gen-deps-doc.mjs\` → 验证后提交（lock 与清单同一 commit）。
`;

if (dryRun) {
  console.log(md);
} else {
  await writeFile(outPath, md, 'utf8');
  console.log(`已生成 ${outPath}`);
  console.log(`Python 直接依赖 ${pyDeps.length} 个 / 锁定包 ${uvMap.size} 个 / Node 直接依赖 ${npmDeps.length} 个 / 镜像 ${IMAGES.length} 个`);
}
