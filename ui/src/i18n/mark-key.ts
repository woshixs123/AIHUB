// 「这是翻译 key」的显式标记。
//
// 为什么需要它：
//   门禁 scripts/i18n-check.mjs 只能静态看到 `t('...')` 这种字面量调用。
//   但项目里有大量「把枚举值 / 映射表的值当 key」的写法：
//       const COUNT_LABELS = { users: 'Users' };   ...   t(COUNT_LABELS[key])
//   `t(变量)` 的参数在编译期不可知，门禁既不会校验 zh.json 有没有这些 key，
//   也不会报「未被使用」—— 于是词条缺了也照样构建通过（"Users/Datasets 一直是英文"
//   就是这么漏的）。markKey 只是给门禁一个可识别的锚点。
//
// 设计约束：
//   1. **运行时是空函数**：原样返回入参，不翻译、不加后缀。翻译仍然发生在
//      渲染时的 t()（否则就退回"模块级求值、切语言不刷新"的老问题）。
//   2. 泛型保住字面量类型：`markKey('Standard')` 的返回类型是 `'Standard'` 而不是
//      `string`，把枚举改成 const object 时类型不会退化。
//   3. 单独成文件、**不 import i18next**：reducers / enums 这类纯逻辑模块要用到它，
//      但它们不应该因此被拖进 i18n 运行时初始化（会引入循环依赖的风险）。
export function markKey<T extends string>(key: T): T {
    return key;
}
