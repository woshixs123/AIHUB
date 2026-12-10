/**
 * 校验 `ui/packages/aihub-core/src/error-format.ts` 的 stringifyDetail：
 * FastAPI 的校验错误体（detail 是对象数组）以及 DRF 的几种形态都要转成可读文本，
 * 任何形态都不能出现 "[object Object]"。
 *
 * 用法：node scripts/check-error-format.mjs
 */
import { build } from 'esbuild';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SOURCE = path.join(ROOT, 'ui/packages/aihub-core/src/error-format.ts');

const dir = mkdtempSync(path.join(tmpdir(), 'aihub-error-format-'));
const outfile = path.join(dir, 'error-format.mjs');
try {
    await build({ entryPoints: [SOURCE], bundle: true, format: 'esm', outfile, logLevel: 'silent' });
    const { stringifyDetail } = await import(pathToFileURL(outfile).href);

    const cases = [
        {
            name: 'FastAPI 422（对象数组）',
            input: {
                detail: [
                    { type: 'missing', loc: ['body', 'username'], msg: 'Field required', input: {} },
                    { type: 'missing', loc: ['body', 'password'], msg: 'Field required', input: {} },
                ],
            },
            expected: 'username: Field required; password: Field required',
        },
        {
            name: 'FastAPI 422（单条，loc 带数组下标）',
            input: { detail: [{ type: 'int_parsing', loc: ['body', 'items', 0], msg: 'Input should be a valid integer' }] },
            expected: 'items.0: Input should be a valid integer',
        },
        {
            name: 'DRF detail 字符串',
            input: { detail: '用户名或密码错误' },
            expected: '用户名或密码错误',
        },
        {
            name: 'DRF detail 字符串数组',
            input: { detail: ['第一条', '第二条'] },
            expected: '第一条; 第二条',
        },
        {
            name: 'detail 是对象',
            input: { detail: { code: 'invalid', hint: 'check it' } },
            expected: 'code: invalid; hint: check it',
        },
        {
            name: '字段映射（DRF）',
            input: { email: ['Enter a valid email address.'], username: ['This field is required.'] },
            expected: 'email: Enter a valid email address.; username: This field is required.',
        },
        {
            name: 'null / 数字',
            input: { detail: null, code: 42 },
            expected: 'code: 42',
        },
    ];

    let failed = 0;
    for (const item of cases) {
        const value = 'detail' in item.input && Object.keys(item.input).length === 1
            ? item.input.detail
            : item.input;
        const actual = stringifyDetail(value);
        const ok = actual === item.expected;
        if (!ok) failed += 1;
        console.log(`${ok ? 'ok  ' : 'FAIL'} ${item.name}: ${JSON.stringify(actual)}`);
        if (/\[object Object\]/.test(actual)) {
            failed += 1;
            console.log(`     ↑ 出现了 [object Object]`);
        }
    }

    if (failed) {
        console.error(`[error-format] 失败 ${failed} 项`);
        process.exitCode = 1;
    } else {
        console.log(`[error-format] 通过（${cases.length} 项）`);
    }
} finally {
    rmSync(dir, { recursive: true, force: true });
}
