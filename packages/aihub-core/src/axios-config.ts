// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// AIHUB 适配：认证由 CVAT 的 session/cookie + CSRF 改为 JWT Bearer。

import Axios from 'axios';
import axiosRetry from 'axios-retry';

const TOKEN_STORAGE_KEY = 'aihub_token';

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

// 请求拦截器：附加 JWT Bearer 令牌
Axios.interceptors.request.use((requestConfig) => {
    const token = getToken();
    if (token) {
        requestConfig.headers.Authorization = `Bearer ${token}`;
    }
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
