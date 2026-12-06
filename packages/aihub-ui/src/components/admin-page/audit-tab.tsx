// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 审计日志：谁在什么时候改了什么。对应 Django admin 的 LogEntry，
// 但只记后台写操作（配置、品牌、账号），不含业务页面的增删改。

import React, { useCallback, useEffect, useState } from 'react';
import Card from 'antd/lib/card';
import Table from 'antd/lib/table';
import Input from 'antd/lib/input';
import Tag from 'antd/lib/tag';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import dayjs from 'dayjs';

import { adminApi, AdminAuditEntry } from './api';

const { Text } = Typography;

const ACTION_LABELS: Record<string, string> = {
    'setting.update': '修改配置',
    'mail.test': '测试发信',
    'branding.update': '更换品牌资源',
    'branding.reset': '恢复默认品牌',
    'user.create': '新建账号',
    'user.update': '修改账号',
    'user.password': '重置密码',
    'user.batch_status': '批量启停',
    'user.delete': '删除账号',
};

const ACTION_COLORS: Record<string, string> = {
    'user.delete': 'red',
    'branding.reset': 'orange',
    'user.batch_status': 'blue',
    'user.create': 'green',
};

function AuditTab(): JSX.Element {
    const [rows, setRows] = useState<AdminAuditEntry[]>([]);
    const [total, setTotal] = useState(0);
    const [page, setPage] = useState(1);
    const [pageSize, setPageSize] = useState(30);
    const [search, setSearch] = useState('');
    const [loading, setLoading] = useState(false);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const data = await adminApi.audit({ search, page, page_size: pageSize });
            setRows(data.results);
            setTotal(data.count);
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setLoading(false);
        }
    }, [search, page, pageSize]);

    useEffect(() => {
        load();
    }, [load]);

    return (
        <Card
            size='small'
            title={`后台操作记录（${total}）`}
            extra={(
                <Input.Search
                    placeholder='搜索操作人 / 动作 / 内容'
                    allowClear
                    style={{ width: 260 }}
                    onSearch={(value) => {
                        setPage(1);
                        setSearch(value);
                    }}
                />
            )}
        >
            <Table
                size='small'
                rowKey='id'
                loading={loading}
                dataSource={rows}
                columns={[
                    {
                        title: '时间',
                        dataIndex: 'created_at',
                        width: 180,
                        render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm:ss'),
                    },
                    {
                        title: '操作人',
                        dataIndex: 'actor_username',
                        width: 140,
                        render: (value: string) => value || <Text type='secondary'>已删除用户</Text>,
                    },
                    {
                        title: '动作',
                        dataIndex: 'action',
                        width: 140,
                        render: (value: string) => (
                            <Tag color={ACTION_COLORS[value] || 'default'}>
                                {ACTION_LABELS[value] || value}
                            </Tag>
                        ),
                    },
                    {
                        title: '内容',
                        dataIndex: 'summary',
                    },
                    {
                        title: 'IP',
                        dataIndex: 'ip',
                        width: 150,
                        render: (value: string) => <Text type='secondary'>{value || '—'}</Text>,
                    },
                ]}
                pagination={{
                    current: page,
                    pageSize,
                    total,
                    showSizeChanger: true,
                    pageSizeOptions: [30, 50, 100],
                    onChange: (nextPage, nextSize) => {
                        setPage(nextPage);
                        setPageSize(nextSize);
                    },
                }}
            />
        </Card>
    );
}

export default AuditTab;
