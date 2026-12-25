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
