// 账号与权限页（对应上游 frontend/src/routes/_layout/admin.tsx + components/Admin/*）。
//
// 与上游一致的部分：页面头部（标题 + 说明 + 右侧主操作）、用户表格 + 行内操作菜单、
// 新建/编辑用 Dialog 承载。差异是数据层（本项目是 /api/admin/users 分页接口，不是 react-query）
// 以及多出来的「账号策略」卡片（对应 CVAT 的 ACCOUNT_* 配置）。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MoreHorizontal, Plus, RefreshCw, Search } from 'lucide-react';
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
import { Checkbox } from '@admin/components/ui/checkbox';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from '@admin/components/ui/dialog';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@admin/components/ui/dropdown-menu';
import { Input } from '@admin/components/ui/input';
import { Label } from '@admin/components/ui/label';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@admin/components/ui/select';
import {
    Table,
    TableBody,
    TableCell,
    TableHead,
    TableHeader,
    TableRow,
} from '@admin/components/ui/table';
import { type AdminOverview, type AdminUser, type CurrentUser, adminApi } from '../api';
import { releaseBodyPointerEvents } from '../lib/pointer-events';
import { markKey } from 'i18n/mark-key';

const PAGE_SIZE = 10;

interface EditState {
    mode: 'create' | 'edit';
    user?: AdminUser;
}

function formatDate(value?: string): string {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

interface Props {
    user: CurrentUser | null;
    overview: AdminOverview;
    onChanged: () => void;
}

export default function AccountPage({ user, overview, onChanged }: Props) {
    const { t } = useTranslation();
    const [rows, setRows] = useState<AdminUser[]>([]);
    const [total, setTotal] = useState(0);
    const [page, setPage] = useState(1);
    const [search, setSearch] = useState('');
    const [roleFilter, setRoleFilter] = useState('all');
    const [activeFilter, setActiveFilter] = useState('all');
    const [selected, setSelected] = useState<number[]>([]);
    const [loading, setLoading] = useState(false);

    const [policy, setPolicy] = useState({
        allow_registration: overview.account.allow_registration,
        password_min_length: String(overview.account.password_min_length),
    });
    const [savingPolicy, setSavingPolicy] = useState(false);

    const [edit, setEdit] = useState<EditState | null>(null);
    const [editForm, setEditForm] = useState({ username: '', email: '', password: '', role: 'user' });
    const [passwordFor, setPasswordFor] = useState<AdminUser | null>(null);
    const [newPassword, setNewPassword] = useState('');
    const [deleteFor, setDeleteFor] = useState<AdminUser | null>(null);
    const [busy, setBusy] = useState(false);

    // 行内 ⋮ 菜单：受控。（菜单开着时打开 Dialog 会让 Dialog 把 body 的
    // pointer-events:none 记成「原值」，关闭后整页点不动，见 lib/pointer-events.ts）
    const [menuFor, setMenuFor] = useState<number | null>(null);
    const pendingDialog = useRef<(() => void) | null>(null);

    /** 菜单项动作：先关菜单，等菜单真正卸载后再打开 Dialog。 */
    const openFromMenu = useCallback((open: () => void) => {
        pendingDialog.current = open;
        setMenuFor(null);
    }, []);

    useEffect(() => {
        if (menuFor !== null || !pendingDialog.current) return undefined;
        let frame = 0;
        const startedAt = performance.now();
        const waitForMenuGone = () => {
            // 菜单关闭有 ~150ms 动画：期间内容还在 DOM 里；而且它的 DismissableLayer
            // 是在 passive effect 的 cleanup 里才把 body 的 pointer-events 还原的，
            // 所以「DOM 里没有 role=menu」还不够，必须等到 body 真的不再是 none。
            const menuStillThere = document.querySelector('[role="menu"]');
            const bodyStillDisabled = document.body.style.pointerEvents === 'none';
            if ((menuStillThere || bodyStillDisabled) && performance.now() - startedAt < 600) {
                frame = requestAnimationFrame(waitForMenuGone);
                return;
            }
            const open = pendingDialog.current;
            pendingDialog.current = null;
            open?.();
        };
        frame = requestAnimationFrame(waitForMenuGone);
        return () => cancelAnimationFrame(frame);
    }, [menuFor]);

    const closeEdit = useCallback(() => {
        setEdit(null);
        releaseBodyPointerEvents();
    }, []);

    const closePassword = useCallback(() => {
        setPasswordFor(null);
        releaseBodyPointerEvents();
    }, []);

    const closeDelete = useCallback(() => {
        setDeleteFor(null);
        releaseBodyPointerEvents();
    }, []);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const data = await adminApi.users({
                search: search || undefined,
                role: roleFilter === 'all' ? undefined : roleFilter,
                active: activeFilter === 'all' ? undefined : activeFilter,
                page,
                page_size: PAGE_SIZE,
            });
            setRows(data.results);
            setTotal(data.count);
            setSelected([]);
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setLoading(false);
        }
    }, [search, roleFilter, activeFilter, page]);

    useEffect(() => {
        load();
    }, [load]);

    const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

    const savePolicy = async () => {
        setSavingPolicy(true);
        try {
            await adminApi.saveSettings({
                allow_registration: policy.allow_registration,
                password_min_length: Number(policy.password_min_length),
            });
            toast.success(t('Account policy saved'));
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setSavingPolicy(false);
        }
    };

    const openCreate = () => {
        setEditForm({ username: '', email: '', password: '', role: 'user' });
        setEdit({ mode: 'create' });
    };

    const openEdit = (item: AdminUser) => {
        setEditForm({
            username: item.username,
            email: item.email || '',
            password: '',
            role: item.role,
        });
        setEdit({ mode: 'edit', user: item });
    };

    const submitEdit = async () => {
        if (!edit) return;
        setBusy(true);
        try {
            if (edit.mode === 'create') {
                await adminApi.createUser({
                    username: editForm.username,
                    email: editForm.email || undefined,
                    password: editForm.password,
                    role: editForm.role,
                });
                toast.success(t('Account created'));
            } else if (edit.user) {
                await adminApi.updateUser(edit.user.id, {
                    email: editForm.email || null,
                    role: editForm.role,
                });
                toast.success(t('Saved'));
            }
            setEdit(null);
            releaseBodyPointerEvents();
            await load();
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const submitPassword = async () => {
        if (!passwordFor) return;
        setBusy(true);
        try {
            await adminApi.resetPassword(passwordFor.id, newPassword);
            toast.success(t('Password for {{username}} reset', { username: passwordFor.username }));
            closePassword();
            setNewPassword('');
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const toggleActive = async (item: AdminUser) => {
        try {
            await adminApi.updateUser(item.id, { is_active: !item.is_active });
            toast.success(item.is_active ? t('Disabled') : t('Enabled'));
            await load();
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        }
    };

    const batch = async (isActive: boolean) => {
        if (selected.length === 0) return;
        try {
            const result = await adminApi.batchStatus(selected, isActive);
            const suffix = result.skipped.length
                ? t(', skipped: {{names}}', { names: result.skipped.join(', ') })
                : '';
            toast.success(t(isActive ? markKey('Enabled {{count}} accounts') : markKey('Disabled {{count}} accounts'), {
                count: result.updated,
            }) + suffix);
            await load();
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        }
    };

    const remove = async () => {
        if (!deleteFor) return;
        setBusy(true);
        try {
            await adminApi.deleteUser(deleteFor.id);
            toast.success(t('Deleted {{username}}', { username: deleteFor.username }));
            closeDelete();
            await load();
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const allChecked = rows.length > 0 && selected.length === rows.length;
    const selectableIds = useMemo(() => rows.map((item) => item.id), [rows]);

    return (
        <div className='flex flex-col gap-6'>
            <div className='flex flex-wrap items-start justify-between gap-4'>
                <h1 className='text-2xl font-bold tracking-tight'>{t('Accounts & permissions')}</h1>
                <Button onClick={openCreate}>
                    <Plus />
                    {t('New user')}
                </Button>
            </div>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Account policy')}</CardTitle>
                </CardHeader>
                <CardContent className='flex flex-col gap-4'>
                    <div className='flex flex-wrap items-center gap-6'>
                        <div className='flex items-center gap-3'>
                            <Checkbox
                                id='allow-registration'
                                checked={policy.allow_registration}
                                onCheckedChange={(checked) => setPolicy({
                                    ...policy,
                                    allow_registration: checked === true,
                                })}
                            />
                            <div className='flex flex-col'>
                                <Label htmlFor='allow-registration'>{t('Allow self-registration')}</Label>
                                <span className='text-xs text-muted-foreground'>
                                    {t('When off, only administrators can create accounts.')}
                                </span>
                            </div>
                        </div>
                        <div className='flex flex-col gap-2'>
                            <Label htmlFor='pwd-min'>{t('Minimum password length')}</Label>
                            <Input
                                id='pwd-min'
                                type='number'
                                className='w-32'
                                value={policy.password_min_length}
                                onChange={(event) => setPolicy({
                                    ...policy,
                                    password_min_length: event.target.value,
                                })}
                            />
                        </div>
                        <Button variant='outline' onClick={savePolicy} disabled={savingPolicy}>
                            {savingPolicy ? t('Saving...') : t('Save policy')}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Users ({{count}})', { count: total })}</CardTitle>
                </CardHeader>
                <CardContent className='flex flex-col gap-4'>
                    <div className='flex flex-wrap items-center gap-2'>
                        <div className='relative'>
                            <Search className='absolute left-2.5 top-2.5 size-4 text-muted-foreground' />
                            <Input
                                placeholder={t('Search username / email')}
                                className='w-56 pl-8'
                                value={search}
                                onChange={(event) => {
                                    setPage(1);
                                    setSearch(event.target.value);
                                }}
                            />
                        </div>
                        <Select
                            value={roleFilter}
                            onValueChange={(value) => {
                                setPage(1);
                                setRoleFilter(value);
                            }}
                        >
                            <SelectTrigger className='w-32'><SelectValue /></SelectTrigger>
                            <SelectContent>
                                <SelectItem value='all'>{t('All roles')}</SelectItem>
                                <SelectItem value='superuser'>{t('Administrator')}</SelectItem>
                                <SelectItem value='user'>{t('Regular user')}</SelectItem>
                            </SelectContent>
                        </Select>
                        <Select
                            value={activeFilter}
                            onValueChange={(value) => {
                                setPage(1);
                                setActiveFilter(value);
                            }}
                        >
                            <SelectTrigger className='w-32'><SelectValue /></SelectTrigger>
                            <SelectContent>
                                <SelectItem value='all'>{t('All statuses')}</SelectItem>
                                <SelectItem value='true'>{t('Active')}</SelectItem>
                                <SelectItem value='false'>{t('Inactive')}</SelectItem>
                            </SelectContent>
                        </Select>
                        <div className='ml-auto flex items-center gap-2'>
                            {selected.length > 0 ? (
                                <>
                                    <span className='text-sm text-muted-foreground'>
                                        {t('{{count}} selected', { count: selected.length })}
                                    </span>
                                    <Button variant='outline' size='sm' onClick={() => batch(true)}>
                                        {t('Enable selected')}
                                    </Button>
                                    <Button variant='outline' size='sm' onClick={() => batch(false)}>
                                        {t('Disable selected')}
                                    </Button>
                                </>
                            ) : null}
                            <Button variant='outline' size='sm' onClick={load} disabled={loading}>
                                <RefreshCw className={loading ? 'animate-spin' : undefined} />
                                {t('Refresh')}
                            </Button>
                        </div>
                    </div>

                    <Table>
                        <TableHeader>
                            <TableRow>
                                <TableHead className='w-10'>
                                    <Checkbox
                                        checked={allChecked}
                                        // 半选态用 aria 表达，视觉与 radix 一致
                                        aria-checked={selected.length > 0 && !allChecked ? 'mixed' : allChecked}
                                        onCheckedChange={(checked) => setSelected(checked === true ? selectableIds : [])}
                                    />
                                </TableHead>
                                <TableHead>{t('Username')}</TableHead>
                                <TableHead>{t('Email')}</TableHead>
                                <TableHead className='w-24'>{t('Role')}</TableHead>
                                <TableHead className='w-24'>{t('Status')}</TableHead>
                                <TableHead className='w-28'>{t('Created')}</TableHead>
                                <TableHead className='w-20'>{t('Projects / tasks')}</TableHead>
                                <TableHead className='w-12' />
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {rows.map((item) => (
                                <TableRow key={item.id} data-state={selected.includes(item.id) ? 'selected' : undefined}>
                                    <TableCell>
                                        <Checkbox
                                            checked={selected.includes(item.id)}
                                            onCheckedChange={(checked) => {
                                                setSelected(checked === true
                                                    ? [...selected, item.id]
                                                    : selected.filter((id) => id !== item.id));
                                            }}
                                        />
                                    </TableCell>
                                    <TableCell className='font-medium'>
                                        {item.username}
                                        {item.id === user?.id ? (
                                            <Badge variant='outline' className='ml-2'>{t('You')}</Badge>
                                        ) : null}
                                    </TableCell>
                                    <TableCell className='text-muted-foreground'>{item.email || '—'}</TableCell>
                                    <TableCell>
                                        <Badge variant={item.role === 'superuser' ? 'default' : 'secondary'}>
                                            {item.role === 'superuser' ? t('Administrator') : t('Regular user')}
                                        </Badge>
                                    </TableCell>
                                    <TableCell>
                                        <Badge variant={item.is_active ? 'outline' : 'destructive'}>
                                            {item.is_active ? t('Active') : t('Inactive')}
                                        </Badge>
                                    </TableCell>
                                    <TableCell className='text-muted-foreground'>{formatDate(item.created_at)}</TableCell>
                                    <TableCell className='tabular-nums text-muted-foreground'>
                                        {`${item.project_count}/${item.task_count}`}
                                    </TableCell>
                                    <TableCell>
                                        <DropdownMenu
                                            open={menuFor === item.id}
                                            onOpenChange={(open) => setMenuFor(open ? item.id : null)}
                                        >
                                            <DropdownMenuTrigger asChild>
                                                <Button variant='ghost' size='icon' className='size-8'>
                                                    <MoreHorizontal />
                                                    <span className='sr-only'>{t('Actions')}</span>
                                                </Button>
                                            </DropdownMenuTrigger>
                                            <DropdownMenuContent align='end'>
                                                <DropdownMenuItem onClick={() => openFromMenu(() => openEdit(item))}>
                                                    {t('Edit')}
                                                </DropdownMenuItem>
                                                <DropdownMenuItem onClick={() => openFromMenu(() => {
                                                    setPasswordFor(item);
                                                    setNewPassword('');
                                                })}>
                                                    {t('Reset password')}
                                                </DropdownMenuItem>
                                                <DropdownMenuItem onClick={() => toggleActive(item)}>
                                                    {item.is_active ? t('Disable account') : t('Enable account')}
                                                </DropdownMenuItem>
                                                <DropdownMenuSeparator />
                                                <DropdownMenuItem
                                                    variant='destructive'
                                                    disabled={item.id === user?.id}
                                                    onClick={() => openFromMenu(() => setDeleteFor(item))}
                                                >
                                                    {t('Delete account')}
                                                </DropdownMenuItem>
                                            </DropdownMenuContent>
                                        </DropdownMenu>
                                    </TableCell>
                                </TableRow>
                            ))}
                            {rows.length === 0 && !loading ? (
                                <TableRow>
                                    <TableCell colSpan={8} className='py-10 text-center text-muted-foreground'>
                                        {t('No matching users')}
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
                            <Button
                                variant='outline'
                                size='sm'
                                disabled={page <= 1}
                                onClick={() => setPage(page - 1)}
                            >
                                {t('Previous')}
                            </Button>
                            <Button
                                variant='outline'
                                size='sm'
                                disabled={page >= pages}
                                onClick={() => setPage(page + 1)}
                            >
                                {t('Next')}
                            </Button>
                        </div>
                    </div>
                </CardContent>
            </Card>

            <Dialog open={Boolean(edit)} onOpenChange={(open) => { if (!open) closeEdit(); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>
                            {edit?.mode === 'create'
                                ? t('New user')
                                : t('Edit {{username}}', { username: edit?.user?.username })}
                        </DialogTitle>
                        <DialogDescription>
                            {edit?.mode === 'create'
                                ? t('Hand the credentials to the user after creating the account.')
                                : t('The username cannot be changed.')}
                        </DialogDescription>
                    </DialogHeader>
                    <div className='flex flex-col gap-4'>
                        <div className='flex flex-col gap-2'>
                            <Label>{t('Username')}</Label>
                            <Input
                                disabled={edit?.mode === 'edit'}
                                value={editForm.username}
                                onChange={(event) => setEditForm({ ...editForm, username: event.target.value })}
                            />
                        </div>
                        <div className='flex flex-col gap-2'>
                            <Label>{t('Email')}</Label>
                            <Input
                                type='email'
                                value={editForm.email}
                                onChange={(event) => setEditForm({ ...editForm, email: event.target.value })}
                            />
                        </div>
                        {edit?.mode === 'create' ? (
                            <div className='flex flex-col gap-2'>
                                <Label>{t('Initial password')}</Label>
                                <Input
                                    type='password'
                                    value={editForm.password}
                                    onChange={(event) => setEditForm({ ...editForm, password: event.target.value })}
                                />
                            </div>
                        ) : null}
                        <div className='flex flex-col gap-2'>
                            <Label>{t('Role')}</Label>
                            <Select
                                value={editForm.role}
                                onValueChange={(value) => setEditForm({ ...editForm, role: value })}
                            >
                                <SelectTrigger><SelectValue /></SelectTrigger>
                                <SelectContent>
                                    <SelectItem value='user'>{t('Regular user')}</SelectItem>
                                    <SelectItem value='superuser'>{t('Administrator')}</SelectItem>
                                </SelectContent>
                            </Select>
                        </div>
                    </div>
                    <DialogFooter>
                        <Button variant='outline' onClick={closeEdit}>{t('Cancel')}</Button>
                        <Button onClick={submitEdit} disabled={busy}>{t('Save')}</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            <Dialog open={Boolean(passwordFor)} onOpenChange={(open) => { if (!open) closePassword(); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{t('Reset password')}</DialogTitle>
                        <DialogDescription>
                            {t('Set a new password for {{username}}.', { username: passwordFor?.username })}
                        </DialogDescription>
                    </DialogHeader>
                    <div className='flex flex-col gap-2'>
                        <Label>{t('New password')}</Label>
                        <Input
                            type='password'
                            autoComplete='new-password'
                            value={newPassword}
                            onChange={(event) => setNewPassword(event.target.value)}
                        />
                    </div>
                    <DialogFooter>
                        <Button variant='outline' onClick={closePassword}>{t('Cancel')}</Button>
                        <Button onClick={submitPassword} disabled={busy || !newPassword}>
                            {t('Confirm reset')}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            <Dialog open={Boolean(deleteFor)} onOpenChange={(open) => { if (!open) closeDelete(); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{t('Delete account')}</DialogTitle>
                        <DialogDescription>
                            {t('Delete {{username}}? This cannot be undone; the projects and tasks owned '
                                + 'by this user are handled as well.', { username: deleteFor?.username })}
                        </DialogDescription>
                    </DialogHeader>
                    <DialogFooter>
                        <Button variant='outline' onClick={closeDelete}>{t('Cancel')}</Button>
                        <Button variant='destructive' onClick={remove} disabled={busy}>{t('Delete')}</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}
