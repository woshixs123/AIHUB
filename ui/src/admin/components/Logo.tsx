// 移植自上游 frontend/src/components/Common/Logo.tsx。
//
// 兼容适配（只有一处）：上游从打包静态资源里 import 四个 svg（亮/暗 × 全称/图标），
// 本项目的 logo 是「运行时可由管理后台替换」的（对应 CVAT 的 LOGO_FILENAME + about.logo_url），
// 因此改为读 /api/server/about 拿 logo_url；折叠态没有单独的图标文件，用站点 favicon 顶替。
// 尺寸类名、responsive 结构、group-data-[collapsible=icon] 的显隐规则与上游逐字一致。

import { useEffect, useState } from 'react';

import { cn } from '@admin/lib/utils';

interface AboutInfo {
    name: string;
    logo_url: string;
}

interface LogoProps {
    variant?: 'full' | 'icon' | 'responsive';
    className?: string;
    asLink?: boolean;
}

const aboutCache: { promise?: Promise<AboutInfo>; value?: AboutInfo } = {};

function loadAbout(): Promise<AboutInfo> {
    if (aboutCache.value) {
        return Promise.resolve(aboutCache.value);
    }
    if (!aboutCache.promise) {
        aboutCache.promise = fetch('/api/server/about')
            .then((response) => (response.ok ? response.json() : null))
            .then((data) => {
                aboutCache.value = {
                    name: data?.name || 'Artificial Intelligence Hub',
                    logo_url: data?.logo_url || '/static/logo.svg',
                };
                return aboutCache.value as AboutInfo;
            })
            .catch(() => {
                aboutCache.value = { name: 'Artificial Intelligence Hub', logo_url: '/static/logo.svg' };
                return aboutCache.value as AboutInfo;
            });
    }
    return aboutCache.promise;
}

export function Logo({ variant = 'full', className, asLink = true }: LogoProps) {
    const [about, setAbout] = useState<AboutInfo | null>(aboutCache.value || null);

    useEffect(() => {
        let alive = true;
        loadAbout().then((value) => {
            if (alive) setAbout(value);
        });
        return () => {
            alive = false;
        };
    }, []);

    const logoUrl = about?.logo_url || '/static/logo.svg';
    const iconUrl = '/api/server/favicon';

    const content = variant === 'responsive' ? (
        <>
            <img
                src={logoUrl}
                alt={about?.name || 'AIHUB'}
                className={cn('h-6 w-auto group-data-[collapsible=icon]:hidden', className)}
            />
            <img
                src={iconUrl}
                alt={about?.name || 'AIHUB'}
                className={cn('size-5 hidden group-data-[collapsible=icon]:block', className)}
            />
        </>
    ) : (
        <img
            src={variant === 'full' ? logoUrl : iconUrl}
            alt={about?.name || 'AIHUB'}
            className={cn(variant === 'full' ? 'h-6 w-auto' : 'size-5', className)}
        />
    );

    if (!asLink) {
        return content;
    }

    // 上游是 <Link to="/">；这里是独立页面，回主站首页用普通锚点
    return <a href='/'>{content}</a>;
}

export default Logo;
