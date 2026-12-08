// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

export async function toClipboard(text: string): Promise<boolean> {
    const fallback = (): boolean => {
        // eslint-disable-next-line
        window.prompt('浏览器不允许访问剪贴板，请手动复制', text);
        return false;
    };

    if (window.isSecureContext) {
        try {
            await window.navigator.clipboard.writeText(text);
            return true;
        } catch {
            fallback();
            return false;
        }
    } else {
        return fallback();
    }
}
