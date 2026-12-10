// 基座模型下拉：分组列出所有 YOLO 权重，已下载的显示绿色勾，未下载的显示下载按钮。
//
// 数据源 GET /api/trainings/base-models（见 services/base_models.py 的静态目录）。
// 为什么不用 antd 的 Select + optionRender 之外的东西：项目里没有别的表格型下拉，
// 这样最省事，且全是 antd（禁止第三方）。

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import Select from 'antd/lib/select';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Text from 'antd/lib/typography/Text';
import message from 'antd/lib/message';
import { CheckCircleFilled, DownloadOutlined } from '@ant-design/icons';
import { getCore } from 'cvat-core-wrapper';
import { BaseModelItem } from '../trainings-page/types';

const core = getCore();

interface Props {
    value?: string;
    onChange?: (value: string) => void;
    disabled?: boolean;
}

function formatSize(bytes: number | null): string {
    if (!bytes) return '';
    const mb = bytes / (1024 * 1024);
    return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb.toFixed(0)} MB`;
}

export default function ModelSelect(props: Readonly<Props>): JSX.Element {
    const { value, onChange, disabled } = props;
    const { t } = useTranslation();
    const [items, setItems] = useState<BaseModelItem[]>([]);
    const [downloading, setDownloading] = useState<string | null>(null);

    const load = useCallback(async () => {
        try {
            const res = await core.server.request('/api/trainings/base-models', {}) as {
                data?: { items?: BaseModelItem[] };
            };
            setItems(res.data?.items ?? []);
        } catch (error) {
            message.error(t('Failed to load the base models: {{error}}', {
                error: (error as Error).message,
            }));
        }
    }, [t]);

    useEffect(() => {
        load();
    }, [load]);

    const download = useCallback(async (name: string) => {
        setDownloading(name);
        try {
            await core.server.request(`/api/trainings/base-models/${name}/download`, {
                method: 'POST',
            });
            setItems((previous) => previous.map((item) => (
                item.name === name ? { ...item, available: true } : item
            )));
            message.success(t('The weights have been downloaded: {{name}}', { name }));
        } catch (error) {
            message.error((error as Error).message);
        } finally {
            setDownloading(null);
        }
    }, [t]);

    const options = useMemo(() => {
        const families = new Map<string, BaseModelItem[]>();
        items.forEach((item) => {
            const list = families.get(item.family) ?? [];
            list.push(item);
            families.set(item.family, list);
        });
        return Array.from(families.entries()).map(([family, list]) => ({
            label: family,
            title: family,
            options: list.map((item) => ({
                value: item.name,
                label: item.label,
                title: `${item.label} · ${item.name}`,
                item,
            })),
        }));
    }, [items]);

    return (
        <Select
            showSearch
            optionFilterProp='label'
            style={{ width: '100%' }}
            disabled={disabled}
            value={value || undefined}
            onChange={onChange}
            placeholder={t('Select a base model')}
            options={options}
            optionRender={(option) => {
                const item = (option.data as unknown as { item?: BaseModelItem }).item;
                if (!item) return option.label;
                return (
                    <Space size={8} className='cvat-model-select-option'>
                        <Text>{item.label}</Text>
                        <Text type='secondary'>{item.task === 'segment' ? t('Segment') : t('Detect')}</Text>
                        {item.builtin && <Text type='secondary'>{t('Built-in')}</Text>}
                        <span style={{ flexGrow: 1 }} />
                        {item.available ? (
                            <CheckCircleFilled style={{ color: '#52c41a' }} />
                        ) : (
                            <Button
                                type='link'
                                size='small'
                                loading={downloading === item.name}
                                icon={<DownloadOutlined />}
                                // 阻止冒泡：点下载按钮不该顺带把这一项选上/关掉下拉
                                onClick={(event) => {
                                    event.stopPropagation();
                                    event.preventDefault();
                                    download(item.name);
                                }}
                            >
                                {formatSize(item.size_bytes) || t('Download')}
                            </Button>
                        )}
                    </Space>
                );
            }}
        />
    );
}
