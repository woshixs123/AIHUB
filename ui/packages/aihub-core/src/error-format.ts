// 错误响应体 → 可读文本。
//
// 上游 CVAT 的后端是 DRF，错误体只有两种形状：
//   {"detail": "..."}                   或   {"<field>": ["..."]}
// 本项目后端是 FastAPI，还多出：
//   {"detail": [{"type","loc":["body","username"],"msg":"Field required",...}]}
//
// server-proxy 原来的写法是 `data.detail.toString()`。对 `[{...}]` 调 toString 得到
// 的是 "[object Object]"（Array.prototype.toString 会逐个调元素的 toString），
// 于是登录失败时界面上出现「无法登录服务器」+「[object Object]」。
//
// 这个函数对四种形态都给可读文本，绝不再产出 [object Object]：
//   detail 是字符串 / 字符串数组 / 对象数组 / 对象。
const LOCATION_PREFIXES = ['body', 'query', 'path', 'header', 'cookie'];

export function stringifyDetail(value: unknown): string {
    if (value === null || value === undefined) return '';
    if (typeof value === 'string') return value;
    if (typeof value === 'number' || typeof value === 'boolean') return String(value);
    if (Array.isArray(value)) {
        return value.map((item) => stringifyDetail(item)).filter((text) => text.length > 0).join('; ');
    }
    if (typeof value === 'object') {
        const record = value as Record<string, unknown>;
        // FastAPI 的校验错误项：{ loc: ["body","username"], msg: "Field required", type: "missing" }
        if (typeof record.msg === 'string') {
            const location = Array.isArray(record.loc)
                ? record.loc
                    .filter((part) => !LOCATION_PREFIXES.includes(String(part)))
                    .map((part) => String(part))
                    .join('.')
                : '';
            return location ? `${location}: ${record.msg}` : record.msg;
        }
        // 其它对象：按 key: value 展开（DRF 的 {"field": ["msg"]} 也走这里）
        return Object.entries(record)
            .map(([key, item]) => {
                const text = stringifyDetail(item);
                return text ? `${key}: ${text}` : '';
            })
            .filter((text) => text.length > 0)
            .join('; ');
    }
    return String(value);
}
