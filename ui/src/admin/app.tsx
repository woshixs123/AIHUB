// 管理后台外壳。
//
// 结构逐字对齐上游 frontend/src/routes/_layout.tsx：
//   <SidebarProvider>
//     <AppSidebar />
//     <SidebarInset>
//       <header class="sticky top-0 z-10 flex h-16 shrink-0 items-center gap-2 border-b bg-background px-4">
//       <main class="flex-1 p-6 md:p-8"><div class="mx-auto max-w-7xl">…</div></main>
//       <Footer />
//     </SidebarInset>
//   </SidebarProvider>
//
// 兼容适配：上游用 beforeLoad 做登录重定向、用 <Outlet/> 渲染子路由；
// 这里是独立单页（五个 hash 页签），用 active state 选择页面，其余布局不变。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰（CVAT 的后台是 Django admin）。

import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Footer } from '@admin/components/Footer';
import AppSidebar, { adminItems } from '@admin/components/Sidebar/AppSidebar';
import { Button } from '@admin/components/ui/button';
import { Separator } from '@admin/components/ui/separator';
import { SidebarInset, SidebarProvider, SidebarTrigger } from '@admin/components/ui/sidebar';
import { Skeleton } from '@admin/components/ui/skeleton';
import { type AdminOverview, type CurrentUser, AdminApiError, adminApi } from './api';
import AccountPage from './pages/account';
import AuditPage from './pages/audit';
import BrandingPage from './pages/branding';
import MailPage from './pages/mail';
import OverviewPage from './pages/overview';

function readHash(): string {
    const key = window.location.hash.replace(/^#\/?/, '');
    return adminItems.some((item) => item.key === key) ? key : 'overview';
}

function PageSkeleton() {
    return (
        <div className='flex flex-col gap-6'>
            <div className='flex flex-col gap-2'>
                <Skeleton className='h-8 w-48' />
                <Skeleton className='h-4 w-72' />
            </div>
            <div className='grid gap-4 md:grid-cols-2 lg:grid-cols-4'>
                {[0, 1, 2, 3].map((index) => <Skeleton key={index} className='h-28 w-full rounded-xl' />)}
            </div>
            <Skeleton className='h-64 w-full rounded-xl' />
        </div>
    );
}

export default function AdminApp() {
    const { t } = useTranslation();
    const [active, setActive] = useState<string>(readHash);
    const [user, setUser] = useState<CurrentUser | null>(null);
    const [overview, setOverview] = useState<AdminOverview | null>(null);
    const [error, setError] = useState<string>('');
    const [denied, setDenied] = useState(false);
    const [loading, setLoading] = useState(true);

    const load = useCallback(async () => {
        setLoading(true);
        setError('');
        try {
            const [me, data] = await Promise.all([adminApi.me(), adminApi.overview()]);
            setUser(me);
            setOverview(data);
            setDenied(false);
        } catch (err) {
            if (err instanceof AdminApiError && err.status === 401) {
                // 未登录 / 会话已失效 → 去登录页，登录后回到 /admin。
                // 必须和 403 分开：把 401 也当"非超管"会把用户误导成权限问题
                // （修好登出后，登出再进 /admin 就是这条路径）。
                window.location.replace('/auth/login?next=/admin');
                return;
            }
            if (err instanceof AdminApiError && err.status === 403) {
                setDenied(true);
            } else {
                setError((err as Error).message);
            }
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        load();
    }, [load]);

    useEffect(() => {
        const onHashChange = () => setActive(readHash());
        window.addEventListener('hashchange', onHashChange);
        return () => window.removeEventListener('hashchange', onHashChange);
    }, []);

    // 跨标签页登录态同步：主站（或另一个后台标签页）登出会删掉 localStorage 的 token，
    // storage 事件只在其它标签页触发。收到就回登录页，避免停在"页面还在、请求全 401"。
    useEffect(() => {
        const onStorage = (event: StorageEvent) => {
            if (event.key === 'aihub_token' && event.newValue === null) {
                window.location.replace('/auth/login?next=/admin');
            }
        };
        window.addEventListener('storage', onStorage);
        return () => window.removeEventListener('storage', onStorage);
    }, []);

    const select = useCallback((key: string) => {
        setActive(key);
        if (window.location.hash !== `#${key}`) {
            window.location.hash = key;
        }
    }, []);

    useEffect(() => {
        const title = adminItems.find((item) => item.key === active)?.title || 'Overview';
        document.title = t('{{page}} · Admin', { page: t(title) });
    }, [active, t]);

    if (denied) {
        return (
            <div className='flex min-h-screen flex-col items-center justify-center gap-4 p-4'>
                <span className='text-6xl font-bold leading-none md:text-8xl'>403</span>
                <p className='text-lg text-muted-foreground'>
                    {t('You are not a superuser, so the admin page is unavailable.')}
                </p>
                <div className='flex gap-2'>
                    <Button onClick={() => window.location.reload()}>{t('Retry')}</Button>
                    <Button variant='outline' onClick={() => { window.location.href = '/'; }}>
                        {t('Back to site')}
                    </Button>
                </div>
            </div>
        );
    }

    const currentTitle = t(adminItems.find((item) => item.key === active)?.title || 'Overview');

    return (
        <SidebarProvider>
            <AppSidebar user={user} active={active} onSelect={select} />
            <SidebarInset>
                <header className='sticky top-0 z-10 flex h-16 shrink-0 items-center gap-2 border-b bg-background px-4'>
                    <SidebarTrigger className='-ml-1 text-muted-foreground' />
                    <Separator orientation='vertical' className='mr-2 data-[orientation=vertical]:h-4' />
                    <span className='text-sm font-medium'>{currentTitle}</span>
                </header>
                <main className='flex-1 p-6 md:p-8'>
                    <div className='mx-auto max-w-7xl'>
                        {loading && !overview ? <PageSkeleton /> : null}
                        {!loading && error ? (
                            <div className='flex flex-col items-start gap-3'>
                                <h1 className='text-2xl font-bold tracking-tight'>{t('Failed to load')}</h1>
                                <p className='text-muted-foreground'>{error}</p>
                                <Button onClick={load}>{t('Retry')}</Button>
                            </div>
                        ) : null}
                        {overview && active === 'overview' ? (
                            <OverviewPage overview={overview} user={user} onRefresh={load} />
                        ) : null}
                        {overview && active === 'account' ? (
                            <AccountPage user={user} overview={overview} onChanged={load} />
                        ) : null}
                        {overview && active === 'mail' ? (
                            <MailPage overview={overview} onChanged={load} />
                        ) : null}
                        {overview && active === 'branding' ? (
                            <BrandingPage overview={overview} />
                        ) : null}
                        {overview && active === 'audit' ? <AuditPage /> : null}
                    </div>
                </main>
                <Footer
                    appName={overview?.app_name || 'Artificial Intelligence Hub'}
                    version={overview?.version || '—'}
                />
            </SidebarInset>
        </SidebarProvider>
    );
}
