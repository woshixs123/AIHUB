// 概览页（对应上游 frontend/src/routes/_layout/index.tsx 的页面语言）。
// 页面头部（h1 text-2xl font-bold tracking-tight + 副标题）与卡片/表格的用法
// 与上游 Admin 页保持同一套写法；内容仍是 AIHUB 的八项计数、系统信息、后台任务心跳。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。

import { subscribe } from '../../live';
import { Cpu, Gpu, HardDrive, MemoryStick, RefreshCw, Thermometer } from 'lucide-react';
import { useEffect, useReducer, useState } from 'react';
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
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let size = value;
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) {
        size /= 1024;
        unit += 1;
    }
    return `${size.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

function capacity(value: number): string {
    return (value / 1024 ** 3).toFixed(1) + ' GB';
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
    ['cpu_pct', markKey('CPU usage'), Cpu, 'text-blue-600 dark:text-blue-400'],
    ['ram_pct', markKey('System memory'), MemoryStick, 'text-violet-600 dark:text-violet-400'],
    ['disk_pct', markKey('Data disk'), HardDrive, 'text-indigo-600 dark:text-indigo-400'],
    ['gpu_pct', markKey('GPU utilization'), Gpu, 'text-emerald-600 dark:text-emerald-400'],
    ['vram_pct', markKey('GPU memory'), MemoryStick, 'text-cyan-600 dark:text-cyan-400'],
    ['gpu_temp', markKey('GPU temperature'), Thermometer, 'text-orange-600 dark:text-orange-400'],
] as const;

const WINDOW_MS = 120_000;
type Sample = { at: number; values: SystemMetrics['current'] };
type ResourceState = { data: SystemMetrics | null; samples: Sample[] };

function receiveMetrics(state: ResourceState, data: SystemMetrics | null): ResourceState {
    const at = Date.parse(data?.at ?? '');
    if (!data || !Number.isFinite(at)) return { data, samples: [] };
    if (state.samples.length && state.samples[state.samples.length - 1].at >= at) return state;
    const samples = state.samples.filter((sample) => at - sample.at < WINDOW_MS);
    samples.push({ at, values: data.current });
    return { data, samples: samples.slice(-60) };
}

function Trend({ samples, metric }: { samples: Sample[]; metric: string }) {
    if (!samples.length) return null;
    const end = samples[samples.length - 1].at;
    let previous: number | undefined;
    let path = '';
    // 横轴固定两分钟，断线及无效样本处断开，避免把缺失值画成零。
    for (const { at, values } of samples) {
        const value = values[metric];
        if (typeof value !== 'number') {
            previous = undefined;
            continue;
        }
        const x = 120 - (end - at) / 1000;
        const y = 30 - 28 * value / (metric === 'gpu_temp' ? 150 : 100);
        path += (previous == null || at - previous > 6000 ? 'M' : 'L') + x.toFixed(2) + ' ' + y.toFixed(2);
        previous = at;
    }
    return (
        <svg viewBox='0 0 120 32' preserveAspectRatio='none' className='h-9 w-full' aria-hidden='true'>
            <path d={path} fill='none' stroke='currentColor' strokeWidth='1.75'
                vectorEffect='non-scaling-stroke' strokeLinecap='round' strokeLinejoin='round' />
        </svg>
    );
}

function MetricRing({ value, temperature, period }: {
    value: number | null; temperature: boolean; period: string;
}) {
    const percent = temperature || value == null ? 0 : Math.min(100, Math.max(0, value));
    return (
        <span className='relative grid size-24 shrink-0 place-items-center'>
            <svg className='absolute inset-0 size-full -rotate-90' viewBox='0 0 100 100'
                fill='none' stroke='currentColor' strokeWidth='8' aria-hidden='true'>
                <circle cx='50' cy='50' r='44' className='text-muted' />
                {!temperature && value != null && (
                    <circle key={period} cx='50' cy='50' r='44' pathLength='100'
                        strokeDasharray='100 100' strokeDashoffset={100 - percent}
                        strokeLinecap={percent > 0 ? 'round' : 'butt'} className='resource-ring' />
                )}
            </svg>
            <span className='text-base font-semibold tabular-nums text-foreground'>
                {value == null ? '—' : value.toFixed(1) + (temperature ? ' °C' : '%')}
            </span>
        </span>
    );
}

function ResourcePanel({ data, samples }: ResourceState) {
    const { t } = useTranslation();
    const [period, setPeriod] = useState('current');
    const live = period === 'current';
    const current = data?.current ?? {};
    const periods = [
        ['current', t('Current values')], ['900', t('15-minute peaks')],
        ['3600', t('1-hour peaks')], ['runtime', t('Since monitor startup')],
    ];
    return (
        <section className='mt-6 space-y-5 border-t pt-5' aria-label={t('System resources')}>
            <div className='flex flex-wrap items-center justify-between gap-3'>
                <div className='flex flex-wrap gap-2'>
                    {periods.map(([key, title]) => (
                        <Button key={key} size='sm' aria-pressed={key === period}
                            variant={key === period ? 'default' : 'outline'} onClick={() => setPeriod(key)}>
                            {title}
                        </Button>
                    ))}
                </div>
                <span className='text-xs tabular-nums text-muted-foreground'>
                    {live && data?.at && t('Last 2 minutes') + ' · '}
                    {data?.at ? formatTime(data.at) : t('No data')}
                </span>
            </div>
            <dl className='grid gap-x-6 gap-y-6 sm:grid-cols-2 lg:grid-cols-3'>
                {METRICS.map(([key, label, Icon, color]) => {
                    const peak = data?.peaks[period]?.[key];
                    const raw = live ? current[key] : peak?.value;
                    const value = typeof raw === 'number' ? raw : null;
                    const temperature = key === 'gpu_temp';
                    const group = key.split('_')[0];
                    const total = live ? current[group + '_total'] : peak?.total;
                    const used = live ? current[group + '_used'] : peak?.used;
                    return (
                        <div key={key} className='grid min-w-0 grid-cols-[auto_1fr] items-center gap-x-4 gap-y-1'>
                            <dt className='col-start-2 flex items-center gap-2 self-end text-sm font-medium'>
                                <Icon className={'size-4 shrink-0 ' + color} aria-hidden='true' />
                                {t(label)}
                            </dt>
                            <dd className={'col-start-1 row-span-2 row-start-1 ' + color}>
                                <MetricRing value={value} temperature={temperature} period={period} />
                            </dd>
                            <dd className='col-start-2 min-w-0 self-start text-xs tabular-nums text-muted-foreground'>
                                {typeof total === 'number' && typeof used === 'number'
                                    && <div>{capacity(used)} / {capacity(total)}</div>}
                                {peak && <div>{formatTime(peak.at)}</div>}
                                {live && key === 'disk_pct' && current.disk_free != null
                                    && <div>{t('{{amount}} free', { amount: capacity(current.disk_free) })}</div>}
                                {live && value != null && (
                                    <div className={'max-w-40 ' + color}>
                                        <Trend samples={samples} metric={key} />
                                    </div>
                                )}
                            </dd>
                        </div>
                    );
                })}
            </dl>
        </section>
    );
}


export default function OverviewPage({ overview, user, onRefresh }: Props) {
    const { t } = useTranslation();
    const [resources, setMetrics] = useReducer(receiveMetrics, { data: null, samples: [] });
    const [refreshing, setRefreshing] = useState(false);
    // 轮询拿到的最新心跳；null 表示"还没轮询过，用 overview 里的首屏快照"
    const [liveTasks, setLiveTasks] = useState<Record<string, AdminTaskState> | null>(null);

    useEffect(() => {
        setRefreshing(false);
        // 全量刷新（按钮 / 切页签回来）拿到的是新快照，丢掉旧的轮询结果，避免显示更早的时间
        setLiveTasks(null);
    }, [overview]);

    useEffect(() => {
        const controller = new AbortController();
        let busy = false;
        const reconcile = async (): Promise<void> => {
            if (busy || document.hidden || controller.signal.aborted) return;
            busy = true;
            try {
                const [tasks, sample] = await Promise.all([
                    adminApi.tasks(), adminApi.systemMetrics(controller.signal),
                ]);
                if (!controller.signal.aborted) {
                    setLiveTasks(tasks.tasks);
                    setMetrics(sample);
                }
            } catch {
                // Keep the last sample until recovery.
            } finally {
                busy = false;
            }
        };
        const unsubscribe = subscribe<{
            kind: string; metrics: SystemMetrics; tasks: Record<string, AdminTaskState>;
        }>('/api/stream/system', user?.id, (event) => {
            if (event.kind === 'system') {
                setMetrics(event.metrics);
                setLiveTasks(event.tasks);
            } else if (event.kind === 'revoked') {
                setMetrics(null);
                setLiveTasks({});
            }
        }, reconcile);
        const onVisible = (): void => { if (!document.hidden) onRefresh(); };
        document.addEventListener('visibilitychange', onVisible);
        return () => {
            document.removeEventListener('visibilitychange', onVisible);
            controller.abort();
            unsubscribe();
        };
    }, [onRefresh, user?.id]);

    const handleRefresh = () => {
        setRefreshing(true);
        onRefresh();
    };

    // 轮询结果优先；用户点「刷新」后 overview 变了会重置回 null，改用新快照
    const tasks = liveTasks ?? overview.tasks;
    const rows = Object.entries(tasks).map(([key, state]) => {
        const details: string[] = [];
        const { duration_ms: ms, freed_bytes: freed, interval_seconds: interval } = state;
        if (ms != null) {
            const elapsed = ms < 1000 ? ms + ' ms' : t('{{seconds}} s', { seconds: (ms / 1000).toFixed(1) });
            details.push(t('Elapsed time') + ' ' + elapsed);
        }
        if (freed != null) details.push(t('Freed') + ' ' + bytes(freed));
        if (state.schedule) details.push(state.schedule);
        if (interval) {
            if (interval === 3600) details.push(t('Every hour'));
            else if (interval >= 600 && interval % 60 === 0) {
                details.push(t('Every {{minutes}} minutes', { minutes: interval / 60 }));
            } else details.push(t('Every {{seconds}} seconds', { seconds: interval }));
        }
        return { key, state, details: details.join(' · ') };
    });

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
                    <dl className='grid gap-x-8 gap-y-4 text-sm [overflow-wrap:anywhere] sm:grid-flow-col sm:grid-cols-2 sm:grid-rows-3'>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Version')}</dt>
                            <dd className='font-medium'>{overview.version}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Site name')}</dt>
                            <dd className='font-medium'>{overview.app_name}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>Python</dt>
                            <dd className='break-all font-mono text-xs'>{overview.python}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Operating system')}</dt>
                            <dd>{overview.platform}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Database')}</dt>
                            <dd>{overview.database}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>{t('Data directory')}</dt>
                            <dd className='break-all font-mono text-xs'>{overview.disk.data_root}</dd>
                        </div>
                    </dl>
                    <ResourcePanel {...resources} />
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Background tasks')}</CardTitle>
                </CardHeader>
                <CardContent>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead className='w-40'>{t('Task')}</TableHead>
                                <TableHead className='w-24'>{t('Status')}</TableHead>
                                <TableHead className='w-48 whitespace-nowrap'>{t('Last run')}</TableHead>
                                <TableHead className='w-48 whitespace-nowrap'>{t('Next run')}</TableHead>
                                <TableHead>{t('Details')}</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map(({ key, state, details }) => (
                                <TableRow key={key}>
                                    <TableCell className='font-medium'>
                                        {TASK_LABELS[key] ? t(TASK_LABELS[key]) : key}
                                    </TableCell>
                                    <TableCell><TaskStatus state={state} /></TableCell>
                                    <TableCell className='whitespace-nowrap tabular-nums'>
                                        {formatTime(state.last_run_at)}
                                    </TableCell>
                                    <TableCell className='whitespace-nowrap tabular-nums'>
                                        {formatTime(state.next_run_at)}
                                    </TableCell>
                                    <TableCell className='text-muted-foreground'>
                                        {details || (!state.detail && '—')}
                                        {state.detail && <div>{state.detail}</div>}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>
        </div>
    );
}
