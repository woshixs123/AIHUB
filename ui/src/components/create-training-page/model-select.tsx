// 基座模型下拉：按家族分组列出全部 YOLO 权重，左边名字右边状态。
//
// 数据源 GET /api/trainings/base-models（见 services/base_models.py 的静态目录：
// 7 个家族 × 检测/分割/姿态/旋转框/分类 = 98 项）。
//
// 排版刻意做成「左名字，右绿勾/蓝下载」，与 CVAT 列表项的口径一致：
// 不加任务徽标、不写「系统内置」——名字里的 -seg/-pose/-obb/-cls 已经把任务说清楚了，
// 内置与否看的是有没有绿勾（内置权重随系统预热，开箱就是绿的）。
//
// pose / classify 现在置灰：数据集导出还没有这两种格式，选下去必然 400
// （服务端 training.create_run 也会拒，见 SUPPORTED_TASKS）。

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import Select from 'antd/lib/select';
import Button from 'antd/lib/button';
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

// 与 server/app/services/training.py::SUPPORTED_TASKS 保持一致
const TRAINABLE_TASKS = new Set(['detect', 'segment', 'obb', 'classify', 'pose']);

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
                title: item.label,
                item,
                disabled: item.trainable === false || !TRAINABLE_TASKS.has(item.task),
            })),
        }));
    }, [items]);

    return (
        <Select
            className='cvat-model-select'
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
                const trainable = item.trainable !== false && TRAINABLE_TASKS.has(item.task);
                return (
                    <div className='cvat-model-select-option'>
                        <Text className='cvat-model-select-option-name'>{item.label}</Text>
                        {!trainable && (
                            <Text type='secondary' className='cvat-model-select-option-hint'>
                                {t('Not supported yet')}
                            </Text>
                        )}
                        <span className='cvat-model-select-option-spacer' />
                        {
                            // 不可训练的任务（pose / cls）不给下载入口：下完也选不了，
                            // 只会让人以为「下完就能训」
                            trainable && (item.available ? (
                                <CheckCircleFilled className='cvat-model-select-option-check' />
                            ) : (
                                <Button
                                    type='link'
                                    size='small'
                                    className='cvat-model-select-option-download'
                                    loading={downloading === item.name}
                                    icon={<DownloadOutlined />}
                                    // 选项行只需一个下载图标，体积/“Download”字样会把这一行撑乱；
                                    // 文字留给 title，鼠标悬停仍能知道含义。
                                    title={t('Download')}
                                    aria-label={t('Download')}
                                    // 阻止冒泡：点下载按钮不该顺带把这一项选上、也不该关掉下拉
                                    onClick={(event) => {
                                        event.stopPropagation();
                                        event.preventDefault();
                                        download(item.name);
                                    }}
                                />
                            ))
                        }
                    </div>
                );
            }}
        />
    );
}
