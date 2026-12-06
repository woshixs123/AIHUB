// 概览页（对应上游 frontend/src/routes/_layout/index.tsx 的页面语言）。
// 页面头部（h1 text-2xl font-bold tracking-tight + 副标题）与卡片/表格的用法
// 与上游 Admin 页保持同一套写法；内容仍是 AIHUB 的八项计数、系统信息、后台任务心跳。

import { HardDrive, RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';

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
import { type AdminOverview, type AdminTaskState, type CurrentUser } from '../api';

const COUNT_LABELS: Record<string, string> = {
    users: '用户',
    projects: '项目',
    tasks: '任务',
    jobs: '作业',
    models: '模型',
    datasets: '数据集',
    trainings: '训练',
    requests: '请求',
};

const TASK_LABELS: Record<string, string> = {
    training_watch: '训练进度守护',
    request_cleanup: '过期请求淘汰',
    export_cache_cleanup: '导出缓存清理',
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

function formatTime(value?: string | null): string {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
        + `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function TaskStatus({ state }: { state: AdminTaskState }) {
    if (state.last_run_at === undefined) {
        return <Badge variant='secondary'>未运行</Badge>;
    }
    return state.ok === false ? <Badge variant='destructive'>失败</Badge> : <Badge>正常</Badge>;
}

interface Props {
    overview: AdminOverview;
    user: CurrentUser | null;
    onRefresh: () => void;
}

export default function OverviewPage({ overview, user, onRefresh }: Props) {
    const [refreshing, setRefreshing] = useState(false);

    useEffect(() => {
        setRefreshing(false);
    }, [overview]);

    const handleRefresh = () => {
        setRefreshing(true);
        onRefresh();
    };

    const rows = Object.entries(overview.tasks).map(([key, state]) => ({ key, state }));

    return (
        <div className='flex flex-col gap-6'>
            <div className='flex flex-wrap items-start justify-between gap-4'>
                <div>
                    <h1 className='text-2xl font-bold tracking-tight'>
                        你好，{user?.username || '管理员'}
                    </h1>
                    <p className='text-muted-foreground'>
                        这里是 AIHUB 的运行状态概览：数据规模、系统环境与后台任务心跳。
                    </p>
                </div>
                <Button variant='outline' size='sm' onClick={handleRefresh} disabled={refreshing}>
                    <RefreshCw className={refreshing ? 'animate-spin' : undefined} />
                    刷新
                </Button>
            </div>

            {!overview.mail.configured ? (
                <Alert>
                    <AlertTitle>系统邮箱尚未配置</AlertTitle>
                    <AlertDescription>
                        到「邮件服务」里填入邮箱地址与授权码即可启用，之后可发送验证与密码重置邮件。
                    </AlertDescription>
                </Alert>
            ) : (
                <Alert variant={overview.mail.email_verification === 'mandatory' ? 'destructive' : 'default'}>
                    <AlertTitle>
                        系统邮箱：{overview.mail.address || overview.mail.from_email}
                    </AlertTitle>
                    <AlertDescription>
                        {`服务器 ${overview.mail.host}:${overview.mail.port}（${overview.mail.security}）· `}
                        {overview.mail.email_verification === 'mandatory'
                            ? '当前为强制邮箱验证，新注册账号必须点开验证邮件才能登录。'
                            : '当前邮箱验证策略不会阻断登录。'}
                    </AlertDescription>
                </Alert>
            )}

            <div className='grid gap-4 sm:grid-cols-2 lg:grid-cols-4'>
                {Object.entries(overview.counts).map(([key, value]) => (
                    <Card key={key}>
                        <CardHeader className='pb-2'>
                            <CardDescription>{COUNT_LABELS[key] || key}</CardDescription>
                            <CardTitle className='text-3xl tabular-nums'>{value}</CardTitle>
                        </CardHeader>
                    </Card>
                ))}
            </div>

            <Card>
                <CardHeader>
                    <CardTitle>系统信息</CardTitle>
                    <CardDescription>运行环境与数据目录</CardDescription>
                </CardHeader>
                <CardContent>
                    <dl className='grid gap-x-8 gap-y-4 text-sm sm:grid-cols-2'>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>版本</dt>
                            <dd className='font-medium'>{overview.version}</dd>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <dt className='text-muted-foreground'>站点名称</dt>
                            <dd className='font-medium'>{overview.app_name}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>Python</dt>
                            <dd className='break-all font-mono text-xs'>{overview.python}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>操作系统</dt>
                            <dd>{overview.platform}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>数据库</dt>
                            <dd>{overview.database}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>显卡</dt>
                            <dd className='flex flex-wrap gap-2'>
                                {overview.gpu.length === 0 ? (
                                    <span className='text-muted-foreground'>
                                        未检测到 NVIDIA 显卡（nvidia-smi 不可用）
                                    </span>
                                ) : overview.gpu.map((gpu) => (
                                    <Badge key={gpu.name} variant='secondary'>
                                        {gpu.name} · {gpu.memory}
                                    </Badge>
                                ))}
                            </dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>数据目录</dt>
                            <dd className='break-all font-mono text-xs'>{overview.disk.data_root}</dd>
                        </div>
                        <div className='flex flex-col gap-1 sm:col-span-2'>
                            <dt className='text-muted-foreground'>磁盘</dt>
                            <dd className='flex items-center gap-2'>
                                <HardDrive className='size-4 text-muted-foreground' />
                                {`剩余 ${bytes(overview.disk.free)} / 共 ${bytes(overview.disk.total)}`}
                                <span className='text-muted-foreground'>
                                    {`（已用 ${bytes(overview.disk.used)}）`}
                                </span>
                            </dd>
                        </div>
                    </dl>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>后台任务</CardTitle>
                    <CardDescription>
                        训练守护每 3 秒一次，过期请求每 60 秒一次；导出缓存清理按每天 0:00 / 12:00 执行。
                    </CardDescription>
                </CardHeader>
                <CardContent>
                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead className='w-40'>任务</TableHead>
                                <TableHead className='w-24'>状态</TableHead>
                                <TableHead className='w-48'>上次运行</TableHead>
                                <TableHead>明细</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map(({ key, state }) => (
                                <TableRow key={key}>
                                    <TableCell className='font-medium'>{TASK_LABELS[key] || key}</TableCell>
                                    <TableCell><TaskStatus state={state} /></TableCell>
                                    <TableCell className='tabular-nums'>{formatTime(state.last_run_at)}</TableCell>
                                    <TableCell className='text-muted-foreground'>
                                        {state.schedule || state.detail || '—'}
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                    <p className='mt-3 text-xs text-muted-foreground'>
                        服务刚重启时「上次运行」为空是正常的。
                    </p>
                </CardContent>
            </Card>
        </div>
    );
}
