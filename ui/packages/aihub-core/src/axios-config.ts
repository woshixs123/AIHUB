// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// AIHUB 适配：认证由 CVAT 的 session/cookie + CSRF 改为 JWT Bearer。

import Axios from 'axios';
import axiosRetry from 'axios-retry';

const TOKEN_STORAGE_KEY = 'aihub_token';

// 语言偏好：主站在 ui/src/i18n 里读写 localStorage['aihub-language']，
// aihub-core 是独立包（不反向依赖 ui/src），这里直接读同一个键。
// 后端按 X-Locale 选一份译文（见 server/app/core/i18n.py）。
const LANGUAGE_STORAGE_KEY = 'aihub-language';

function currentLocale(): string {
    if (typeof localStorage === 'undefined') {
        return 'zh';
    }
    return localStorage.getItem(LANGUAGE_STORAGE_KEY) === 'en' ? 'en' : 'zh';
}

export function getToken(): string | null {
    if (typeof localStorage === 'undefined') {
        return null;
    }
    return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setToken(token: string): void {
    if (typeof localStorage === 'undefined') {
        return;
    }
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
}

export function removeToken(): void {
    if (typeof localStorage === 'undefined') {
        return;
    }
    localStorage.removeItem(TOKEN_STORAGE_KEY);
}

Axios.defaults.withCredentials = false;

// 请求拦截器：附加 JWT Bearer 令牌 + 当前语言
Axios.interceptors.request.use((requestConfig) => {
    const token = getToken();
    if (token) {
        requestConfig.headers.Authorization = `Bearer ${token}`;
    }
    // 后端用它决定错误消息与邮件用哪种语言；不依赖浏览器的 Accept-Language，
    // 因为站内语言选择是 localStorage 偏好，而浏览器会自动发系统语言覆盖它。
    requestConfig.headers['X-Locale'] = currentLocale();
    return requestConfig;
});

axiosRetry(Axios, {
    retryCondition: (error) => error.response && error.response.status === Axios.HttpStatusCode.TooManyRequests,
    retryDelay: (retryCount, error) => {
        const retryAfterValue = error.response.headers['retry-after'];

        // Retry-After is allowed to be a decimal integer as well as a date.
        // We're probably not going to use the latter option, though, so don't bother parsing it.
        if (!retryAfterValue || !/^\d+$/.test(retryAfterValue)) {
            return axiosRetry.exponentialDelay(retryCount, error);
        }

        return parseInt(retryAfterValue, 10) * 1000;
    },
});
