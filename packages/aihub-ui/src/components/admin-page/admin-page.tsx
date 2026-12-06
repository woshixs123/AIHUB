// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 管理后台外壳。
// 布局参考 Snipe-IT 那类服务端渲染后台的组织方式：左侧固定分组菜单 + 右侧内容区，
// 但组件全部用 antd，样式变量复用主站的 base.scss，避免出现第二套视觉体系。
// 页面本身由 /admin 路由独立渲染（不套主站 Header），入口在用户菜单里，
// 用 window.open('/admin', '_blank') 另开标签页——与 CVAT 的 Admin page 一致。

import './styles.scss';
import React, { useCallback, useEffect, useState } from 'react';
import { useHistory } from 'react-router';
import { useSelector } from 'react-redux';
import { shallowEqual } from 'utils/redux';
import Layout from 'antd/lib/layout';
import Menu from 'antd/lib/menu';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Typography from 'antd/lib/typography';
import Result from 'antd/lib/result';
import Spin from 'antd/lib/spin';
import {
    DashboardOutlined,
    PictureOutlined,
    MailOutlined,
    TeamOutlined,
    HistoryOutlined,
    ArrowLeftOutlined,
} from '@ant-design/icons';

import { CombinedState } from 'reducers';
import { adminApi, AdminOverview } from './api';
import OverviewTab from './overview-tab';
import BrandingTab from './branding-tab';
import MailTab from './mail-tab';
import AccountTab from './account-tab';
import AuditTab from './audit-tab';

const { Text, Title } = Typography;

const TABS = [
    { key: 'overview', label: '概览', icon: <DashboardOutlined /> },
    { key: 'branding', label: '品牌与站点', icon: <PictureOutlined /> },
    { key: 'mail', label: '邮件服务', icon: <MailOutlined /> },
    { key: 'account', label: '账号与权限', icon: <TeamOutlined /> },
    { key: 'audit', label: '审计日志', icon: <HistoryOutlined /> },
];

function AdminPage(): JSX.Element {
    const history = useHistory();
    const user = useSelector((state: CombinedState) => state.auth.user, shallowEqual);
    const [active, setActive] = useState<string>(() => {
        const hash = window.location.hash.replace('#', '');
        return TABS.some((tab) => tab.key === hash) ? hash : 'overview';
    });
    const [overview, setOverview] = useState<AdminOverview | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');

    const isStaff = !!user?.isStaff;

    const refreshOverview = useCallback(async () => {
        if (!isStaff) {
            setLoading(false);
            return;
        }
        setLoading(true);
        try {
            setOverview(await adminApi.overview());
            setError('');
        } catch (err) {
            setError((err as Error).message);
        } finally {
            setLoading(false);
        }
    }, [isStaff]);

    useEffect(() => {
        refreshOverview();
    }, [refreshOverview]);

    const switchTab = useCallback((key: string) => {
        setActive(key);
        window.location.hash = key;
    }, []);

    if (!isStaff) {
        return (
            <Result
                status='403'
                title='需要管理员权限'
                subTitle='当前账号不是超级管理员，无法进入管理后台。'
                extra={(
                    <Button type='primary' onClick={() => history.push('/tasks')}>
                        返回 AIHUB
                    </Button>
                )}
            />
        );
    }

    if (loading && !overview) {
        return <Spin size='large' fullscreen tip='加载中...' />;
    }

    if (error && !overview) {
        return (
            <Result
                status='warning'
                title='无法加载后台数据'
                subTitle={error}
                extra={<Button onClick={refreshOverview}>重试</Button>}
            />
        );
    }

    return (
        <Layout className='cvat-admin-page'>
            <Layout.Sider className='cvat-admin-sider' width={216} theme='light'>
                <div className='cvat-admin-brand'>
                    <Title level={5}>管理后台</Title>
                    <Text type='secondary'>
                        {overview?.app_name}
                        {' '}
                        v
                        {overview?.version}
                    </Text>
                </div>
                <Menu
                    mode='inline'
                    selectedKeys={[active]}
                    onClick={({ key }) => switchTab(key)}
                    items={TABS.map((tab) => ({ key: tab.key, icon: tab.icon, label: tab.label }))}
                />
                <div className='cvat-admin-sider-footer'>
                    <Button
                        type='link'
                        icon={<ArrowLeftOutlined />}
                        onClick={() => {
                            // 这个标签页是 window.open 开的，能关就关；不能关就回主站
                            if (window.opener) {
                                window.close();
                            } else {
                                history.push('/tasks');
                            }
                        }}
                    >
                        返回 AIHUB
                    </Button>
                </div>
            </Layout.Sider>
            <Layout.Content className='cvat-admin-content'>
                <div className='cvat-admin-content-inner'>
                    {active === 'overview' && (
                        <OverviewTab overview={overview as AdminOverview} onRefresh={refreshOverview} />
                    )}
                    {active === 'branding' && <BrandingTab />}
                    {active === 'mail' && <MailTab onChanged={refreshOverview} />}
                    {active === 'account' && <AccountTab overview={overview as AdminOverview} onChanged={refreshOverview} />}
                    {active === 'audit' && <AuditTab />}
                </div>
                <Space className='cvat-admin-footer'>
                    <Text type='secondary'>所有后台写操作都会记入审计日志</Text>
                </Space>
            </Layout.Content>
        </Layout>
    );
}

export default AdminPage;
