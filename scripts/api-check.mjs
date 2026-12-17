#!/usr/bin/env node
/**
 * 前端调用 ↔ 后端 OpenAPI 对账（阶段 8，防接口漂移）。
 *
 * 背景：前端是 CVAT 的移植件，调用路径硬编码在 `aihub-core/src/server-proxy.ts`
 * 与 `ui/src` 的组件里；后端是自研 FastAPI。任何一侧改名（例如阶段 1 删了
 * `/api/cloudstorages`、阶段 6 删了 `PATCH /comments/{id}`）都不会让 tsc 报错，
 * 只会在运行时 404。这个脚本把两侧的「路径集合」拉平比对：
 *
 *   - 前端调用、后端不存在  → **error**（退出码 1）
 *   - 后端存在、前端未调用  → warning（可由白名单豁免，每项必须写理由）
 *
 * 路径层面比对，不比对方法：前端那套 `Axios.get/post` 写法里方法名与 URL 分散在
 * 不同参数上，静态提取成本高、误报多；方法错配由后端 405 + 浏览器实测兜底。
 *
 * 匹配规则（关键）：前端路径里的 `${id}` 归一成 `{p}`，代表「任意一段」，
 * 因此 `${backendAPI}/${instance}/${id}/preview` 能同时对上 projects / tasks /
 * jobs / models 的 preview。少数闭集变量（session、kind）会先展开成字面量，
 * 避免 `${session}s` 这种「动态值 + 后缀 s」被归一化毁掉。
 *
 * 用法：
 *   npm run api:check            # 在 ui/ 或仓库根执行
 *   node scripts/api-check.mjs --verbose
 *
 * OpenAPI 直接从 `app.main:app` 导出，**不需要后端在运行**，也不连数据库
 * （只构造路由表）。需要 `uv` 在 PATH 上（与后端日常命令一致）。
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const SERVER_DIR = path.join(ROOT, 'server');
const SCAN_DIRS = [
    path.join(ROOT, 'ui', 'src'),
    path.join(ROOT, 'ui', 'packages', 'aihub-core', 'src'),
    path.join(ROOT, 'ui', 'packages', 'aihub-canvas', 'src'),
    path.join(ROOT, 'ui', 'packages', 'aihub-data', 'src'),
];
const VERBOSE = process.argv.includes('--verbose');

/**
 * 闭集插值变量：值会在运行时决定路径里的**字面**段（不能归一成 {p}）。
 * 只登记能确认真实取值的；登记的必须是穷举且完整，否则会漏报/误报。
 */
const VAR_VALUES = {
    // server-proxy 的 `${session}s`：task / job → tasks / jobs
    session: ['task', 'job'],
    // admin 品牌上传 `${kind}`：logo / favicon
    kind: ['logo', 'favicon'],
};

/**
 * 前端调用、但后端**不在 OpenAPI 里**的路径：这些端点存在，只是
 * `include_in_schema=False`（我们刻意不让它们出现在 /api/schema 中）。
 */
const FRONTEND_ALLOW = new Map([
    ['/api/schema', 'GET /schema/ 存在但 include_in_schema=False（前端启动链路要读它）'],
    ['/api/server/health', 'health_check 别名 include_in_schema=False'],
    ['/api/user-agreements', 'user-agreements 端点 include_in_schema=False'],
]);

/**
 * 前端调用、后端确实没有的路径前缀 —— 按阶段 1 的决策，`aihub-core` 保留了
 * 上游 CVAT 的镜像方法（ui/src 已无入口，运行时不可达）；这些方法里的
 * `/${backendAPI}/quality/...` 之类会一直留在源码里，不是漏删。
 * 每条都写原因，将来真要删 core 里的类时，删掉对应前缀这一行即可。
 */
const FRONTEND_ALLOW_PREFIXES = [
    ['/api/cloudstorages', '阶段1：aihub-core 保留上游 CloudStorage 镜像，ui/src 不可达'],
    ['/api/quality', '阶段1：QualityConflict 被审核界面引用，类保留；质量页已从 ui/src 删除'],
    ['/api/consensus', '阶段1：ConsensusSettings 类保留镜像，ui/src 不可达'],
    ['/api/memberships', '阶段1：组织/成员/邀请入口已从 ui/src 删除，core 保留镜像'],
    ['/api/invitations', '阶段1：同上，core 保留镜像'],
    ['/api/webhooks', '阶段1：webhook 页面/入口已删，core 保留镜像'],
];

/**
 * 后端有、前端确实不调（或由非 HTTP 方式使用）的路径白名单。
 * key 用「规范化后的路径」（参数一律换成 {p}），每项必须写原因。
 */
const UNUSED_ALLOW = new Map([
    ['/api/health', '运维探活，供部署脚本与 nginx 自检（前端不调）'],
    ['/api/server/health', 'CVAT health_check 插件别名，前端启动链路只打 server/about'],
    ['/api/openapi.json', 'FastAPI 自带的 OpenAPI 文档'],
    ['/api/docs', 'Swagger UI'],
    ['/api/redoc', 'ReDoc'],
    ['/api/tasks/{p}/data/{p}', 'tus-js-client 根据创建响应中的 Location 动态调用 HEAD 和 PATCH'],
    ['/api/events', '事件上报空桩（前端不发）'],
    ['/api/webhooks', '按产品决策不做 webhook，仅保留空桩'],
    ['/api/webhooks/{p}', '按产品决策不做 webhook，仅保留空桩'],
    ['/api/webhooks/{p}/deliveries', '按产品决策不做 webhook，仅保留空桩'],
    ['/api/webhooks/{p}/ping', '按产品决策不做 webhook，仅保留空桩'],
    ['/api/memberships', '按产品决策不做组织，仅保留空桩'],
    ['/api/memberships/{p}', '按产品决策不做组织，仅保留空桩'],
    ['/api/invitations', '按产品决策不做组织，仅保留空桩'],
    ['/api/invitations/{p}', '按产品决策不做组织，仅保留空桩'],
    ['/api/invitations/{p}/resend', '按产品决策不做组织，仅保留空桩'],
    ['/api/organizations', '按产品决策不做组织，仅保留空桩（core 里 enableOrganization 恒空）'],
    ['/api/organizations/{p}', '按产品决策不做组织，仅保留空桩'],
    // 前端用 <img src> / <a download> 直接引用，不走 axios，静态扫描看不到
    ['/api/assets/{p}', '指南图片由 <img>/<a> 直接引用（浏览器带我方 cookie），非 fetch 调用'],
    ['/api/trainings/{p}/weights', '训练权重通过 <a download> 下载，非 fetch 调用'],
    ['/api/trainings/{p}/onnx', '导出的 onnx 同样通过 <a download> 下载，非 fetch 调用'],
    ['/api/users/self', 'CVAT 契约别名；本项目 cvat-core 用 /auth/me，外部脚本/PAT 可用这条'],
]);

// ---------------------------------------------------------------------------
// 1) 从后端导出 OpenAPI（不依赖服务在运行）
// ---------------------------------------------------------------------------

const PY_DUMP = path.join('scripts', 'dump_openapi.py');

function loadOpenapi() {
    const result = spawnSync('uv', ['run', '--no-sync', 'python', PY_DUMP], {
        cwd: SERVER_DIR,
        encoding: 'utf8',
        maxBuffer: 64 * 1024 * 1024,
        shell: false,
    });
    if (result.error) {
        console.error(`[api-check] 无法执行 uv：${result.error.message}`);
        console.error('            请确认 uv 在 PATH 上（与后端 `uv run aihub run` 一致）。');
        process.exit(2);
    }
    if (result.status !== 0) {
        console.error('[api-check] 导出 OpenAPI 失败：');
        console.error((result.stderr || result.stdout || '').trim());
        process.exit(2);
    }
    try {
        return JSON.parse(result.stdout);
    } catch (error) {
        console.error(`[api-check] OpenAPI JSON 解析失败：${error.message}`);
        process.exit(2);
    }
}

// ---------------------------------------------------------------------------
// 2) 路径规范化
// ---------------------------------------------------------------------------

/** 后端 `{task_id}` / 前端 `${id}` 一律收敛成 `{p}`，再统一去尾斜杠。 */
function normalizePath(raw) {
    let value = String(raw).trim();
    value = value.split('#')[0].split('?')[0];
    value = value.replace(/\{[^}]*\}/g, '{p}');
    value = value.replace(/\$\{[^}]*\}/g, '{p}');
    value = value.replace(/\\/g, '');
    // 嵌套模板（`${key}${cond ? `?locale=...` : ''}`）会把反引号截断，
    // 残留 `${locale` 这类半截插值：直接截断到它前面（查询串本来也要丢）
    value = value.replace(/\$\{.*$/, '');
    value = value.replace(/\$\{?$/, '');
    value = value.replace(/\/{2,}/g, '/');
    if (value.length > 1 && value.endsWith('/')) {
        value = value.slice(0, -1);
    }
    return value;
}

function segments(value) {
    return value.split('/').filter(Boolean);
}

/**
 * 前端路径（允许 {p} 通配）是否能对上后端某条路径。
 * - 段数必须相同
 * - 前端 {p} 匹配任意一段（字面或后端参数）
 * - 前端字面段必须与后端字面段相同
 */
function matchesFrontend(front, back) {
    const a = segments(front);
    const b = segments(back);
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
        if (a[i] === '{p}') continue;
        if (a[i] !== b[i]) return false;
    }
    return true;
}

// ---------------------------------------------------------------------------
// 3) 扫描前端
// ---------------------------------------------------------------------------

const PATH_LITERAL = /(['"`])((?:\/api\/|\$\{backendAPI\})[^'"`\n]*)\1/g;
const TEMPLATE_LITERAL = /`([^`\n]*)`/g;
// admin/api.ts 这类：request('/x', init, prefix) 的第一个参数是相对路径
const REQUEST_CALL = /request(?:<[^()]*>)?\(\s*(['"`])(\/[^'"`\n]*)\1\s*(?:,\s*[^,)\n]+)?\s*(?:,\s*(['"])(\/api[^'"\n]*)\3)?/g;

function isCommentLine(text, index) {
    const lineStart = text.lastIndexOf('\n', index) + 1;
    const prefix = text.slice(lineStart, index).trimStart();
    return prefix.startsWith('//') || prefix.startsWith('*') || prefix.startsWith('/*');
}

/** 该匹配是否位于行尾注释里（`foo(); // /api/x`），避免把注释当调用。 */
function isTrailingComment(text, index) {
    const lineStart = text.lastIndexOf('\n', index) + 1;
    const line = text.slice(lineStart, index);
    const before = line.replace(/\\./g, '').replace(/`[^`]*`/g, '').replace(/('[^']*'|"[^"]*")/g, '');
    return before.includes('//');
}

/** 声明式字面量（`const API = '/api/admin'`、`prefix = '/api/admin'`）不是调用。 */
function isDeclaration(text, index) {
    const before = text.slice(Math.max(0, index - 40), index).trimEnd();
    return before.endsWith('=');
}

function listFiles(dir) {
    if (!fs.existsSync(dir)) return [];
    const out = [];
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
            if (entry.name === 'node_modules' || entry.name === 'dist') continue;
            out.push(...listFiles(full));
        } else if (/\.(ts|tsx)$/.test(entry.name) && !entry.name.endsWith('.d.ts')) {
            out.push(full);
        }
    }
    return out;
}

function expandKnownVars(raw) {
    let results = [raw];
    for (const [name, values] of Object.entries(VAR_VALUES)) {
        const token = `\${${name}}`;
        if (!raw.includes(token)) continue;
        const next = [];
        for (const item of results) {
            for (const value of values) next.push(item.split(token).join(value));
        }
        results = next;
    }
    return results;
}

function scanFrontend() {
    /** @type {Map<string, Set<string>>} 规范化路径 -> 出现文件（去重展示） */
    const calls = new Map();

    const add = (raw, file) => {
        for (const expanded of expandKnownVars(raw)) {
            let value = expanded;
            // 两种前缀写法都映射到 /api（config.backendAPI 与解构后的 backendAPI）
            for (const prefix of ['${backendAPI}', '${config.backendAPI}']) {
                if (value.startsWith(prefix)) {
                    value = `/api${value.slice(prefix.length)}`;
                    break;
                }
            }
            if (!value.startsWith('/') && !value.startsWith('/api')) {
                value = `/${value}`;
            }
            const normalized = normalizePath(value);
            if (!normalized.startsWith('/api')) continue;
            if (!calls.has(normalized)) calls.set(normalized, new Set());
            calls.get(normalized).add(path.relative(ROOT, file));
        }
    };

    for (const dir of SCAN_DIRS) {
        for (const file of listFiles(dir)) {
            const text = fs.readFileSync(file, 'utf8');

            // 文件内基址常量：`const API = '/api/admin'`（模板里 `${API}/x`）
            const constants = new Map();
            for (const match of text.matchAll(/const\s+([A-Za-z_$][\w$]*)\s*=\s*(['"])(\/api[^'"]*)\2/g)) {
                constants.set(match[1], match[3]);
            }
            const resolveConstants = (raw) => {
                let value = raw;
                for (const [name, base] of constants) {
                    value = value.split(`\${${name}}`).join(base);
                }
                return value;
            };

            // 默认参数形式的基址：`function request(path, init = {}, prefix = '/api/admin')`
            const defaultPrefix = text.match(/prefix\s*=\s*(['"])(\/api[^'"]*)\1/);
            const requestBase = defaultPrefix ? defaultPrefix[2] : null;

            for (const match of text.matchAll(PATH_LITERAL)) {
                if (isCommentLine(text, match.index) || isTrailingComment(text, match.index)) continue;
                if (isDeclaration(text, match.index)) continue;
                add(resolveConstants(match[2]), file);
            }

            for (const match of text.matchAll(TEMPLATE_LITERAL)) {
                if (!match[1].includes('${')) continue;
                if (isCommentLine(text, match.index) || isTrailingComment(text, match.index)) continue;
                const resolved = resolveConstants(match[1]);
                // 仍有未知插值（例如 `${origin}${backendAPI}/...`）时无法静态还原；
                // 但保留 {p} 通配也没意义（会变成 {p}{p}/...），直接跳过
                if (resolved.includes('${') && !resolved.startsWith('${backendAPI}') && !resolved.startsWith('${config.backendAPI}')) continue;
                add(resolved, file);
            }

            if (requestBase) {
                for (const match of text.matchAll(REQUEST_CALL)) {
                    if (isCommentLine(text, match.index) || isTrailingComment(text, match.index)) continue;
                    const prefix = match[4] || requestBase;
                    const relative = match[2].startsWith('/') ? match[2] : `/${match[2]}`;
                    add(prefix.replace(/\/$/, '') + relative, file);
                }
            }
        }
    }
    return calls;
}

// ---------------------------------------------------------------------------
// 4) 比对
// ---------------------------------------------------------------------------

function main() {
    const spec = loadOpenapi();
    const backend = new Map(); // normalized -> original path
    for (const raw of Object.keys(spec.paths || {})) {
        backend.set(normalizePath(raw), raw);
    }

    const frontend = scanFrontend();

    const missing = [];
    for (const [callPath, files] of frontend) {
        let found = false;
        for (const backendPath of backend.keys()) {
            if (matchesFrontend(callPath, backendPath)) {
                found = true;
                break;
            }
        }
        if (found) continue;
        if (FRONTEND_ALLOW.has(callPath)) continue;
        if (FRONTEND_ALLOW_PREFIXES.some(([prefix]) => callPath === prefix || callPath.startsWith(`${prefix}/`))) {
            continue;
        }
        missing.push({ callPath, files: [...files] });
    }

    const unused = [];
    for (const [backendPath, raw] of backend) {
        if (UNUSED_ALLOW.has(backendPath)) continue;
        let used = false;
        for (const callPath of frontend.keys()) {
            if (matchesFrontend(callPath, backendPath)) {
                used = true;
                break;
            }
        }
        if (!used) unused.push(raw);
    }

    if (VERBOSE) {
        for (const [p, raw] of backend) console.log(`  backend ${p}  <= ${raw}`);
        for (const p of frontend.keys()) console.log(`  frontend ${p}`);
    }

    if (unused.length) {
        console.warn(`[api-check] 后端有、前端未调用（${unused.length} 条，warning）：`);
        for (const p of unused.sort()) console.warn(`  - ${p}`);
        console.warn('            确实不需要前端调用时，请加入脚本顶部 UNUSED_ALLOW 并写原因。');
    }

    if (missing.length) {
        console.error(`[api-check] 前端调用、后端不存在（${missing.length} 条，error）：`);
        for (const { callPath, files } of missing.sort((a, b) => a.callPath.localeCompare(b.callPath))) {
            console.error(`  - ${callPath}   (${files.join(', ')})`);
        }
        console.error(`\n[api-check] 失败：后端 ${backend.size} 条路径，前端 ${frontend.size} 条调用。`);
        process.exit(1);
    }

    console.log(
        `[api-check] 通过：后端 ${backend.size} 条路径，前端 ${frontend.size} 条调用，`
        + `${unused.length} 条后端路径未被前端使用（warning）。`,
    );
}

main();
