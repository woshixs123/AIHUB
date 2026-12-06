// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 概览：系统信息 + 后台任务心跳 + 邮件配置状态。

import React from 'react';
import Card from 'antd/lib/card';
import Col from 'antd/lib/col';
import Row from 'antd/lib/row';
import Table from 'antd/lib/table';
import Tag from 'antd/lib/tag';
import Alert from 'antd/lib/alert';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Statistic from 'antd/lib/statistic';
import Descriptions from 'antd/lib/descriptions';
import Typography from 'antd/lib/typography';
import { ReloadOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';

import { AdminTaskState, AdminOverview } from './api';

const { Text } = Typography;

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

interface Props {
    overview: AdminOverview;
    onRefresh: () => void;
}

function OverviewTab(props: Props): JSX.Element {
    const { overview, onRefresh } = props;

    const taskRows = Object.entries(overview.tasks).map(([key, state]: [string, AdminTaskState]) => ({
        key,
        name: TASK_LABELS[key] || key,
        state,
    }));

    return (
        <Space direction='vertical' size='middle' style={{ width: '100%' }}>
            <Row gutter={[16, 16]}>
                {Object.entries(overview.counts).map(([key, value]) => (
                    <Col key={key} xs={12} sm={8} md={6} lg={3}>
                        <Card size='small'>
                            <Statistic title={COUNT_LABELS[key] || key} value={value} />
                        </Card>
                    </Col>
                ))}
            </Row>

            <Card
                title='系统信息'
                size='small'
                extra={(
                    <Button size='small' icon={<ReloadOutlined />} onClick={onRefresh}>
                        刷新
                    </Button>
                )}
            >
                <Descriptions column={2} size='small' bordered>
                    <Descriptions.Item label='版本'>
                        {overview.version}
                    </Descriptions.Item>
                    <Descriptions.Item label='站点名称'>
                        {overview.app_name}
                    </Descriptions.Item>
                    <Descriptions.Item label='Python' span={2}>
                        <Text copyable>{overview.python}</Text>
                    </Descriptions.Item>
                    <Descriptions.Item label='操作系统' span={2}>
                        {overview.platform}
                    </Descriptions.Item>
                    <Descriptions.Item label='数据库' span={2}>
                        {overview.database}
                    </Descriptions.Item>
                    <Descriptions.Item label='显卡' span={2}>
                        {overview.gpu.length === 0 ? (
                            <Text type='secondary'>未检测到 NVIDIA 显卡（nvidia-smi 不可用）</Text>
                        ) : overview.gpu.map((gpu) => (
                            <Tag key={gpu.name} color='blue'>
                                {gpu.name}
                                {' · '}
                                {gpu.memory}
                            </Tag>
                        ))}
                    </Descriptions.Item>
                    <Descriptions.Item label='数据目录' span={2}>
                        <Text copyable>{overview.disk.data_root}</Text>
                    </Descriptions.Item>
                    <Descriptions.Item label='磁盘' span={2}>
                        {`剩余 ${bytes(overview.disk.free)} / 共 ${bytes(overview.disk.total)}（已用 ${bytes(overview.disk.used)}）`}
                    </Descriptions.Item>
                </Descriptions>
            </Card>

            <Card title='后台任务' size='small'>
                <Table
                    size='small'
                    pagination={false}
                    dataSource={taskRows}
                    columns={[
                        { title: '任务', dataIndex: 'name', width: 180 },
                        {
                            title: '状态',
                            width: 100,
                            render: (_: unknown, row: { state: AdminTaskState }) => {
                                if (row.state.last_run_at === undefined) {
                                    return <Tag>未运行</Tag>;
                                }
                                return row.state.ok === false ? <Tag color='red'>失败</Tag> : <Tag color='green'>正常</Tag>;
                            },
                        },
                        {
                            title: '上次运行',
                            width: 200,
                            render: (_: unknown, row: { state: AdminTaskState }) => (
                                row.state.last_run_at ?
                                    dayjs(row.state.last_run_at).format('YYYY-MM-DD HH:mm:ss') :
                                    <Text type='secondary'>—</Text>
                            ),
                        },
                        {
                            title: '明细',
                            render: (_: unknown, row: { state: AdminTaskState }) => (
                                row.state.schedule || row.state.detail || <Text type='secondary'>—</Text>
                            ),
                        },
                    ]}
                />
                <Text type='secondary'>
                    训练守护每 3 秒一次，过期请求每 60 秒一次；导出缓存清理按 cron 每天 0:00 / 12:00。
                    服务刚重启时「上次运行」为空是正常的。
                </Text>
            </Card>

            {!overview.mail.configured && (
                <Alert
                    type='info'
                    showIcon
                    message='SMTP 尚未配置'
                    description='配置后可使用「测试发信」，并支持邮箱验证与密码重置邮件。'
                />
            )}
            {overview.mail.configured && (
                <Alert
                    type={overview.mail.email_verification === 'mandatory' ? 'warning' : 'success'}
                    showIcon
                    message={`SMTP 已配置：${overview.mail.from_email}（${overview.mail.host}:${overview.mail.port}）`}
                    description={overview.mail.email_verification === 'mandatory' ?
                        '当前为「强制邮箱验证」：新注册账号必须点开验证邮件才能登录。' :
                        '当前邮箱验证策略不会阻断登录。'}
                />
            )}
        </Space>
    );
}

export default OverviewTab;
