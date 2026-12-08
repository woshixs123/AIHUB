// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

/* eslint-disable @typescript-eslint/no-implied-eval */
/* eslint-disable no-new-func */

// 只声明用到的字段。不整体引入 vite/client 的类型：它把 `*.svg` 声明成 string，
// 而本项目的 svg 经 dev/svg-component 转成 React 组件，引入后会把图标类型改坏。
declare global {
    interface ImportMeta {
        readonly env: { readonly DEV: boolean };
    }
}

export function isDev(): boolean {
    // webpack 时代用 process.env.NODE_ENV（Dotenv/DefinePlugin 注入），
    // Vite 对应 import.meta.env.DEV，构建时静态替换
    return import.meta.env.DEV;
}
