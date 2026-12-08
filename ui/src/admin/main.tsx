// 管理后台入口（独立 HTML：admin.html）。
//
// 移植自 fastapi/full-stack-fastapi-template 的 frontend/src/main.tsx：
// 同样只做「ThemeProvider + Toaster + 路由」三件事。差异只有两处（都是兼容适配）：
//   1. 上游用 TanStack Router + react-query；本项目的路由/数据层保持与主站一致的
//      hash 导航 + fetch（后台只有五个页签，不值得为此引入两个运行时）。
//   2. 上游在 handleApiError 里跳 /login；本项目的登录态由主站维护，
//      401 时提示回主站登录，不在这里重复登录流程。

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import { ThemeProvider } from '@admin/components/theme-provider';
import { Toaster } from '@admin/components/ui/sonner';

import AdminApp from './app';
import './index.css';

createRoot(document.getElementById('root') as HTMLElement).render(
    <StrictMode>
        <ThemeProvider defaultTheme='system' storageKey='aihub-admin-theme'>
            <AdminApp />
            <Toaster richColors closeButton />
        </ThemeProvider>
    </StrictMode>,
);
