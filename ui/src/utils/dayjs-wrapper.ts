// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import dayjs from 'dayjs';

import 'dayjs/locale/en';
import 'dayjs/locale/zh-cn';
import advancedFormat from 'dayjs/plugin/advancedFormat';
import customParseFormat from 'dayjs/plugin/customParseFormat';
import localeData from 'dayjs/plugin/localeData';
import relativeTime from 'dayjs/plugin/relativeTime';
import weekday from 'dayjs/plugin/weekday';
import weekOfYear from 'dayjs/plugin/weekOfYear';
import weekYear from 'dayjs/plugin/weekYear';
import duration from 'dayjs/plugin/duration';
import utc from 'dayjs/plugin/utc';

/**
 * i18n 语言（zh | en）→ dayjs locale 名（zh-cn | en）。
 * dayjs 的 locale 是全局单例，切换语言时必须显式改，否则相对时间/月份名不会变。
 */
export function dayjsLocaleOf(language: string): string {
    return (language || '').toLowerCase().startsWith('en') ? 'en' : 'zh-cn';
}

export function applyDayjsLocale(language: string): void {
    dayjs.locale(dayjsLocaleOf(language));
}

// 默认中文与 i18n 的 DEFAULT_LANGUAGE 保持一致；初始化后由 i18n 事件覆盖
dayjs.locale('zh-cn');

dayjs.extend(customParseFormat);
dayjs.extend(advancedFormat);
dayjs.extend(relativeTime);
dayjs.extend(weekday);
dayjs.extend(localeData);
dayjs.extend(weekOfYear);
dayjs.extend(weekYear);
dayjs.extend(duration);
dayjs.extend(relativeTime);
dayjs.extend(utc);

export default dayjs;
