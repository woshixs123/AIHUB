// 训练卡片。结构照 models-page/deployed-model-item.tsx：ResourceCard + 详情弹窗。
// 卡片不放封面图（训练没有「首帧」这种东西），预览区改成状态色带 + 进度条。

import React from 'react';
import { useTranslation } from 'react-i18next';
import dayjs from 'dayjs';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import Button from 'antd/lib/button';
import Progress from 'antd/lib/progress';
import Dropdown from 'antd/lib/dropdown';
import Menu from 'antd/lib/menu';
import Space from 'antd/lib/space';
import { MoreOutlined } from '@ant-design/icons';

import ResourceCard from 'components/common/resource-card';
import i18n from 'i18n';
import { markKey } from 'i18n/mark-key';
import { TrainingRun, TrainingStatus, isActive } from './types';

// 渲染处是 t(meta.text)，参数非字面量 → 用 markKey 标记，门禁才校验得到。
const STATUS_META: Record<TrainingStatus, { text: string; color: string }> = {
    queued: { text: markKey('Queued'), color: 'default' },
    running: { text: markKey('Training'), color: 'processing' },
    finished: { text: markKey('Completed'), color: 'success' },
    failed: { text: markKey('Failed'), color: 'error' },
};

export function formatDuration(seconds: number | null | undefined): string {
    if (!seconds || seconds < 0) return '—';
    if (seconds < 60) return i18n.t('{{seconds}} s', { seconds });
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return i18n.t('{{minutes}} min {{seconds}} s', { minutes, seconds: seconds % 60 });
    return i18n.t('{{hours}} h {{minutes}} min', { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

interface Props {
    run: TrainingRun;
    onOpen: (run: TrainingRun) => void;
    onLog: (run: TrainingRun) => void;
    onCancel: (run: TrainingRun) => void;
    onExportOnnx: (run: TrainingRun) => void;
    onDownloadWeights: (run: TrainingRun) => void;
    onDelete: (run: TrainingRun) => void;
    exporting: boolean;
}

export default function TrainingItem(props: Readonly<Props>): JSX.Element {
    const {
        run, onOpen, onLog, onCancel, onExportOnnx, onDownloadWeights, onDelete, exporting,
    } = props;
    const { t } = useTranslation();

    const cancelled = run.status === 'failed' && run.cancelled;
    const meta = cancelled ? { text: markKey('Cancelled'), color: 'default' } : STATUS_META[run.status];
    const epoch = (run.metrics?.epoch as number | undefined) ?? 0;
    const totalEpochs = (run.metrics?.epochs as number | undefined) ?? run.config.epochs ?? 0;
    const map50 = run.metrics?.mAP50;
    const active = isActive(run);

    const menu = (
        <Menu
            items={[
                {
                    key: 'delete',
                    label: t('Delete'),
                    danger: true,
                    disabled: active,
                    onClick: () => onDelete(run),
                },
            ]}
        />
    );

    const stop = (event: React.MouseEvent, action: () => void): void => {
        // 卡片本身点击 = 打开详情，按钮不该顺带把详情也打开
        event.stopPropagation();
        action();
    };

    return (
        <ResourceCard
            id={run.id}
            preview={(
                <div className={`cvat-training-item-preview cvat-training-item-preview-${cancelled ? 'failed' : run.status}`}>
                    <Tag color={meta.color}>{t(meta.text)}</Tag>
                    <Progress
                        percent={Math.round((run.progress || 0) * 100)}
                        size='small'
                        showInfo={false}
                        status={active ? 'active' : 'normal'}
                    />
                    <Text type='secondary' className='cvat-training-item-epoch'>
                        {t('{{epoch}} / {{epochs}} epochs', {
                            epoch: epoch || 0,
                            epochs: totalEpochs || '?',
                        })}
                    </Text>
                </div>
            )}
            tags={[
                { key: 'model', content: run.base_model || '—' },
                { key: 'task', content: run.config.task === 'segment' ? t('Segment') : t('Detect') },
            ]}
            title={(
                <>
                    <Text ellipsis={{ tooltip: run.name }} className='cvat-training-item-title'>
                        {run.name}
                    </Text>
                    <Space size={2} wrap className='cvat-training-item-actions'>
                        <Button type='link' size='small' onClick={(event) => stop(event, () => onLog(run))}>
                            {t('Log')}
                        </Button>
                        {run.has_weights && (
                            <Button
                                type='link'
                                size='small'
                                onClick={(event) => stop(event, () => onDownloadWeights(run))}
                            >
                                {t('Download pt')}
                            </Button>
                        )}
                        {run.status === 'finished' && (
                            <Button
                                type='link'
                                size='small'
                                loading={exporting}
                                onClick={(event) => stop(event, () => onExportOnnx(run))}
                            >
                                {t('Export onnx')}
                            </Button>
                        )}
                        {active && (
                            <Button
                                type='link'
                                size='small'
                                danger
                                onClick={(event) => stop(event, () => onCancel(run))}
                            >
                                {t('Cancel')}
                            </Button>
                        )}
                    </Space>
                </>
            )}
            descriptions={[
                {
                    label: t('Project'),
                    value: run.project_name || t('Project #{{id}}', { id: run.project_id }),
                },
                {
                    label: t('Data'),
                    value: t('{{frames}} frames · {{classes}} classes', {
                        frames: run.config.frames ?? '?',
                        classes: run.config.classes?.length ?? '?',
                    }),
                },
                {
                    label: t('Settings'),
                    value: t('{{epochs}} epochs · {{imgsz}}px · batch {{batch}}', {
                        epochs: run.config.epochs ?? '?',
                        imgsz: run.config.imgsz ?? '?',
                        batch: run.config.batch ?? '?',
                    }),
                },
                {
                    label: 'mAP50',
                    value: map50 == null ? '—' : Number(map50).toFixed(3),
                },
                {
                    label: t('Duration'),
                    value: active
                        ? formatDuration(Math.floor((Date.now() - new Date(run.started_at || run.created_at).getTime()) / 1000))
                        : formatDuration(run.duration_seconds),
                },
                {
                    label: t('Created'),
                    value: dayjs(run.created_at).fromNow(),
                },
            ]}
            contentClassName='cvat-training-item-description'
            menu={(
                <Dropdown overlay={menu} trigger={['click']}>
                    <Button
                        className='cvat-training-details-button cvat-actions-menu-button'
                        type='text'
                        icon={<MoreOutlined />}
                    />
                </Dropdown>
            )}
            className='cvat-training-item-card'
            onClick={() => onOpen(run)}
        />
    );
}
