// aihub-core 的 i18n 桥（本项目新增）
//
// 为什么不让 aihub-core 直接 import 应用的 i18n（与 aihub-canvas 同一套理由）：
// 该包是从 cvat-core 移植的独立库，自带 tsconfig、不含 ui/src 的路径别名，
// 直接依赖应用层会让它变成"只能在这个宿主里编译"的包。
// 因此由宿主注入翻译函数，包内只调用本地 t()。
//
// 上游 cvat-core 没有 i18n（文案硬编码英文），key 一律取上游同文件英文原文。
// 注入点在 ui/src/i18n/index.ts（i18next 初始化之后）。

export type Translator = (key: string, options?: Record<string, unknown>) => string;

let translator: Translator = (key: string): string => key;

/** 由宿主注入：通常是 (key, opts) => i18n.t(key, opts) */
export function setTranslator(fn: Translator): void {
    translator = fn;
}

export function t(key: string, options?: Record<string, unknown>): string {
    return translator(key, options);
}
