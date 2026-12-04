// AIHUB 用户管理（仅超级管理员可见）
//
// 只做局域网部署最需要的四件事：看列表、改角色、启停账号、重置口令。
// 删除用户不做（会牵连项目/任务归属），需要时停用即可。

import './styles.scss';
import React, { useCallback, useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import dayjs from 'dayjs';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import Modal from 'antd/lib/modal';
import Space from 'antd/lib/space';
import Table from 'antd/lib/table';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import Title from 'antd/lib/typography/Title';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';

const core = getCore();

interface UserRow {
    id: number;
    username: string;
    email: string | null;
    is_active: boolean;
    is_superuser: boolean;
    date_joined: string;
}

function UsersPage(): JSX.Element {
    const me = useSelector((state: CombinedState) => state.auth.user);
    const [rows, setRows] = useState<UserRow[]>([]);
    const [loading, setLoading] = useState(false);
    const [pwdUser, setPwdUser] = useState<UserRow | null>(null);
    const [pwdValue, setPwdValue] = useState('');

    const fetchUsers = useCallback(async () => {
        setLoading(true);
        try {
            const response = await core.server.request('/api/users', {}) as {
                data?: { results?: UserRow[] };
            };
            setRows(response.data?.results ?? []);
        } catch (error) {
            message.error(`加载用户失败：${(error as Error).message}`);
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        fetchUsers();
    }, [fetchUsers]);

    const patch = useCallback(async (row: UserRow, body: Record<string, unknown>, okText: string) => {
        try {
            await core.server.request(`/api/users/${row.id}`, { method: 'PATCH', data: body });
            message.success(okText);
            await fetchUsers();
        } catch (error) {
            message.error((error as Error).message);
        }
    }, [fetchUsers]);

    const columns = [
        {
            title: 'ID',
            dataIndex: 'id',
            width: 70,
        },
        {
            title: '用户名',
            dataIndex: 'username',
            render: (value: string, row: UserRow) => (
                <Space size={6}>
                    <Text strong>{value}</Text>
                    {me?.id === row.id && <Tag color='blue'>当前账号</Tag>}
                </Space>
            ),
        },
        {
            title: '邮箱',
            dataIndex: 'email',
            render: (value: string | null) => value || <Text type='secondary'>—</Text>,
        },
        {
            title: '角色',
            dataIndex: 'is_superuser',
            width: 110,
            render: (value: boolean) => (
                value ? <Tag color='gold'>超级管理员</Tag> : <Tag>普通用户</Tag>
            ),
        },
        {
            title: '状态',
            dataIndex: 'is_active',
            width: 90,
            render: (value: boolean) => (
                value ? <Tag color='green'>启用</Tag> : <Tag color='red'>已禁用</Tag>
            ),
        },
        {
            title: '创建时间',
            dataIndex: 'date_joined',
            width: 170,
            render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm'),
        },
        {
            title: '操作',
            key: 'actions',
            width: 300,
            render: (_: unknown, row: UserRow) => {
                const isSelf = me?.id === row.id;
                const disabledReason = isSelf ? '不能修改自己的角色或状态' : '';
                return (
                    <Space size={4} wrap>
                        <Button
                            type='link'
                            size='small'
                            disabled={isSelf}
                            title={disabledReason}
                            onClick={() => patch(
                                row,
                                { role: row.is_superuser ? 'user' : 'superuser' },
                                row.is_superuser ? '已取消管理员' : '已设为管理员',
                            )}
                        >
                            {row.is_superuser ? '取消管理员' : '设为管理员'}
                        </Button>
                        <Button
                            type='link'
                            size='small'
                            danger={row.is_active}
                            disabled={isSelf}
                            title={disabledReason}
                            onClick={() => patch(
                                row,
                                { is_active: !row.is_active },
                                row.is_active ? '账号已禁用' : '账号已启用',
                            )}
                        >
                            {row.is_active ? '禁用' : '启用'}
                        </Button>
                        <Button
                            type='link'
                            size='small'
                            onClick={() => {
                                setPwdUser(row);
                                setPwdValue('');
                            }}
                        >
                            重置口令
                        </Button>
                    </Space>
                );
            },
        },
    ];

    const submitPassword = async (): Promise<void> => {
        if (!pwdUser) return;
        if (pwdValue.trim().length < 6) {
            message.warning('口令至少 6 位');
            return;
        }
        await patch(pwdUser, { password: pwdValue.trim() }, `已重置 ${pwdUser.username} 的口令`);
        setPwdUser(null);
        setPwdValue('');
    };

    return (
        <div className='cvat-users-page'>
            <div className='cvat-users-page-header'>
                <Title level={3}>用户管理</Title>
                <Space>
                    <Text type='secondary'>共 {rows.length} 个账号</Text>
                    <Button onClick={fetchUsers} loading={loading}>刷新</Button>
                </Space>
            </div>
            {!me?.isSuperuser ? (
                <Text type='danger'>仅超级管理员可以访问该页面。</Text>
            ) : (
                <Table
                    rowKey='id'
                    size='middle'
                    loading={loading}
                    dataSource={rows}
                    columns={columns}
                    pagination={false}
                />
            )}
            <Modal
                title={pwdUser ? `重置 ${pwdUser.username} 的口令` : '重置口令'}
                open={!!pwdUser}
                okText='确认重置'
                cancelText='取消'
                onOk={submitPassword}
                onCancel={() => setPwdUser(null)}
                destroyOnClose
            >
                <Input.Password
                    value={pwdValue}
                    placeholder='新口令，至少 6 位'
                    onChange={(event: React.ChangeEvent<HTMLInputElement>) => (
                        setPwdValue(event.target.value)
                    )}
                    onPressEnter={submitPassword}
                />
            </Modal>
        </div>
    );
}

export default UsersPage;
