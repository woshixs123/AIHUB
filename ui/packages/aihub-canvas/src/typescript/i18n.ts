// canvas 包的 i18n 桥（本项目新增）
//
// 为什么不让 aihub-canvas 直接 import 应用的 i18n：
// 该包是从 cvat-canvas 移植的独立库（自带 tsconfig，不含 ui/src 的路径别名），
// 直接依赖应用层会把它变成"只能在这个宿主里编译"的包。
// 因此由宿主（ui/src/cvat-canvas-wrapper.ts）注入翻译函数，包内只调用本地 t()。
//
// 上游 cvat-canvas 没有 i18n（文案硬编码英文），key 一律取上游同文件英文原文。

export type Translator = (key: string, options?: Record<string, unknown>) => string;

let translator: Translator = (key: string): string => key;

/** 由宿主注入：通常是 (key, opts) => i18n.t(key, opts) */
export function setTranslator(fn: Translator): void {
    translator = fn;
}

export function t(key: string, options?: Record<string, unknown>): string {
    return translator(key, options);
}
