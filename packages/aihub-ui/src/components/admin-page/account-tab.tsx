// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 账号与权限：账号策略 + 用户管理。
// 对应 CVAT 的 iam/admin.py::CustomUserAdmin（含 user_activate / user_deactivate 批量动作）
// 与 settings 里的 ACCOUNT_* / AUTH_PASSWORD_VALIDATORS。

import React, { useCallback, useEffect, useState } from 'react';
import Card from 'antd/lib/card';
import Table from 'antd/lib/table';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Select from 'antd/lib/select';
import Switch from 'antd/lib/switch';
import Tag from 'antd/lib/tag';
import Modal from 'antd/lib/modal';
import Form from 'antd/lib/form';
import Popconfirm from 'antd/lib/popconfirm';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import dayjs from 'dayjs';
import { PlusOutlined, ReloadOutlined } from '@ant-design/icons';

import { adminApi, AdminOverview, AdminUser } from './api';

const { Text, Paragraph } = Typography;

interface Props {
    overview: AdminOverview;
    onChanged?: () => void;
}

interface EditState {
    mode: 'create' | 'edit';
    user?: AdminUser;
}

function AccountTab(props: Props): JSX.Element {
    const { overview, onChanged } = props;
    const [rows, setRows] = useState<AdminUser[]>([]);
    const [total, setTotal] = useState(0);
    const [loading, setLoading] = useState(false);
    const [page, setPage] = useState(1);
    const [pageSize, setPageSize] = useState(10);
    const [search, setSearch] = useState('');
    const [roleFilter, setRoleFilter] = useState('');
    const [activeFilter, setActiveFilter] = useState('');
    const [selected, setSelected] = useState<React.Key[]>([]);

    const [policy, setPolicy] = useState({
        allow_registration: overview.account.allow_registration,
        password_min_length: overview.account.password_min_length,
    });
    const [savingPolicy, setSavingPolicy] = useState(false);

    const [edit, setEdit] = useState<EditState | null>(null);
    const [editForm] = Form.useForm();
    const [passwordFor, setPasswordFor] = useState<AdminUser | null>(null);
    const [passwordForm] = Form.useForm();
    const [busy, setBusy] = useState(false);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const data = await adminApi.users({
                search,
                role: roleFilter,
                active: activeFilter,
                page,
                page_size: pageSize,
            });
            setRows(data.results);
            setTotal(data.count);
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setLoading(false);
        }
    }, [search, roleFilter, activeFilter, page, pageSize]);

    useEffect(() => {
        load();
    }, [load]);

    const savePolicy = useCallback(async () => {
        setSavingPolicy(true);
        try {
            await adminApi.saveSettings({ ...policy });
            message.success('账号策略已保存');
            onChanged?.();
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setSavingPolicy(false);
        }
    }, [policy, onChanged]);

    const openCreate = useCallback(() => {
        editForm.resetFields();
        editForm.setFieldsValue({ role: 'user' });
        setEdit({ mode: 'create' });
    }, [editForm]);

    const openEdit = useCallback((user: AdminUser) => {
        editForm.setFieldsValue({
            username: user.username,
            email: user.email || '',
            role: user.role,
            is_email_verified: user.is_email_verified,
        });
        setEdit({ mode: 'edit', user });
    }, [editForm]);

    const submitEdit = useCallback(async (values: Record<string, unknown>) => {
        if (!edit) {
            return;
        }
        setBusy(true);
        try {
            if (edit.mode === 'create') {
                await adminApi.createUser({
                    username: String(values.username),
                    email: values.email ? String(values.email) : undefined,
                    password: String(values.password || ''),
                    role: String(values.role),
                });
                message.success('账号已创建');
            } else if (edit.user) {
                await adminApi.updateUser(edit.user.id, {
                    email: values.email ? String(values.email) : null,
                    role: values.role,
                    is_email_verified: values.is_email_verified,
                });
                message.success('已保存');
            }
            setEdit(null);
            await load();
            onChanged?.();
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    }, [edit, load, onChanged]);

    const submitPassword = useCallback(async (values: Record<string, unknown>) => {
        if (!passwordFor) {
            return;
        }
        setBusy(true);
        try {
            await adminApi.resetPassword(passwordFor.id, String(values.password));
            message.success(`已重置 ${passwordFor.username} 的密码`);
            setPasswordFor(null);
            passwordForm.resetFields();
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    }, [passwordFor, passwordForm]);

    const toggleActive = useCallback(async (user: AdminUser, next: boolean) => {
        try {
            await adminApi.updateUser(user.id, { is_active: next });
            message.success(next ? '已启用' : '已停用');
            await load();
        } catch (err) {
            message.error((err as Error).message);
        }
    }, [load]);

    const batch = useCallback(async (isActive: boolean) => {
        if (selected.length === 0) {
            return;
        }
        try {
            const result = await adminApi.batchStatus(selected.map(Number), isActive);
            const suffix = result.skipped.length ? `，跳过：${result.skipped.join('、')}` : '';
            message.success(`已${isActive ? '启用' : '停用'} ${result.updated} 个账号${suffix}`);
            setSelected([]);
            await load();
        } catch (err) {
            message.error((err as Error).message);
        }
    }, [selected, load]);

    const remove = useCallback(async (user: AdminUser) => {
        try {
            await adminApi.deleteUser(user.id);
            message.success(`已删除 ${user.username}`);
            await load();
            onChanged?.();
        } catch (err) {
            message.error((err as Error).message);
        }
    }, [load, onChanged]);

    const columns = [
        {
            title: '用户名',
            dataIndex: 'username',
            render: (_: unknown, user: AdminUser) => (
                <Space size={4}>
                    <Text strong={user.role === 'superuser'}>{user.username}</Text>
                    {user.role === 'superuser' && <Tag color='gold'>管理员</Tag>}
                    {!user.is_active && <Tag color='default'>已停用</Tag>}
                </Space>
            ),
        },
        {
            title: '邮箱',
            dataIndex: 'email',
            render: (_: unknown, user: AdminUser) => (user.email ? (
                <Space size={4}>
                    <Text>{user.email}</Text>
                    {!user.is_email_verified && <Tag color='orange'>未验证</Tag>}
                </Space>
            ) : <Text type='secondary'>—</Text>),
        },
        {
            title: '名下资源',
            width: 140,
            render: (_: unknown, user: AdminUser) => (
                <Text type='secondary'>{`项目 ${user.project_count} · 任务 ${user.task_count}`}</Text>
            ),
        },
        {
            title: '创建时间',
            dataIndex: 'created_at',
            width: 180,
            render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm'),
        },
        {
            title: '启用',
            width: 80,
            render: (_: unknown, user: AdminUser) => (
                <Switch
                    size='small'
                    checked={user.is_active}
                    onChange={(next) => toggleActive(user, next)}
                />
            ),
        },
        {
            title: '操作',
            width: 240,
            render: (_: unknown, user: AdminUser) => (
                <Space size={4}>
                    <Button size='small' type='link' onClick={() => openEdit(user)}>编辑</Button>
                    <Button size='small' type='link' onClick={() => setPasswordFor(user)}>重置密码</Button>
                    <Popconfirm
                        title={`删除账号 ${user.username}？`}
                        description={(
                            <div style={{ maxWidth: 280 }}>
                                该账号名下的
                                {` ${user.project_count} 个项目、${user.task_count} 个任务`}
                                会变成「无主」资源，不会被删除。此操作不可撤销。
                            </div>
                        )}
                        okText='删除'
                        okButtonProps={{ danger: true }}
                        cancelText='取消'
                        onConfirm={() => remove(user)}
                    >
                        <Button size='small' type='link' danger>删除</Button>
                    </Popconfirm>
                </Space>
            ),
        },
    ];

    return (
        <Space direction='vertical' size='middle' style={{ width: '100%' }}>
            <Card title='账号策略' size='small'>
                <Space size='large' wrap align='start'>
                    <Space direction='vertical' size={0}>
                        <Text type='secondary'>允许自助注册</Text>
                        <Switch
                            checked={policy.allow_registration}
                            onChange={(value) => {
                                setPolicy((prev) => ({ ...prev, allow_registration: value }));
                            }}
                        />
                        <Text type='secondary' style={{ fontSize: 12 }}>
                            关闭后登录页不再显示注册入口
                        </Text>
                    </Space>
                    <Space direction='vertical' size={0}>
                        <Text type='secondary'>密码最小长度</Text>
                        <InputNumber
                            min={4}
                            max={64}
                            value={policy.password_min_length}
                            onChange={(value) => {
                                setPolicy((prev) => ({
                                    ...prev,
                                    password_min_length: Number(value || 8),
                                }));
                            }}
                            style={{ width: 100 }}
                        />
                        <Text type='secondary' style={{ fontSize: 12 }}>
                            CVAT 默认 8；同时拒绝纯数字密码
                        </Text>
                    </Space>
                    <Button type='primary' onClick={savePolicy} loading={savingPolicy}>
                        保存策略
                    </Button>
                </Space>
            </Card>

            <Card
                size='small'
                title={`用户（${total}）`}
                extra={(
                    <Space>
                        <Input.Search
                            placeholder='搜索用户名或邮箱'
                            allowClear
                            style={{ width: 220 }}
                            onSearch={(value) => {
                                setPage(1);
                                setSearch(value);
                            }}
                        />
                        <Select
                            value={roleFilter}
                            style={{ width: 120 }}
                            onChange={(value) => {
                                setPage(1);
                                setRoleFilter(value);
                            }}
                        >
                            <Select.Option value=''>全部角色</Select.Option>
                            <Select.Option value='superuser'>管理员</Select.Option>
                            <Select.Option value='user'>普通用户</Select.Option>
                        </Select>
                        <Select
                            value={activeFilter}
                            style={{ width: 110 }}
                            onChange={(value) => {
                                setPage(1);
                                setActiveFilter(value);
                            }}
                        >
                            <Select.Option value=''>全部状态</Select.Option>
                            <Select.Option value='true'>启用</Select.Option>
                            <Select.Option value='false'>停用</Select.Option>
                        </Select>
                        <Button icon={<ReloadOutlined />} onClick={load} />
                        <Button type='primary' icon={<PlusOutlined />} onClick={openCreate}>
                            新建用户
                        </Button>
                    </Space>
                )}
            >
                {selected.length > 0 && (
                    <Space style={{ marginBottom: 8 }}>
                        <Text type='secondary'>{`已选 ${selected.length} 个`}</Text>
                        <Button size='small' onClick={() => batch(true)}>批量启用</Button>
                        <Button size='small' danger onClick={() => batch(false)}>批量停用</Button>
                    </Space>
                )}
                <Table
                    size='small'
                    rowKey='id'
                    loading={loading}
                    dataSource={rows}
                    columns={columns}
                    rowSelection={{
                        selectedRowKeys: selected,
                        onChange: (keys) => setSelected(keys),
                    }}
                    pagination={{
                        current: page,
                        pageSize,
                        total,
                        showSizeChanger: true,
                        pageSizeOptions: [10, 20, 50, 100],
                        onChange: (nextPage, nextSize) => {
                            setPage(nextPage);
                            setPageSize(nextSize);
                        },
                        showTotal: (value) => `共 ${value} 个账号`,
                    }}
                />
                <Paragraph type='secondary' style={{ marginTop: 12, marginBottom: 0 }}>
                    删除用户只会解除其与资源的归属关系（外键为 SET NULL），不会删除数据；
                    管理员不能停用或删除自己，也不能把最后一个启用中的管理员降权。
                </Paragraph>
            </Card>

            <Modal
                open={edit !== null}
                title={edit?.mode === 'create' ? '新建用户' : `编辑 ${edit?.user?.username}`}
                onCancel={() => setEdit(null)}
                onOk={() => editForm.submit()}
                confirmLoading={busy}
                okText='保存'
                cancelText='取消'
                destroyOnClose
            >
                <Form form={editForm} layout='vertical' onFinish={submitEdit} preserve={false}>
                    <Form.Item
                        name='username'
                        label='用户名'
                        rules={[{ required: true, message: '填写用户名' }]}
                    >
                        <Input disabled={edit?.mode === 'edit'} placeholder='登录名' />
                    </Form.Item>
                    <Form.Item name='email' label='邮箱' rules={[{ type: 'email', message: '邮箱格式不正确' }]}>
                        <Input placeholder='选填' />
                    </Form.Item>
                    {edit?.mode === 'create' && (
                        <Form.Item
                            name='password'
                            label='初始密码'
                            rules={[{ required: true, message: '设置初始密码' }]}
                            extra={`至少 ${overview.account.password_min_length} 位，不能是纯数字`}
                        >
                            <Input.Password placeholder='让用户登录后自行修改' autoComplete='new-password' />
                        </Form.Item>
                    )}
                    <Form.Item name='role' label='角色'>
                        <Select>
                            <Select.Option value='user'>普通用户</Select.Option>
                            <Select.Option value='superuser'>管理员</Select.Option>
                        </Select>
                    </Form.Item>
                    {edit?.mode === 'edit' && (
                        <Form.Item
                            name='is_email_verified'
                            label='邮箱已验证'
                            valuePropName='checked'
                            extra='强制邮箱验证时，未验证的账号无法登录'
                        >
                            <Switch />
                        </Form.Item>
                    )}
                </Form>
            </Modal>

            <Modal
                open={passwordFor !== null}
                title={`重置 ${passwordFor?.username || ''} 的密码`}
                onCancel={() => setPasswordFor(null)}
                onOk={() => passwordForm.submit()}
                confirmLoading={busy}
                okText='重置'
                cancelText='取消'
                destroyOnClose
            >
                <Form form={passwordForm} layout='vertical' onFinish={submitPassword} preserve={false}>
                    <Form.Item
                        name='password'
                        label='新密码'
                        rules={[{ required: true, message: '填写新密码' }]}
                        extra={`至少 ${overview.account.password_min_length} 位，不能是纯数字`}
                    >
                        <Input.Password autoComplete='new-password' />
                    </Form.Item>
                </Form>
            </Modal>
        </Space>
    );
}

export default AccountTab;
