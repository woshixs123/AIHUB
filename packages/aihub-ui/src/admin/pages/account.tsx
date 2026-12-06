// 账号与权限页（对应上游 frontend/src/routes/_layout/admin.tsx + components/Admin/*）。
//
// 与上游一致的部分：页面头部（标题 + 说明 + 右侧主操作）、用户表格 + 行内操作菜单、
// 新建/编辑用 Dialog 承载。差异是数据层（本项目是 /api/admin/users 分页接口，不是 react-query）
// 以及多出来的「账号策略」卡片（对应 CVAT 的 ACCOUNT_* 配置）。

import { useCallback, useEffect, useMemo, useState } from 'react';
import { MoreHorizontal, Plus, RefreshCw, Search } from 'lucide-react';
import { toast } from 'sonner';

import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
    CardDescription,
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
            toast.success('账号策略已保存');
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
                toast.success('账号已创建');
            } else if (edit.user) {
                await adminApi.updateUser(edit.user.id, {
                    email: editForm.email || null,
                    role: editForm.role,
                });
                toast.success('已保存');
            }
            setEdit(null);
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
            toast.success(`已重置 ${passwordFor.username} 的密码`);
            setPasswordFor(null);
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
            toast.success(item.is_active ? '已停用' : '已启用');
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
            const suffix = result.skipped.length ? `，跳过：${result.skipped.join('、')}` : '';
            toast.success(`已${isActive ? '启用' : '停用'} ${result.updated} 个账号${suffix}`);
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
            toast.success(`已删除 ${deleteFor.username}`);
            setDeleteFor(null);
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
                <div>
                    <h1 className='text-2xl font-bold tracking-tight'>账号与权限</h1>
                    <p className='text-muted-foreground'>管理用户账号、角色与启用状态。</p>
                </div>
                <Button onClick={openCreate}>
                    <Plus />
                    新建用户
                </Button>
            </div>

            <Card>
                <CardHeader>
                    <CardTitle>账号策略</CardTitle>
                    <CardDescription>对应 CVAT 的 ACCOUNT_* 与密码校验器配置。</CardDescription>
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
                                <Label htmlFor='allow-registration'>允许自助注册</Label>
                                <span className='text-xs text-muted-foreground'>
                                    关闭后只能由管理员在后台建号
                                </span>
                            </div>
                        </div>
                        <div className='flex flex-col gap-2'>
                            <Label htmlFor='pwd-min'>密码最小长度</Label>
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
                            {savingPolicy ? '保存中…' : '保存策略'}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>用户（{total}）</CardTitle>
                    <CardDescription>管理员可修改角色、重置密码、停用或删除账号。</CardDescription>
                </CardHeader>
                <CardContent className='flex flex-col gap-4'>
                    <div className='flex flex-wrap items-center gap-2'>
                        <div className='relative'>
                            <Search className='absolute left-2.5 top-2.5 size-4 text-muted-foreground' />
                            <Input
                                placeholder='搜索用户名 / 邮箱'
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
                                <SelectItem value='all'>全部角色</SelectItem>
                                <SelectItem value='superuser'>管理员</SelectItem>
                                <SelectItem value='user'>普通用户</SelectItem>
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
                                <SelectItem value='all'>全部状态</SelectItem>
                                <SelectItem value='true'>已启用</SelectItem>
                                <SelectItem value='false'>已停用</SelectItem>
                            </SelectContent>
                        </Select>
                        <div className='ml-auto flex items-center gap-2'>
                            {selected.length > 0 ? (
                                <>
                                    <span className='text-sm text-muted-foreground'>
                                        已选 {selected.length} 人
                                    </span>
                                    <Button variant='outline' size='sm' onClick={() => batch(true)}>
                                        批量启用
                                    </Button>
                                    <Button variant='outline' size='sm' onClick={() => batch(false)}>
                                        批量停用
                                    </Button>
                                </>
                            ) : null}
                            <Button variant='outline' size='sm' onClick={load} disabled={loading}>
                                <RefreshCw className={loading ? 'animate-spin' : undefined} />
                                刷新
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
                                <TableHead>用户名</TableHead>
                                <TableHead>邮箱</TableHead>
                                <TableHead className='w-24'>角色</TableHead>
                                <TableHead className='w-24'>状态</TableHead>
                                <TableHead className='w-28'>创建时间</TableHead>
                                <TableHead className='w-20'>项目/任务</TableHead>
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
                                            <Badge variant='outline' className='ml-2'>你</Badge>
                                        ) : null}
                                    </TableCell>
                                    <TableCell className='text-muted-foreground'>{item.email || '—'}</TableCell>
                                    <TableCell>
                                        <Badge variant={item.role === 'superuser' ? 'default' : 'secondary'}>
                                            {item.role === 'superuser' ? '管理员' : '普通用户'}
                                        </Badge>
                                    </TableCell>
                                    <TableCell>
                                        <Badge variant={item.is_active ? 'outline' : 'destructive'}>
                                            {item.is_active ? '已启用' : '已停用'}
                                        </Badge>
                                    </TableCell>
                                    <TableCell className='text-muted-foreground'>{formatDate(item.created_at)}</TableCell>
                                    <TableCell className='tabular-nums text-muted-foreground'>
                                        {`${item.project_count}/${item.task_count}`}
                                    </TableCell>
                                    <TableCell>
                                        <DropdownMenu>
                                            <DropdownMenuTrigger asChild>
                                                <Button variant='ghost' size='icon' className='size-8'>
                                                    <MoreHorizontal />
                                                    <span className='sr-only'>操作</span>
                                                </Button>
                                            </DropdownMenuTrigger>
                                            <DropdownMenuContent align='end'>
                                                <DropdownMenuItem onClick={() => openEdit(item)}>编辑</DropdownMenuItem>
                                                <DropdownMenuItem onClick={() => {
                                                    setPasswordFor(item);
                                                    setNewPassword('');
                                                }}>
                                                    重置密码
                                                </DropdownMenuItem>
                                                <DropdownMenuItem onClick={() => toggleActive(item)}>
                                                    {item.is_active ? '停用账号' : '启用账号'}
                                                </DropdownMenuItem>
                                                <DropdownMenuSeparator />
                                                <DropdownMenuItem
                                                    variant='destructive'
                                                    disabled={item.id === user?.id}
                                                    onClick={() => setDeleteFor(item)}
                                                >
                                                    删除账号
                                                </DropdownMenuItem>
                                            </DropdownMenuContent>
                                        </DropdownMenu>
                                    </TableCell>
                                </TableRow>
                            ))}
                            {rows.length === 0 && !loading ? (
                                <TableRow>
                                    <TableCell colSpan={8} className='py-10 text-center text-muted-foreground'>
                                        没有匹配的用户
                                    </TableCell>
                                </TableRow>
                            ) : null}
                        </TableBody>
                    </Table>

                    <div className='flex items-center justify-between'>
                        <span className='text-sm text-muted-foreground'>
                            {`第 ${page} / ${pages} 页，共 ${total} 条`}
                        </span>
                        <div className='flex gap-2'>
                            <Button
                                variant='outline'
                                size='sm'
                                disabled={page <= 1}
                                onClick={() => setPage(page - 1)}
                            >
                                上一页
                            </Button>
                            <Button
                                variant='outline'
                                size='sm'
                                disabled={page >= pages}
                                onClick={() => setPage(page + 1)}
                            >
                                下一页
                            </Button>
                        </div>
                    </div>
                </CardContent>
            </Card>

            <Dialog open={Boolean(edit)} onOpenChange={(open) => { if (!open) setEdit(null); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>{edit?.mode === 'create' ? '新建用户' : `编辑 ${edit?.user?.username}`}</DialogTitle>
                        <DialogDescription>
                            {edit?.mode === 'create' ? '创建后可直接把账号密码交给使用者。' : '用户名不可修改。'}
                        </DialogDescription>
                    </DialogHeader>
                    <div className='flex flex-col gap-4'>
                        <div className='flex flex-col gap-2'>
                            <Label>用户名</Label>
                            <Input
                                disabled={edit?.mode === 'edit'}
                                value={editForm.username}
                                onChange={(event) => setEditForm({ ...editForm, username: event.target.value })}
                            />
                        </div>
                        <div className='flex flex-col gap-2'>
                            <Label>邮箱</Label>
                            <Input
                                type='email'
                                value={editForm.email}
                                onChange={(event) => setEditForm({ ...editForm, email: event.target.value })}
                            />
                        </div>
                        {edit?.mode === 'create' ? (
                            <div className='flex flex-col gap-2'>
                                <Label>初始密码</Label>
                                <Input
                                    type='password'
                                    value={editForm.password}
                                    onChange={(event) => setEditForm({ ...editForm, password: event.target.value })}
                                />
                            </div>
                        ) : null}
                        <div className='flex flex-col gap-2'>
                            <Label>角色</Label>
                            <Select
                                value={editForm.role}
                                onValueChange={(value) => setEditForm({ ...editForm, role: value })}
                            >
                                <SelectTrigger><SelectValue /></SelectTrigger>
                                <SelectContent>
                                    <SelectItem value='user'>普通用户</SelectItem>
                                    <SelectItem value='superuser'>管理员</SelectItem>
                                </SelectContent>
                            </Select>
                        </div>
                    </div>
                    <DialogFooter>
                        <Button variant='outline' onClick={() => setEdit(null)}>取消</Button>
                        <Button onClick={submitEdit} disabled={busy}>保存</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            <Dialog open={Boolean(passwordFor)} onOpenChange={(open) => { if (!open) setPasswordFor(null); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>重置密码</DialogTitle>
                        <DialogDescription>{`为 ${passwordFor?.username} 设置新密码。`}</DialogDescription>
                    </DialogHeader>
                    <div className='flex flex-col gap-2'>
                        <Label>新密码</Label>
                        <Input
                            type='password'
                            autoComplete='new-password'
                            value={newPassword}
                            onChange={(event) => setNewPassword(event.target.value)}
                        />
                    </div>
                    <DialogFooter>
                        <Button variant='outline' onClick={() => setPasswordFor(null)}>取消</Button>
                        <Button onClick={submitPassword} disabled={busy || !newPassword}>确认重置</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>

            <Dialog open={Boolean(deleteFor)} onOpenChange={(open) => { if (!open) setDeleteFor(null); }}>
                <DialogContent>
                    <DialogHeader>
                        <DialogTitle>删除账号</DialogTitle>
                        <DialogDescription>
                            {`确定删除 ${deleteFor?.username}？该操作不可撤销，其名下的项目与任务会一并处理。`}
                        </DialogDescription>
                    </DialogHeader>
                    <DialogFooter>
                        <Button variant='outline' onClick={() => setDeleteFor(null)}>取消</Button>
                        <Button variant='destructive' onClick={remove} disabled={busy}>删除</Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}
