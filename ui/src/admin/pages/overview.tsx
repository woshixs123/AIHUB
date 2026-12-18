// 概览页（对应上游 frontend/src/routes/_layout/index.tsx 的页面语言）。
// 页面头部（h1 text-2xl font-bold tracking-tight + 副标题）与卡片/表格的用法
// 与上游 Admin 页保持同一套写法；内容仍是 AIHUB 的八项计数、系统信息、后台任务心跳。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。

import { RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Alert, AlertDescription, AlertTitle } from '@admin/components/ui/alert';
import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
    CardDescription,
    CardHeader,
    CardTitle,
} from '@admin/components/ui/card';
import {
    Table,
    TableBody,
    TableCell,
    TableHead,
    TableHeader,
    TableRow,
} from '@admin/components/ui/table';
import { type SystemMetrics, type AdminOverview, type AdminTaskState, type CurrentUser, adminApi } from '../api';
import { markKey } from 'i18n/mark-key';

/**
 * i18n key（英文原文），渲染时 t() 现翻 —— 模块级常量不能存译文。
 * 值必须用 markKey 包住：渲染处是 `t(COUNT_LABELS[key])`，参数不是字面量，
 * 门禁静态扫不到，不标记就查不出漏译（Users / Datasets 曾长期是英文）。
 */
const COUNT_LABELS: Record<string, string> = {
    users: markKey('Users'),
    projects: markKey('Projects'),
    tasks: markKey('Tasks'),
    jobs: markKey('Jobs'),
    models: markKey('Models'),
    datasets: markKey('Training datasets'),
    trainings: markKey('Trainings'),
    requests: markKey('Requests'),
};

const TASK_LABELS: Record<string, string> = {
    storage_reclaim: markKey('Storage cleanup'),
    image_scan: markKey('Weekly image scan'),
    image_cleanup: markKey('Unused image cleanup'),
    upload_cleanup: markKey('Temporary upload cleanup'),
    training_watch: markKey('Training watchdog'),
    request_cleanup: markKey('Expired request cleanup'),
    export_cache_cleanup: markKey('Export cache cleanup'),
};

function bytes(value: number): string {
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
    let size = value;
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
        size /= 1024;
        unit += 1;
    }
    return `${size.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function formatTime(value?: string | null): string {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
        + `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function TaskStatus({ state }: { state: AdminTaskState }) {
    const { t } = useTranslation();
    if (state.last_run_at === undefined) {
        return <Badge variant='secondary'>{t('Not started')}</Badge>;
    }
    return state.ok === false
        ? <Badge variant='destructive'>{t('Failed')}</Badge>
        : <Badge>{t('OK')}</Badge>;
}

interface Props {
    overview: AdminOverview;
    user: CurrentUser | null;
    onRefresh: () => void;
}

const METRICS = [
    ['cpu_pct', markKey('CPU usage')],
    ['ram_pct', markKey('System memory')],
    ['gpu_pct', markKey('GPU utilization')],
    ['vram_pct', markKey('GPU memory')],
    ['gpu_temp', markKey('GPU temperature')],
    ['disk_pct', markKey('Data disk')],
    ['read_bps', markKey('Host disk read')],
    ['write_bps', markKey('Host disk write')],
];

function ResourcePanel({ data }: { data: SystemMetrics | null }) {
    const { t } = useTranslation();
    const [period, setPeriod] = useState('current');
    const current = data?.current ?? {};
    const diagnostics = data?.diagnostics;
    const periods = [
        ['current', t('Current values')], ['900', t('15-minute peaks')],
        ['3600', t('1-hour peaks')], ['runtime', t('Since monitor startup')],
    ];
    return (
        <Card>
            <CardHeader>
                <CardTitle>{t('System resources')}</CardTitle>
                <CardDescription>
                    {data?.at ? formatTime(data.at) : t('No data')}
                    {' · '}
                    {current.gpu_name ? [current.gpu_name, current.driver].join(' · ') : t('GPU unavailable')}
                </CardDescription>
                <div className='flex flex-wrap gap-2'>
                    {periods.map(([key, title]) => (
                        <Button key={key} size='sm' aria-pressed={key === period}
                            variant={key === period ? 'default' : 'outline'} onClick={() => setPeriod(key)}>
                            {title}
                        </Button>
                    ))}
                </div>
            </CardHeader>
            <CardContent>
                <dl className='grid grid-cols-2 gap-4 lg:grid-cols-4'>
                    {METRICS.map(([key, label]) => {
                        const peak = data?.peaks[period]?.[key];
                        const value = period === 'current' ? current[key] : peak?.value;
                        const group = key.split('_')[0];
                        const total = current[group + '_total'];
                        const used = current[group + '_used'];
                        let display = '—';
                        if (typeof value === 'number') {
                            display = key.endsWith('_bps') ? bytes(value) + '/s'
                                : value.toFixed(1) + (key === 'gpu_temp' ? ' °C' : '%');
                        }
                        return (
                            <div key={key} className='space-y-1 rounded-lg border p-3'>
                                <dt className='text-sm text-muted-foreground'>{t(label)}</dt>
                                <dd className='text-xl font-semibold tabular-nums'>{display}</dd>
                                <dd className='text-xs text-muted-foreground'>
                                    {peak && formatTime(peak.at)}
                                    {period === 'current' && key.endsWith('_pct')
                                        && typeof total === 'number' && typeof used === 'number'
                                        && [bytes(used), bytes(total)].join(' / ')}
                                    {period === 'current' && key === 'disk_pct' && current.disk_free != null
                                        && <div>{t('{{amount}} free', { amount: bytes(current.disk_free) })}</div>}
                                </dd>
                            </div>
                        );
                    })}
                </dl>
                {diagnostics && (
                    <div className='mt-4 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted-foreground'>
                        <span>{t('API event loop delay')} {diagnostics.loop_lag_ms ?? '—'} ms</span>
                        <span>{t('Training watchdog')} {diagnostics.task_ms.training_watch ?? '—'} ms</span>
                        <span>{t('Storage cleanup')} {diagnostics.task_ms.storage_reclaim ?? '—'} ms</span>
                        <span>{t('Log bytes read since startup')} {bytes(diagnostics.log_read_bytes)}</span>
                    </div>
                )}
            </CardContent>
        </Card>
    );
}

const TASKS_POLL_INTERVAL_MS = 5000;

export default function OverviewPage({ overview, user, onRefresh }: Props) {
    const { t } = useTranslation();
    const [metrics, setMetrics] = useState<SystemMetrics | null>(null);
    const [refreshing, setRefreshing] = useState(false);
    // 轮询拿到的最新心跳；null 表示"还没轮询过，用 overview 里的首屏快照"
    const [liveTasks, setLiveTasks] = useState<Record<string, AdminTaskState> | null>(null);

    useEffect(() => {
        setRefreshing(false);
        // 全量刷新（按钮 / 切页签回来）拿到的是新快照，丢掉旧的轮询结果，避免显示更早的时间
        setLiveTasks(null);
    }, [overview]);

    // 「上次运行」自动刷新：
    //   - 组件只在 active === 'overview' 时渲染，切走页签即卸载 → cleanup 清掉定时器；
    //   - 浏览器标签页不可见时停表（visibilitychange），回来立即补拉一次；
    //   - 仅拉取共享快照，跳过尚未结束的请求。
    useEffect(() => {
        let timer: number | undefined;
        let disposed = false;

        const stop = () => {
            if (timer !== undefined) {
                window.clearInterval(timer);
                timer = undefined;
            }
        };

        const controller = new AbortController();
        let busy = false;
        const pull = async () => {
            if (busy || disposed || document.hidden) return;
            busy = true;
            try {
                const [tasksResult, metricsResult] = await Promise.allSettled([
                    adminApi.tasks(), adminApi.systemMetrics(controller.signal),
                ]);
                if (disposed) return;
                if (tasksResult.status === 'fulfilled') setLiveTasks(tasksResult.value.tasks);
                setMetrics(metricsResult.status === 'fulfilled' ? metricsResult.value : null);
            } finally {
                busy = false;
            }
        };

        const start = () => {
            if (timer !== undefined || disposed) return;
            void pull();
            timer = window.setInterval(pull, TASKS_POLL_INTERVAL_MS);
        };

        const onVisibilityChange = () => {
            if (document.visibilityState === 'visible') {
                onRefresh();
                start();
            } else stop();
        };

        if (document.visibilityState === 'visible') start();
        document.addEventListener('visibilitychange', onVisibilityChange);
        return () => {
            disposed = true;
            controller.abort();
            stop();
            document.removeEventListener('visibilitychange', onVisibilityChange);
        };
    }, [onRefresh]);

    const handleRefresh = () => {
        setRefreshing(true);
        onRefresh();
    };

    // 轮询结果优先；用户点「刷新」后 overview 变了会重置回 null，改用新快照
    const tasks = liveTasks ?? overview.tasks;
    const rows = Object.entries(tasks).map(([key, state]) => ({ key, state }));

    return (
        <div className='flex flex-col gap-6'>
            <div className='flex flex-wrap items-start justify-between gap-4'>
                <h1 className='text-2xl font-bold tracking-tight'>
                    {t('Hello, {{username}}', { username: user?.username || t('Administrator') })}
                </h1>
                <Button variant='outline' size='sm' onClick={handleRefresh} disabled={refreshing}>
                    <RefreshCw className={refreshing ? 'animate-spin' : undefined} />
                    {t('Refresh')}
                </Button>
            </div>

            {!overview.mail.configured ? (
                <Alert>
                    <AlertTitle>{t('System mail is not configured')}</AlertTitle>
                    <AlertDescription>
                        {t('Fill in the email address and auth code in Mail service to enable it. '
                            + 'Verification and password reset emails are sent afterwards.')}
                    </AlertDescription>
                </Alert>
            ) : (
                <Alert variant={overview.mail.email_verification === 'mandatory' ? 'destructive' : 'default'}>
                    <AlertTitle>
                        {t('System mail: {{address}}', { address: overview.mail.address || overview.mail.from_email })}
                    </AlertTitle>
                    <AlertDescription>
                        {t('Server {{host}}:{{port}} ({{security}})', {
                            host: overview.mail.host,
                            port: overview.mail.port,
                            security: overview.mail.security,
                        })}
                        {' · '}
                        {overview.mail.email_verification === 'mandatory'
                            ? t('Mandatory email verification is on: new accounts must confirm '
                                + 'their email before signing in.')
                            : t('The current email verification policy does not block sign-in.')}
                    </AlertDescription>
                </Alert>
            )}

            <ResourcePanel data={metrics} />

            <div className='grid gap-4 sm:grid-cols-2 lg:grid-cols-4'>
                {Object.entries(overview.counts).map(([key, value]) => (
                    <Card key={key}>
                        <CardHeader className='pb-2'>
                            <CardDescription>{COUNT_LABELS[key] ? t(COUNT_LABELS[key]) : key}</CardDescription>
                            <CardTitle className='text-3xl tabular-nums'>{value}</CardTitle>
                        </CardHeader>
                    </Card>
                ))}
            </div>

            <Card>
                <CardHeader>
                    <CardTitle>{t('System information')}</CardTitle>
                </CardHeader>
                <CardContent>
                    <dl className='grid gap-x-8 gap-y-4 text-sm sm:grid-cols-2'>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Version')}</dt>
                            <dd className='font-medium'>{overview.version}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Site name')}</dt>
                            <dd className='font-medium'>{overview.app_name}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>Python</dt>
                            <dd className='break-all font-mono text-xs'>{overview.python}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>{t('Operating system')}</dt>
                            <dd>{overview.platform}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>{t('Database')}</dt>
                            <dd>{overview.database}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>{t('Data directory')}</dt>
                            <dd className='break-all font-mono text-xs'>{overview.disk.data_root}</dd>
                        </div>
                    </dl>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Background tasks')}</CardTitle>
                    <CardDescription>
                        {t('Training checks run every 5 seconds while active and every minute while idle. Expired requests are removed every 10 minutes.')}
                    </CardDescription>
                </CardHeader>
                <CardContent>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead className='w-40'>{t('Task')}</TableHead>
                                <TableHead className='w-24'>{t('Status')}</TableHead>
                                <TableHead className='w-48'>{t('Last run')}</TableHead>
                                <TableHead>{t('Details')}</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map(({ key, state }) => (
                                <TableRow key={key}>
                                    <TableCell className='font-medium'>
                                        {TASK_LABELS[key] ? t(TASK_LABELS[key]) : key}
                                    </TableCell>
                                    <TableCell><TaskStatus state={state} /></TableCell>
                                    <TableCell className='tabular-nums'>
                                        {formatTime(state.last_run_at)}
                                        {state.next_run_at && <div>{t('Next run')} {formatTime(state.next_run_at)}</div>}
                                    </TableCell>
                                    <TableCell className='text-muted-foreground'>
                                        <div>
                                            {t('Runs')} {state.runs ?? 0}
                                            {state.duration_ms != null && (' · ' + state.duration_ms + ' ms')}
                                            {state.count != null && (' · ' + t('Processed') + ' ' + state.count)}
                                            {state.freed_bytes != null && (' · ' + t('Freed') + ' ' +
                                                (state.freed_bytes / 1048576).toFixed(2) + ' MiB')}
                                        </div>
                                        {(
                                            // 结构化文案（如「清理 12 条」）用 t() 渲染；
                                            // 旧版本后端留下的成文 detail 原样显示
                                            state.detail_key
                                                ? t(state.detail_key, state.detail_params)
                                                : state.detail
                                        ) || '—'}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                    <p className='mt-3 text-xs text-muted-foreground'>
                        {t('An empty "Last run" right after a restart is expected.')}
                    </p>
                </CardContent>
            </Card>
        </div>
    );
}
