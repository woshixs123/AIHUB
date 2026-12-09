// 审计日志页。对应 Django admin 的 LogEntry，只记录后台写操作。
// 布局与上游列表页一致：标题 + 说明 → 卡片内搜索 + 表格 + 分页。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。

import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
    CardHeader,
    CardTitle,
} from '@admin/components/ui/card';
import { Input } from '@admin/components/ui/input';
import {
    Table,
    TableBody,
    TableCell,
    TableHead,
    TableHeader,
    TableRow,
} from '@admin/components/ui/table';
import { type AdminAuditEntry, adminApi } from '../api';

const PAGE_SIZE = 30;

function formatTime(value: string): string {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} `
        + `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export default function AuditPage() {
    const { t } = useTranslation();
    const [rows, setRows] = useState<AdminAuditEntry[]>([]);
    const [total, setTotal] = useState(0);
    const [page, setPage] = useState(1);
    const [search, setSearch] = useState('');
    const [loading, setLoading] = useState(false);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const data = await adminApi.audit({ search: search || undefined, page, page_size: PAGE_SIZE });
            setRows(data.results);
            setTotal(data.count);
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setLoading(false);
        }
    }, [search, page]);

    useEffect(() => {
        load();
    }, [load]);

    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

    return (
        <div className='flex flex-col gap-6'>
            <h1 className='text-2xl font-bold tracking-tight'>{t('Audit log')}</h1>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Recent actions ({{count}})', { count: total })}</CardTitle>
                </CardHeader>
                <CardContent className='flex flex-col gap-4'>
                    <div className='flex items-center gap-2'>
                        <div className='relative'>
                            <Search className='absolute left-2.5 top-2.5 size-4 text-muted-foreground' />
                            <Input
                                placeholder={t('Search actor / action / summary')}
                                className='w-64 pl-8'
                                value={search}
                                onChange={(event) => {
                                    setPage(1);
                                    setSearch(event.target.value);
                                }}
                            />
                        </div>
                        <Button variant='outline' size='sm' onClick={load} disabled={loading}>
                            <RefreshCw className={loading ? 'animate-spin' : undefined} />
                            {t('Refresh')}
                        </Button>
                    </div>

                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead className='w-44'>{t('Time')}</TableHead>
                                <TableHead className='w-32'>{t('Actor')}</TableHead>
                                <TableHead className='w-40'>{t('Action')}</TableHead>
                                <TableHead className='w-36'>{t('Target')}</TableHead>
                                <TableHead>{t('Summary')}</TableHead>
                                <TableHead className='w-32'>IP</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map((row) => (
                                <TableRow key={row.id}>
                                    <TableCell className='tabular-nums text-muted-foreground'>
                                        {formatTime(row.created_at)}
                                    </TableCell>
                                    <TableCell className='font-medium'>{row.actor_username}</TableCell>
                                    <TableCell><Badge variant='secondary'>{row.action}</Badge></TableCell>
                                    <TableCell className='text-muted-foreground'>
                                        {row.target_type}
                                        {row.target_id ? `#${row.target_id}` : ''}
                                    </TableCell>
                                    <TableCell>{row.summary}</TableCell>
                                    <TableCell className='text-muted-foreground'>{row.ip || '—'}</TableCell>
                                </TableRow>
                            ))}
                            {rows.length === 0 && !loading ? (
                                <TableRow>
                                    <TableCell colSpan={6} className='py-10 text-center text-muted-foreground'>
                                        {t('No records')}
                                    </TableCell>
                                </TableRow>
                            ) : null}
                        </TableBody>
                    </Table>

                    <div className='flex items-center justify-between'>
                        <span className='text-sm text-muted-foreground'>
                            {t('Page {{page}} of {{pages}}, {{total}} in total', { page, pages, total })}
                        </span>
                        <div className='flex gap-2'>
                            <Button variant='outline' size='sm' disabled={page <= 1} onClick={() => setPage(page - 1)}>
                                {t('Previous')}
                            </Button>
                            <Button variant='outline' size='sm' disabled={page >= pages} onClick={() => setPage(page + 1)}>
                                {t('Next')}
                            </Button>
                        </div>
                    </div>
                </CardContent>
            </Card>
        </div>
    );
}
