#!/usr/bin/env node
/**
 * i18n 门禁（P0 起挂在 `npm run build` 的 prebuild 上）。
 *
 * 为什么要这个脚本而不是 ESLint：
 *   本项目没有 ESLint 配置（无 .eslintrc / eslint.config），引入整套 lint 工具链
 *   对当前收益有限；把"缺译文 / 中文残留"做成独立检查，能直接卡住构建，成本更低。
 *   将来若补 ESLint，可把 CJK 检查迁回 no-restricted-syntax，本脚本保留其余三项。
 *
 * 检查项：
 *   1. keys         源码里 t('...') 用到的 key，zh.json 必须全部覆盖
 *   2. untranslated zh.json 的值不能等于 key（英文原文），不含中文的译文需核对
 *   3. interp       key 与译文里的 {{变量}} 集合必须一致（漏变量会导致运行时显示 {{name}}）
 *   4. cjk          全站源码不得出现中文字面量（注释除外；数据常量用 `i18n-ignore` 标注豁免）
 *
 * 用法：
 *   node scripts/i18n-check.mjs            # 全量检查
 *   node scripts/i18n-check.mjs --lenient  # 缺 key 只 warn，不阻断（迁移期可用）
 *
 * 豁免写法：在目标行或它上一行写 `i18n-ignore`（例如子系统名这类"数据而非文案"的常量）。
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const UI = path.join(ROOT, 'ui');
const SRC_DIRS = [path.join(UI, 'src'), path.join(UI, 'packages')];
const ZH_PATH = path.join(UI, 'src/i18n/locales/zh.json');
const EN_PATH = path.join(UI, 'src/i18n/locales/en.json');

const LENIENT = process.argv.includes('--lenient');
/**
 * 运行时动态翻译的 key：`t(item.name)` 这类把变量当 key 的写法，静态扫描看不到。
 * 在这里显式登记，否则每次构建都会报"未被使用"（且真的缺译文时也发现不了）。
 * 目前只有快捷键列表：keyMap 里存英文原文，渲染时 t(item.name) 现翻。
 */
const DYNAMIC_KEYS = [
    'Show shortcuts',
    'Open/hide the list of available shortcuts',
    'Show settings',
    'Open/hide settings dialog',
    // 对象形状/类型名：object-item.tsx 里 i18n.t(shapeType.toUpperCase())，
    // 枚举值是小写（'rectangle'），大写形式只存在于运行时
    'RECTANGLE',
    'POLYGON',
    'POLYLINE',
    'POINTS',
    'ELLIPSE',
    'CUBOID',
    'SKELETON',
    'MASK',
    'SHAPE',
    'TRACK',
    'TAG',
    // aihub-canvas 的合并提示：canvasView.ts 里是 t(n > 1 ? 'polygons' : 'polygon')，
    // 第一个参数是三元表达式而非字面量，静态扫不到（该包不依赖 ui，用不了 markKey）
    'polygon',
    'polygons',
    // 后台「上次运行」的结构化 detail：后端下发 detail_key，overview.tsx 里 t(state.detail_key)。
    // key 名不是字面量，只能在这里登记（阶段 7）。
    'admin.request_cleanup_detail',
    // 模型卡片的类型标签：deployed-model-item.tsx 里 t(model.displayKind)，
    // 值来自 aihub-core 的 MLModel.displayKind（运行时才知道）
    'detector',
    'interactor',
    'classifier',
    'segmenter',
    'tracker',
    'reid',
];
/**
 * 动态 key 里带插值的：静态扫描拿不到调用点，也就提取不到 {{var}}，
 * 这里显式声明，避免 interp 检查把译文里的变量误判成「多出变量」。
 */
const DYNAMIC_KEYS_VARS = {
    'admin.request_cleanup_detail': ['count'],
};
const CJK = /[\u4e00-\u9fff]/;
// 只豁免已核对的格式串，译文变化后仍需重新检查。
const NON_CJK_FORMATS = new Map([
    ['(IDs: {{ids}}).', '（ID：{{ids}}）。'],
    ['{{address}} → {{host}}:{{port}} ({{security}})', '{{address}} → {{host}}:{{port}}（{{security}}）'],
    ['the {{type}} #{{id}}', '{{type}} #{{id}}'],
]);
/** 调用点：t('...') / i18n.t('...')；前面不能是标识符字符或点（排除 foo.t(...) 与 format(...)） */
const T_CALL = /(?:(?<![\w.])i18n\.t|(?<![\w.])t)\(\s*(['"])((?:\\.|(?!\1)[^\\])*?)\1/g;
/** <Trans i18nKey='...'> 也是 key 的来源，不采集会让这些 key 悄悄腐烂 */
const TRANS_KEY = /i18nKey=(['"])((?:\\.|(?!\1)[^\\])*?)\1/g;
/**
 * `markKey('...')`：显式声明"这个字面量会在别处被 t(变量) 当 key 用"。
 *
 * 这是对"动态 key 盲区"的补丁：`t(COUNT_LABELS[key])` 的参数是变量，
 * 上面的 T_CALL 只认字面量，于是这些 key 既不会校验译文、也不会报死词条。
 * 把 map 的值写成 markKey('Users') 后，门禁就能把它们当作真实引用校验，
 * 而翻译仍然发生在渲染时的 t()（模块级求值会导致切语言不刷新）。
 */
const MARK_KEY = /markKey\(\s*(['"])((?:\\.|(?!\1)[^\\])*?)\1\s*\)/g;
const INTERP = /\{\{\s*([\w.]+)\s*\}\}/g;

const errors = [];
const warnings = [];

function walk(dir, out = []) {
    if (!fs.existsSync(dir)) return out;
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        if (entry.name === 'node_modules' || entry.name === 'dist' || entry.name.startsWith('.')) continue;
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) walk(full, out);
        else if (/\.(ts|tsx)$/.test(entry.name)) out.push(full);
    }
    return out;
}

function rel(file) {
    return path.relative(ROOT, file).replace(/\\/g, '/');
}

function stripComment(line) {
    const trimmed = line.trim();
    if (trimmed.startsWith('//') || trimmed.startsWith('*') || trimmed.startsWith('/*') || trimmed.startsWith('{/*')) {
        return '';
    }
    // 行尾 // 注释（粗略：不处理字符串内的 //）
    const idx = line.indexOf('//');
    return idx >= 0 ? line.slice(0, idx) : line;
}

/**
 * 整文件去注释：把注释替换成空格（保留换行，CJK 检查还要按行号报告）。
 * 必须整文件处理而不是逐行：`i18n.t(\n    'key',` 这种跨行调用逐行扫会漏掉。
 * 手动做引号状态机，避免把字符串里的 `//`（如 URL）当注释切掉。
 */
function stripCommentsAll(content) {
    const out = content.split('');
    let i = 0;
    let quote = null;
    while (i < content.length) {
        const c = content[i];
        const next = content[i + 1];
        if (quote) {
            if (c === '\\') { i += 2; continue; }
            if (c === quote) quote = null;
            i += 1;
            continue;
        }
        if (c === '/' && next === '/') {
            while (i < content.length && content[i] !== '\n') { out[i] = ' '; i += 1; }
            continue;
        }
        if (c === '/' && next === '*') {
            while (i < content.length && !(content[i] === '*' && content[i + 1] === '/')) {
                if (content[i] !== '\n') out[i] = ' ';
                i += 1;
            }
            if (i < content.length) { out[i] = ' '; out[i + 1] = ' '; i += 2; }
            continue;
        }
        if (c === '\'' || c === '"' || c === '`') { quote = c; i += 1; continue; }
        i += 1;
    }
    return out.join('');
}

// ---------------------------------------------------------------------------
// 1) 采集源码中的 key 与插值变量
// ---------------------------------------------------------------------------
const ESCAPES = {
    n: '\n', t: '\t', r: '\r', b: '\b', f: '\f', v: '\v', 0: '\0',
};

/**
 * 把源码里的字符串字面量还原成运行时的值。
 * 必须做：源码写 `'...password.\n'` 与 `'You\'ve ...'`，运行时的 key 分别是
 * 带换行的字符串与 `You've ...`，而 zh.json 里存的是解析后的值 —— 不还原就永远对不上。
 */
function unescapeLiteral(text) {
    let out = '';
    for (let i = 0; i < text.length; i += 1) {
        const c = text[i];
        if (c !== '\\') { out += c; continue; }
        const n = text[i + 1];
        if (n === undefined) { out += c; break; }
        if (n === '\n') { i += 1; continue; } // 行末续行符
        if (n in ESCAPES) { out += ESCAPES[n]; i += 1; continue; }
        if (n === 'u') { out += String.fromCharCode(parseInt(text.slice(i + 2, i + 6), 16)); i += 5; continue; }
        if (n === 'x') { out += String.fromCharCode(parseInt(text.slice(i + 2, i + 4), 16)); i += 3; continue; }
        out += n; i += 1;
    }
    return out;
}

/** @type {Map<string, {file: string, vars: Set<string>}>} */
const usedKeys = new Map();
const files = SRC_DIRS.flatMap((dir) => walk(dir));
const stripped = new Map();
/** 原始文本（含注释）：`i18n-ignore` 标记写在注释里，去注释后就找不到了 */
const rawText = new Map();
/**
 * 源码里出现过的所有字符串字面量。
 * 用途：`t(StatesOrdering.ID_ASCENT)` / `i18n.t(featureDescription)` 这类
 * 「把枚举值/常量当 key 传」的写法静态扫不到调用点，但那个字面量本身还在源码里，
 * 词表里的 key 若命中这里就不是死词条（否则会产生几十条假 warn）。
 */
const literals = new Set();
const LITERAL = /(['"])((?:\\.|(?!\1)[^\\\n])*?)\1/g;

for (const file of files) {
    if (file.includes(`${path.sep}i18n${path.sep}locales${path.sep}`)) continue;
    // 先去注释再匹配：注释里的示例代码（如本仓库 i18n/index.ts 顶部的
    // `t('Delete the task?')`）不能被当成真实引用
    const raw = fs.readFileSync(file, 'utf8');
    rawText.set(file, raw);
    const content = stripCommentsAll(raw);
    stripped.set(file, content);
    for (const match of content.matchAll(LITERAL)) {
        // 与 key 采集一样要合并相邻拼接：config.tsx 的长句是 'a' + 'b' + 'c' 写成的，
        // 不合并就只能看到碎片，整句会被误判成死词条。
        let value = unescapeLiteral(match[2]);
        let pos = match.index + match[0].length;
        for (;;) {
            const more = /^\s*\+\s*(['"])((?:\\.|(?!\1)[^\\\n])*?)\1/.exec(content.slice(pos));
            if (!more) break;
            value += unescapeLiteral(more[2]);
            pos += more[0].length;
            literals.add(value);
        }
        if (value) literals.add(value);
    }
    for (const match of content.matchAll(T_CALL)) {
        let key = unescapeLiteral(match[2]);
        // 相邻字符串拼接：t('a ' + 'b') 要合并成一条 key，否则只校验前半句
        let pos = match.index + match[0].length;
        for (;;) {
            const more = /^\s*\+\s*(['"])((?:\\.|(?!\1)[^\\])*?)\1/.exec(content.slice(pos));
            if (!more) break;
            key += unescapeLiteral(more[2]);
            pos += more[0].length;
        }
        if (!key || key.includes('${')) continue; // 模板串跳过（动态 key 无法静态校验）
        const vars = new Set([...key.matchAll(INTERP)].map((m) => m[1]));
        const prev = usedKeys.get(key);
        if (prev) {
            vars.forEach((v) => prev.vars.add(v));
        } else {
            usedKeys.set(key, { file: rel(file), vars });
        }
    }
    for (const match of content.matchAll(MARK_KEY)) {
        const key = unescapeLiteral(match[2]);
        if (!key || key.includes('${')) continue;
        const vars = new Set([...key.matchAll(INTERP)].map((m) => m[1]));
        const prev = usedKeys.get(key);
        if (prev) {
            vars.forEach((v) => prev.vars.add(v));
        } else {
            usedKeys.set(key, { file: rel(file), vars });
        }
    }
    for (const match of content.matchAll(TRANS_KEY)) {
        const key = unescapeLiteral(match[2]);
        if (!key || !usedKeys.has(key)) {
            usedKeys.set(key, { file: rel(file), vars: new Set() });
        }
    }
}

for (const key of DYNAMIC_KEYS) {
    if (!usedKeys.has(key)) usedKeys.set(key, { file: '(dynamic)', vars: new Set() });
}
for (const [key, vars] of Object.entries(DYNAMIC_KEYS_VARS)) {
    if (!usedKeys.has(key)) usedKeys.set(key, { file: '(dynamic)', vars: new Set() });
    for (const v of vars) usedKeys.get(key).vars.add(v);
}

// ---------------------------------------------------------------------------
// 2) 读词表
// ---------------------------------------------------------------------------
const zh = fs.existsSync(ZH_PATH) ? JSON.parse(fs.readFileSync(ZH_PATH, 'utf8')) : {};
const en = fs.existsSync(EN_PATH) ? JSON.parse(fs.readFileSync(EN_PATH, 'utf8')) : {};

// keys：zh 必须覆盖源码用到的全部 key
for (const [key, meta] of usedKeys) {
    if (!(key in zh)) {
        const msg = `缺少译文: "${key}"  (用于 ${meta.file})`;
        (LENIENT ? warnings : errors).push(msg);
    }
}

// untranslated：检查英文原文和未经确认的无汉字译文
for (const [key, value] of Object.entries(zh)) {
    if (typeof value !== 'string' || value.length === 0) {
        errors.push(`译文为空: "${key}"`);
        continue;
    }
    if (value === key) {
        errors.push(`未翻译（值等于 key）: "${key}"`);
    } else if (!CJK.test(value) && NON_CJK_FORMATS.get(key) !== value) {
        // 允许本来就该是英文的值（品牌名、缩写），但要人工确认过
        warnings.push(`译文不含中文，请确认是否刻意: "${key}" → "${value}"`);
    }
}

// 多余的 key（源码已不再使用）→ warn，保留两个版本后再删
let dynamicLiteralKeys = 0;
for (const key of Object.keys(zh)) {
    if (usedKeys.has(key)) continue;
    // 命中了源码里的字面量：多半是 t(枚举值) / t(常量) 这类动态调用，不算死词条
    if (literals.has(key)) {
        dynamicLiteralKeys += 1;
        continue;
    }
    warnings.push(`未被使用: "${key}"`);
}

// en.json 只允许放"与英文原文不同"的条目，因此必须是源码 key 的子集
for (const key of Object.keys(en)) {
    if (!usedKeys.has(key)) warnings.push(`en.json 里的 key 未被使用: "${key}"`);
}

// ---------------------------------------------------------------------------
// reused：同一条译文被多个 key 共用 → warn
//
// 2026-12-09 全量校对时发现过成片的"错位填充"：某一块 key（如属性编辑器的
// `Values:` / `Number:` / `Text:`，标注操作弹窗的 5 个碎片句）被整段填成第一句译文，
// 界面表现是同一段中文重复多次或语义完全不符。这类错填**不会**触发
// keys / untranslated / interp 任何一项，只能靠"长译文重复"这个信号兜住。
// 阈值取 10 个字符：短词天然会重复（项目 / 任务 / 标签 / 已完成），长句不会。
// ---------------------------------------------------------------------------
const REUSED_MIN_LEN = 10;
/** 上游本身就是单复数 / 同义变体，译文相同是正确行为 */
const REUSED_ALLOW = new Set([
    '最近更新：{{date}}',
    '点击或拖拽文件到此区域',
    '更改活动对象的锁定状态',
    '更改活动对象的遮挡属性',
    '更改活动对象的固定属性',
]);
const byValue = new Map();
for (const [key, value] of Object.entries(zh)) {
    if (typeof value !== 'string') continue;
    const norm = value.trim();
    if (norm.length < REUSED_MIN_LEN) continue;
    if (!byValue.has(norm)) byValue.set(norm, []);
    byValue.get(norm).push(key);
}
for (const [value, keys] of byValue) {
    if (keys.length < 2 || REUSED_ALLOW.has(value)) continue;
    warnings.push(`同一译文被 ${keys.length} 个 key 共用，请核对是否错填: ${keys.map((k) => `"${k}"`).join(' / ')} → "${value}"`);
}

// interp：key 与译文变量集合一致
for (const [key, meta] of usedKeys) {
    const value = zh[key];
    if (typeof value !== 'string') continue;
    const valueVars = new Set([...value.matchAll(INTERP)].map((m) => m[1]));
    for (const v of meta.vars) {
        if (!valueVars.has(v)) {
            errors.push(`译文缺少变量 {{${v}}}: "${key}" → "${value}"`);
        }
    }
    for (const v of valueVars) {
        if (!meta.vars.has(v)) {
            errors.push(`译文多出变量 {{${v}}}: "${key}" → "${value}"`);
        }
    }
}

// ---------------------------------------------------------------------------
// 3) CJK 残留（P7 起全量扫描；用 `i18n-ignore` 标注豁免"数据而非文案"的行）
// ---------------------------------------------------------------------------
const IGNORE_MARK = /i18n-ignore/;

for (const file of files) {
    if (file.includes(`${path.sep}i18n${path.sep}locales${path.sep}`)) continue;
    const content = stripped.get(file);
    const lines = content.split('\n');
    // 豁免标记在注释里，必须回原始文本找（去注释后的 content 里标记已被抹掉）
    const rawLines = (rawText.get(file) || '').split('\n');
    lines.forEach((line, index) => {
        if (!line || !CJK.test(line)) return;
        // 语言菜单项固定用母语写法，刻意保留（header 子菜单与登录页都是这样）
        if (/['"]中文['"]/.test(line) || /^["'{}\s]*中文["'}\s]*$/.test(line.trim())) return;
        // 显式豁免：本行或上一行有 i18n-ignore（上一行是为了容纳较长的豁免说明注释）
        if (
            IGNORE_MARK.test(rawLines[index] || '') ||
            IGNORE_MARK.test(rawLines[index - 1] || '')
        ) return;
        errors.push(`${rel(file)}:${index + 1} 仍有中文字面量 → ${line.trim().slice(0, 80)}`);
    });
}

// ---------------------------------------------------------------------------
// 4) 报告
// ---------------------------------------------------------------------------
console.log(`[i18n] 扫描 ${files.length} 个文件，源码引用 ${usedKeys.size} 个 key，`);
console.log(`        zh.json ${Object.keys(zh).length} 条，en.json ${Object.keys(en).length} 条，`);
console.log(`        其中 ${dynamicLiteralKeys} 条靠「字面量 + 动态 t()」使用（静态扫描看不到调用点）。`);

for (const warning of warnings) console.warn(`[warn] ${warning}`);
for (const error of errors) console.error(`[error] ${error}`);

if (errors.length > 0) {
    console.error(`\n[i18n] 失败：${errors.length} 个错误，${warnings.length} 个警告。`);
    process.exit(1);
}
console.log(`\n[i18n] 通过（${warnings.length} 个警告）。`);
