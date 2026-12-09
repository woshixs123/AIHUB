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

import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

import { applyDayjsLocale } from 'utils/dayjs-wrapper';
import en from './locales/en.json';
import zh from './locales/zh.json';

export { dayjsLocaleOf } from 'utils/dayjs-wrapper';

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
            console.warn(`[i18n] 缺少译文: "${key}" (${lngs.join(', ')})`);
        } : undefined,
});

i18n.on('languageChanged', syncDocumentLanguage);

// 首屏同步一次，保证 <html lang> 与 dayjs 在首次渲染前就正确
syncDocumentLanguage(i18n.language);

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

export default i18n;
