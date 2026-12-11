#!/usr/bin/env node
// 生成《依赖版本清单.md》：把「实际锁定的版本」从 uv.lock / package-lock.json 里读出来，
// 与「已经钉死的镜像/运行时」合并成一份可审计的文档。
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
        // 内部 workspace 包不算外部依赖（aihub-core / aihub-canvas / aihub-data）
        if (name.startsWith('aihub-')) continue;
        rows.push({ name, constraint, locked: locked.get(name) ?? 'workspace', scope, kind: sec });
      }
    }
  }
  // 去重：同一包可能被多个 workspace 依赖，保留第一次出现的约束
  const seen = new Set();
  return rows.filter((r) => (seen.has(r.name) ? false : (seen.add(r.name), true)));
}

// ---------------- 静态：镜像与运行时（钉死值） ----------------
const IMAGES = [
  ['python:3.12.13-slim', 'sha256:229a2c5bfa27522db7815ea81f9bed70af17ccb9de9fc7ad142b1877b5830d36', '后端运行时基础镜像', 'Dockerfile.server'],
  ['ghcr.io/astral-sh/uv:0.11.21', 'sha256:ff07b86af50d4d9391d9daf4ff89ce427bc544f9aae87057e69a1cc0aa369946', '构建期 uv 二进制（与开发机一致）', 'Dockerfile.server'],
  ['postgres:18.4-alpine', 'sha256:9a8afca54e7861fd90fab5fdf4c42477a6b1cb7d293595148e674e0a3181de15', '数据库（与本机 18.4 同版本）', 'docker-compose.yml'],
  ['nginxinc/nginx-unprivileged:1.30.6-alpine', 'sha256:f5116ed4606f3eb015dd4a8e28cb9b351476dc0ad4bc6e9f93b19cec130cdf03', 'ui 镜像运行阶段（静态托管 + 反代）', 'Dockerfile.ui'],
  ['node:22.12.0-alpine', '（构建阶段，未固定 digest）', 'ui 镜像构建阶段（npm ci + vite build）', 'Dockerfile.ui'],
];

const RUNTIMES = [
  ['Python（后端）', '3.12.13', 'server/.python-version（uv 自动下载）；Dockerfile.server FROM'],
  ['uv', '0.11.21', 'Dockerfile.server COPY --from；开发机实测同版本'],
  ['Node.js', '26.13.0（本机）', '.nvmrc；ui 镜像构建阶段固定 node:22.12.0-alpine（满足 engines >=22.12.0）'],
  ['npm', '11.20.0', 'package.json 的 packageManager 字段'],
  ['Docker Engine', '29.9.2', '唯一的部署方式（docker compose）'],
];

// ---------------- 生成 ----------------
const [uvMap, pyDeps, npmDeps] = await Promise.all([readUvLock(), readPyproject(), readNpm()]);
const today = new Date().toISOString().slice(0, 10);

const pyRows = pyDeps
  .map((d) => `| ${d.name} | \`${d.constraint || '—'}\` | ${uvMap.get(d.name) ?? '⚠ 未锁定'} | ${d.group === 'train' ? '训练 extras' : '运行时'} |`)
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

> 本文件由 \`scripts/gen-deps-doc.mjs\` 生成（生成区不要手改）。最后生成：${today}
> 版本来源：Python 取 \`server/uv.lock\`，Node 取 \`package-lock.json\`，镜像取已钉死的 tag。
> 升降级流程见 §6。

## 1. 锁定现状

| 层 | 原来 | 现在 | 锁在哪里 |
| --- | --- | --- | --- |
| Python 库 | pyproject 只有 \`>=\` 区间 | 已精确锁定（uv.lock） | \`server/uv.lock\` |
| Node 库 | package.json 多为 \`^\` 区间 | 已精确锁定（package-lock） | \`package-lock.json\` |
| 容器镜像 | \`:latest\` / \`:alpine\` 浮动 | 已钉精确 tag + digest | Dockerfile / compose |
| 语言运行时 | 3.11 与 3.12 不一致 | 统一 3.12.13 | \`.python-version\` + Dockerfile |

## 2. 基础设施镜像（已钉死）

| 镜像 | digest | 用途 | 改动位置 |
| --- | --- | --- | --- |
${IMAGES.map(([img, dig, use, file]) => `| \`${img}\` | \`${dig}\` | ${use} | ${file} |`).join('\n')}

## 3. 运行时与系统组件

| 组件 | 固定版本 | 约束方式 |
| --- | --- | --- |
${RUNTIMES.map(([n, v, how]) => `| ${n} | ${v} | ${how} |`).join('\n')}

## 4. Python 直接依赖（${pyDeps.length} 个）

| 包 | pyproject 约束 | 锁定版本 | 分组 |
| --- | --- | --- | --- |
${pyRows}

> 传递依赖同样锁定在 \`uv.lock\`（共 ${uvMap.size} 个包）。训练依赖（torch/torchvision/ultralytics/
> opencv-python-headless/psutil/onnxruntime）体积大（约 4–5 GB），**恒装进 server 镜像**——本项目只部署在有 NVIDIA 卡的机器上。
>
> **torch 是 CUDA 版而不是 PyPI 的 CPU 版**：\`server/pyproject.toml\` 末尾用
> \`[[tool.uv.index]]\`（\`pytorch-cu130\`，\`explicit = true\`）+ \`[tool.uv.sources]\` 把 torch / torchvision
> 钉到 \`download.pytorch.org/whl/cu130\`。PyPI 上 Windows 的 torch 恒为 \`+cpu\`，装了也不会启用显卡。
> cu130 索引的版本通常比 PyPI 慢半档，这是索引上限，不是刻意降级。

## 5. Node 直接依赖（${npmDeps.length} 个）

${npmSections}

> 完整传递依赖见 \`package-lock.json\`。

## 6. 安装与升级规则

**安装（必须走锁定，禁止隐式升级）**

\`\`\`bash
cd server && uv sync --locked     # 严格按 uv.lock，不重新解析
cd ui && npm ci                   # 严格按 package-lock.json
\`\`\`

**升级流程（任一层）**

1. 改声明：\`pyproject.toml\` 的约束 / \`package.json\` 的版本；
2. 重新解析：\`uv lock\`（或 \`npm install\` 生成新 lock）；
3. 重跑 \`node scripts/gen-deps-doc.mjs\` 更新本文件；
4. 镜像升级：改 tag → \`docker buildx imagetools inspect <tag>\` 取新 digest → 同步 §2；
5. 跑 \`aihub smoke\` / 前端构建验证后提交（lock 与清单必须同一 commit）。

## 7. 已知差异与决策

| 事项 | 现状 | 决策 |
| --- | --- | --- |
| Python 为何停在 3.12.13 而非更新的 3.12.16 | 3.12 分支自 3.12.14 起进入 security-only，python.org 只发源码包（无 amd64.exe）；python-build-standalone 也只构建到 3.12.13 | 3.12.13 是 Windows 上可安装的最新 3.12；宿主与容器统一到此版本，保证补丁号一致 |
| nginx | 容器 1.30.6-alpine | 只用容器版（Windows 原生 nginx 部署已移除），一个版本没有对齐问题 |
| PostgreSQL 18.4 | 容器 18.4-alpine，走 \`trust\` 免密（不发布 5432） | 与上游 CVAT 一致；免密的前提是端口不出 compose 网络 |
| Redis | 容器里有，但代码未引用 | 已钉版本保留；确认不用后可整段删除 |
| torch 在 extras 里且恒装 | 没有 \`INSTALL_TRAIN\` 开关 | 只部署在有 NVIDIA 卡的机器上 |
`;

if (dryRun) {
  console.log(md);
} else {
  await writeFile(outPath, md, 'utf8');
  console.log(`已生成 ${outPath}`);
  console.log(`Python 直接依赖 ${pyDeps.length} 个 / 锁定包 ${uvMap.size} 个 / Node 直接依赖 ${npmDeps.length} 个 / 镜像 ${IMAGES.length} 个`);
}
