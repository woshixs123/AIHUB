// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 品牌与站点：站点名称 / 副标题 / 描述 + 导航栏 logo + 浏览器标签页图标。
// 名称与描述原本硬编码在 about()（对应 CVAT views.py::about 的硬编码全称），
// logo 对应 LOGO_FILENAME，图标对应构建产物 favicon.ico —— 现在都可运行时替换。

import React, { useCallback, useEffect, useState } from 'react';
import Card from 'antd/lib/card';
import Row from 'antd/lib/row';
import Col from 'antd/lib/col';
import Form from 'antd/lib/form';
import Input from 'antd/lib/input';
import Button from 'antd/lib/button';
import Upload from 'antd/lib/upload';
import Space from 'antd/lib/space';
import Tag from 'antd/lib/tag';
import Alert from 'antd/lib/alert';
import Typography from 'antd/lib/typography';
import message from 'antd/lib/message';
import { UploadOutlined, UndoOutlined } from '@ant-design/icons';

import { adminApi, AdminBranding, AdminSettings } from './api';

const { Text, Paragraph } = Typography;

function BrandingTab(): JSX.Element {
    const [siteForm] = Form.useForm();
    const [branding, setBranding] = useState<AdminBranding | null>(null);
    const [busy, setBusy] = useState(false);
    const [savingSite, setSavingSite] = useState(false);

    const reload = useCallback(async () => {
        try {
            const data: AdminBranding = await adminApi.branding();
            setBranding(data);
            const settings: AdminSettings = await adminApi.settings();
            siteForm.setFieldsValue({
                site_name: settings.values.site_name,
                site_short_name: settings.values.site_short_name,
                site_subtitle: settings.values.site_subtitle,
                site_description: settings.values.site_description,
            });
        } catch (err) {
            message.error((err as Error).message);
        }
    }, [siteForm]);

    useEffect(() => {
        reload();
    }, [reload]);

    const saveSite = useCallback(async (values: Record<string, unknown>) => {
        setSavingSite(true);
        try {
            await adminApi.saveSettings(values);
            message.success('站点信息已保存，刷新页面生效');
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setSavingSite(false);
        }
    }, []);

    const upload = useCallback(async (kind: 'logo' | 'favicon', file: File) => {
        setBusy(true);
        try {
            await adminApi.uploadBranding(kind, file);
            await reload();
            message.success(`${kind === 'logo' ? 'Logo' : '站点图标'}已更新，刷新页面即可看到`);
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setBusy(false);
        }
        return false;
    }, [reload]);

    const reset = useCallback(async (kind: 'logo' | 'favicon') => {
        setBusy(true);
        try {
            await adminApi.resetBranding(kind);
            await reload();
            message.success('已恢复默认');
        } catch (err) {
            message.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    }, [reload]);

    const renderCard = (
        kind: 'logo' | 'favicon',
        title: string,
        hint: string,
        accept: string,
        preview: JSX.Element,
        custom: boolean,
    ): JSX.Element => (
        <Card
            size='small'
            title={(
                <Space>
                    {title}
                    {custom ? <Tag color='blue'>自定义</Tag> : <Tag>出厂默认</Tag>}
                </Space>
            )}
            extra={custom && (
                <Button
                    size='small'
                    icon={<UndoOutlined />}
                    disabled={busy}
                    onClick={() => reset(kind)}
                >
                    恢复默认
                </Button>
            )}
        >
            <div className='cvat-admin-branding-preview'>{preview}</div>
            <Paragraph type='secondary' className='cvat-admin-hint'>{hint}</Paragraph>
            <Upload
                accept={accept}
                showUploadList={false}
                beforeUpload={(file) => {
                    upload(kind, file as File);
                    return false;
                }}
            >
                <Button icon={<UploadOutlined />} disabled={busy}>
                    选择文件上传
                </Button>
            </Upload>
        </Card>
    );

    return (
        <Space direction='vertical' size='middle' style={{ width: '100%' }}>
            <Card title='站点信息' size='small'>
                <Form form={siteForm} layout='vertical' onFinish={saveSite}>
                    <Row gutter={16}>
                        <Col xs={24} md={12}>
                            <Form.Item
                                name='site_name'
                                label='站点全称'
                                rules={[{ required: true, message: '填写站点全称' }]}
                                extra='用于「关于」弹窗与浏览器标题的语义来源'
                            >
                                <Input placeholder='Artificial Intelligence Hub' />
                            </Form.Item>
                        </Col>
                        <Col xs={24} md={12}>
                            <Form.Item name='site_short_name' label='站点短名' extra='用于邮件标题等短场景'>
                                <Input placeholder='AIHUB' />
                            </Form.Item>
                        </Col>
                    </Row>
                    <Form.Item name='site_subtitle' label='副标题'>
                        <Input placeholder='图片标注 · YOLO 训练 · 自动标注' />
                    </Form.Item>
                    <Form.Item name='site_description' label='站点描述'>
                        <Input.TextArea rows={3} maxLength={1024} showCount />
                    </Form.Item>
                    <Button type='primary' htmlType='submit' loading={savingSite}>
                        保存站点信息
                    </Button>
                </Form>
            </Card>

            <Alert
                type='info'
                showIcon
                message='图片改完立刻生效，不需要重启服务'
                description='地址带内容哈希，换图后不会命中浏览器缓存。上传的文件落在后端 data/branding/，不进版本库。'
            />

            <Row gutter={[16, 16]}>
                <Col xs={24} lg={12}>
                    {renderCard(
                        'logo',
                        '导航栏 Logo',
                        '建议 SVG（矢量不失真）或透明 PNG；高度 15~32px、宽度不超过 128px。与 CVAT 的 logo.svg 同尺寸（80×15）时，标题栏间距最贴合。',
                        '.svg,.png',
                        branding ? (
                            <img
                                src={branding.logo_url}
                                alt='当前 Logo'
                                style={{ maxHeight: 40, maxWidth: 100 }}
                            />
                        ) : <Text type='secondary'>加载中…</Text>,
                        !!branding?.logo_custom,
                    )}
                </Col>
                <Col xs={24} lg={12}>
                    {renderCard(
                        'favicon',
                        '浏览器标签页图标',
                        '建议 32×32 的方形图；支持 SVG / PNG / ICO。标签页图标是正方形，不要直接放长条形字标。',
                        '.svg,.png,.ico',
                        branding ? (
                            <img
                                src={branding.favicon_url}
                                alt='当前站点图标'
                                style={{ width: 32, height: 32, objectFit: 'contain' }}
                            />
                        ) : <Text type='secondary'>加载中…</Text>,
                        !!branding?.favicon_custom,
                    )}
                </Col>
            </Row>
        </Space>
    );
}

export default BrandingTab;
