// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 邮件服务：SMTP 连接、发件人、邮箱验证策略、测试发信。
// 对应 CVAT 的 EMAIL_* 与 ACCOUNT_EMAIL_VERIFICATION（原本只能改 settings 并重启）。

import React, { useCallback, useEffect, useState } from 'react';
import Card from 'antd/lib/card';
import Form from 'antd/lib/form';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Select from 'antd/lib/select';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Alert from 'antd/lib/alert';
import Divider from 'antd/lib/divider';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';

import { adminApi, AdminSettings } from './api';

const { Text, Paragraph } = Typography;

interface Props {
    onChanged?: () => void;
}

function MailTab(props: Props): JSX.Element {
    const { onChanged } = props;
    const [form] = Form.useForm();
    const [settings, setSettings] = useState<AdminSettings | null>(null);
    const [saving, setSaving] = useState(false);
    const [testing, setTesting] = useState(false);
    const [testTo, setTestTo] = useState('');

    const apply = useCallback((data: AdminSettings) => {
        setSettings(data);
        form.setFieldsValue({
            smtp_host: data.values.smtp_host,
            smtp_port: data.values.smtp_port,
            smtp_security: data.values.smtp_security,
            smtp_username: data.values.smtp_username,
            smtp_password: '',
            smtp_from_email: data.values.smtp_from_email,
            smtp_from_name: data.values.smtp_from_name,
            email_verification: data.values.email_verification,
        });
    }, [form]);

    useEffect(() => {
        adminApi.settings().then(apply).catch((err) => message.error((err as Error).message));
    }, [apply]);

    const save = useCallback(async (values: Record<string, unknown>) => {
        setSaving(true);
        try {
            const payload = { ...values };
            // 密码留空表示「不修改」，传 null 让后端跳过；要清除得单独点按钮
            if (!payload.smtp_password) {
                payload.smtp_password = null;
            }
            apply(await adminApi.saveSettings(payload));
            message.success('已保存');
            onChanged?.();
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setSaving(false);
        }
    }, [apply, onChanged]);

    const clearPassword = useCallback(async () => {
        setSaving(true);
        try {
            apply(await adminApi.saveSettings({ smtp_password: '' }));
            message.success('已清除保存的密码');
            onChanged?.();
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setSaving(false);
        }
    }, [apply, onChanged]);

    const sendTest = useCallback(async () => {
        if (!testTo.trim()) {
            message.warning('先填收件人邮箱');
            return;
        }
        setTesting(true);
        try {
            const result = await adminApi.testMail(testTo.trim());
            message.success(result.detail);
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setTesting(false);
        }
    }, [testTo]);

    const passwordSet = !!settings?.secret_set.smtp_password;

    return (
        <Form form={form} layout='vertical' onFinish={save} style={{ maxWidth: 720 }}>
            <Space direction='vertical' size='middle' style={{ width: '100%' }}>
                <Alert
                    type='info'
                    showIcon
                    message='SMTP 用于发送邮箱验证与密码重置邮件'
                    description='CVAT 默认关闭邮件（EMAIL_BACKEND = None），需要时通过 settings 打开；这里改成界面配置，保存即生效。密码加密存储，页面上不回显。'
                />

                <Card title='服务器' size='small'>
                    <Space size='middle' align='start' wrap>
                        <Form.Item name='smtp_host' label='SMTP 服务器' rules={[{ required: true, message: '填写 SMTP 地址' }]}>
                            <Input placeholder='smtp.example.com' style={{ width: 260 }} />
                        </Form.Item>
                        <Form.Item name='smtp_port' label='端口' rules={[{ required: true, message: '填写端口' }]}>
                            <InputNumber min={1} max={65535} style={{ width: 110 }} />
                        </Form.Item>
                        <Form.Item name='smtp_security' label='加密方式'>
                            <Select style={{ width: 170 }}>
                                <Select.Option value='starttls'>STARTTLS（587）</Select.Option>
                                <Select.Option value='ssl'>SSL/TLS（465）</Select.Option>
                                <Select.Option value='none'>不加密（25）</Select.Option>
                            </Select>
                        </Form.Item>
                    </Space>
                    <Space size='middle' align='start' wrap>
                        <Form.Item name='smtp_username' label='登录账号'>
                            <Input placeholder='通常是完整邮箱' style={{ width: 260 }} autoComplete='off' />
                        </Form.Item>
                        <Form.Item
                            name='smtp_password'
                            label={passwordSet ? '登录密码（已配置，留空不修改）' : '登录密码'}
                        >
                            <Input.Password
                                placeholder={passwordSet ? '••••••••' : '邮箱密码或授权码'}
                                style={{ width: 260 }}
                                autoComplete='new-password'
                            />
                        </Form.Item>
                        {passwordSet && (
                            <Form.Item label=' '>
                                <Button danger onClick={clearPassword} disabled={saving}>
                                    清除密码
                                </Button>
                            </Form.Item>
                        )}
                    </Space>
                </Card>

                <Card title='发件人' size='small'>
                    <Space size='middle' align='start' wrap>
                        <Form.Item
                            name='smtp_from_email'
                            label='发件人地址'
                            rules={[{ required: true, type: 'email', message: '填写有效的邮箱地址' }]}
                        >
                            <Input placeholder='noreply@example.com' style={{ width: 260 }} />
                        </Form.Item>
                        <Form.Item name='smtp_from_name' label='发件人名称'>
                            <Input placeholder='AIHUB' style={{ width: 200 }} />
                        </Form.Item>
                    </Space>
                </Card>

                <Card title='邮箱验证策略' size='small'>
                    <Form.Item
                        name='email_verification'
                        label='对应 CVAT 的 ACCOUNT_EMAIL_VERIFICATION'
                        extra='none：注册即用；optional：可验证但不阻断；mandatory：必须验证邮箱才能登录（需先配好 SMTP）'
                    >
                        <Select style={{ width: 280 }}>
                            <Select.Option value='none'>关闭（none，CVAT 默认）</Select.Option>
                            <Select.Option value='optional'>可选（optional）</Select.Option>
                            <Select.Option value='mandatory'>强制（mandatory）</Select.Option>
                        </Select>
                    </Form.Item>
                </Card>

                <Space>
                    <Button type='primary' htmlType='submit' loading={saving}>
                        保存
                    </Button>
                </Space>

                <Divider />

                <Card title='测试发信' size='small'>
                    <Paragraph type='secondary'>
                        保存配置后点这里发一封测试邮件，能收到就说明账号密码、加密方式、发件人都对。
                    </Paragraph>
                    <Space>
                        <Input
                            placeholder='收件人邮箱'
                            value={testTo}
                            onChange={(event) => setTestTo(event.target.value)}
                            style={{ width: 260 }}
                        />
                        <Button onClick={sendTest} loading={testing}>
                            发送测试邮件
                        </Button>
                    </Space>
                    {!settings?.values.smtp_host && (
                        <Text type='secondary'>（当前还没填 SMTP 服务器，发不出去）</Text>
                    )}
                </Card>
            </Space>
        </Form>
    );
}

export default MailTab;
