// i18n 运行时（AIHUB 自建，CVAT 上游没有 i18n 可移植）
//
// 设计要点（详见 docs/i18n-plan.md §3.2 / §4.2）：
//   1. key 直接用**英文原文**：`t('Delete the task?')`，中文放 locales/zh.json，
//      英文靠「找不到译文时回落 key 本身」，因此 en.json 可以为空。
//      好处是与 cvat-src 同名文件逐行 diff 时，改造只是多包一层 t()。
//   2. keySeparator 必须是 false：英文原文句末带 "." 太常见，绝不能当层级分隔。
//      nsSeparator 也关掉：原文里的 ":" 同样常见，将来拆命名空间用 t(key, { ns })。
//   3. 默认语言固定中文（决策 §10），只从 localStorage 取，不做浏览器语言嗅探。
//   4. 语言变化时同步 dayjs locale 与 <html lang>；antd locale 由 I18nProvider 负责。

import i18n, { TFunction } from 'i18next';
import { initReactI18next } from 'react-i18next';

import { setTranslator as setCoreTranslator } from 'aihub-core/src/i18n';
import { applyDayjsLocale } from 'utils/dayjs-wrapper';
import en from './locales/en.json';
import zh from './locales/zh.json';

export { dayjsLocaleOf } from 'utils/dayjs-wrapper';
// 门禁锚点（见 mark-key.ts）。reducers / enums 请直接从 'i18n/mark-key' 引入，
// 避免把 i18n 运行时初始化拖进纯逻辑模块。
export { markKey } from './mark-key';

export const SUPPORTED_LANGUAGES = ['zh', 'en'] as const;
export type Language = (typeof SUPPORTED_LANGUAGES)[number];

/** localStorage 键：主站与 /admin 共用，切换后互相生效。 */
export const LANGUAGE_STORAGE_KEY = 'aihub-language';
export const DEFAULT_LANGUAGE: Language = 'zh';

/** 把任意来源的语言值收敛到受支持的两个之一（'zh-CN' / 'en-US' 都认）。 */
export function normalizeLanguage(raw: string | null | undefined): Language {
    return (raw || '').toLowerCase().startsWith('en') ? 'en' : DEFAULT_LANGUAGE;
}

/** 当前语言。读 localStorage 而不是 i18n.language，避免初始化前的时序问题。 */
export function getLanguage(): Language {
    try {
        return normalizeLanguage(window.localStorage.getItem(LANGUAGE_STORAGE_KEY));
    } catch {
        // 隐私模式下 localStorage 可能抛异常
        return DEFAULT_LANGUAGE;
    }
}

function syncDocumentLanguage(language: string): void {
    const lang = normalizeLanguage(language);
    applyDayjsLocale(lang);
    document.documentElement.setAttribute('lang', lang === 'en' ? 'en' : 'zh-CN');
}

const isDev = Boolean((import.meta as any).env?.DEV);

i18n.use(initReactI18next).init({
    resources: {
        zh: { translation: zh },
        en: { translation: en },
    },
    lng: getLanguage(),
    // 关键：fallback 必须是 'en'，不能是 'zh'。
    // 因为 key 就是英文原文，en.json 基本为空 —— 若 fallback 指向 zh，
    // 英文界面下 t('Projects') 会回落到中文译文「项目」，整个英文界面变回中文。
    // 指向 en 时，en 里查不到就返回 key 本身（即英文原文），正是我们要的结果。
    fallbackLng: 'en',
    supportedLngs: [...SUPPORTED_LANGUAGES],
    // 不把 zh-CN 之类自动展开成 zh（见 normalizeLanguage，入参已收敛）
    nonExplicitSupportedLngs: false,
    keySeparator: false,
    nsSeparator: false,
    interpolation: {
        // React 自己会转义，i18next 不要再转一遍（否则 {{name}} 里的引号会变实体）
        escapeValue: false,
    },
    returnEmptyString: false,
    returnNull: false,
    // 开发期只对「中文界面缺译文」告警：英文界面查不到 key 属于正常回落（返回英文原文），
    // 每条都报会把控制台刷满，看不出真正的问题。
    missingKeyHandler: isDev ?
        (lngs: readonly string[], _ns: string, key: string): void => {
            if (normalizeLanguage(lngs[0]) !== 'zh') return;
            // eslint-disable-next-line no-console
            // i18n-ignore 开发期控制台告警，面向开发者不面向用户（i18n-plan §2）
            console.warn(`[i18n] 缺少译文: "${key}" (${lngs.join(', ')})`);
        } : undefined,
});

i18n.on('languageChanged', syncDocumentLanguage);

// aihub-core（移植自 cvat-core）内部文案走同一个翻译函数。
// 与 aihub-canvas 的注入点（cvat-canvas-wrapper.ts）分开，是因为 core 在
// 面板/弹窗等模块加载时就要用到，不能等到画布组件挂载。
setCoreTranslator((key: string, options?: Record<string, unknown>) => i18n.t(key, options));

// 首屏同步一次，保证 <html lang> 与 dayjs 在首次渲染前就正确
syncDocumentLanguage(i18n.language);

/**
 * 非组件代码（action / reducer / utils / 弹窗工具函数）用的翻译函数。
 * 组件内请用 useTranslation：那样才会在切语言时重渲染。
 */
export function t(key: string, options?: Record<string, any>): string {
    // i18next 的返回类型在传 options 时是 string | object 的联合（returnObjects 场景），
    // 本项目的 key 全是短句，这里收窄成 string。
    return i18n.t(key, options) as string;
}

/**
 * 与 `t()` 等价的函数引用，类型就是 i18next 的 TFunction。
 *
 * 用途：把翻译函数**当参数传**给工厂（如快捷键注册的 ComponentShortcutsFactory）。
 * 类组件没有 useTranslation，只能拿 i18n 实例上的 t；直接传 `i18n.t` 会因为
 * i18next 的 ParseInterpolationValues 重载而类型不兼容，这里统一收窄一次。
 */
export const translate: TFunction = i18n.t as unknown as TFunction;

/**
 * 切换语言。只写 localStorage + 触发 i18n；
 * antd / dayjs / <html lang> 由订阅方（I18nProvider）与 languageChanged 监听同步。
 */
export function setLanguage(language: Language): void {
    try {
        window.localStorage.setItem(LANGUAGE_STORAGE_KEY, language);
    } catch {
        // 存不下也不影响当前会话
    }
    if (normalizeLanguage(i18n.language) !== language) {
        // changeLanguage 是异步的，但资源已静态打包，实际同步完成
        void i18n.changeLanguage(language);
    }
}

// 跨标签页语言同步。
//
// storage 事件只在**其它**标签页写 localStorage 时触发（写入者自己收不到），
// 所以这里只改 i18n 实例、不回写 localStorage —— 回写会引发两个标签页互相触发。
// /admin 与主站共用同一个键、同一份 i18n 实例初始化，因此两边都会执行这段。
if (typeof window !== 'undefined') {
    window.addEventListener('storage', (event: StorageEvent) => {
        if (event.key !== LANGUAGE_STORAGE_KEY) return;
        const next = normalizeLanguage(event.newValue);
        if (normalizeLanguage(i18n.language) !== next) {
            void i18n.changeLanguage(next);
        }
    });
}

export default i18n;
