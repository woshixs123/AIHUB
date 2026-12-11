// 训练列表项：横条卡片，结构照 requests-page/request-card.tsx。
//
// 左边三分之一（span=12）：训练名 + 状态标签，下面两行是「项目 · 基座权重」和
// 「开始于 / 结束于」；右边（span=10）：状态文案 + 渐变进度条 + 百分比 + mAP50，
// 最右边「...」按钮把全部动作收起来（日志 / 下载 pt / 导出 onnx / 取消 / 删除）。
//
// 之前是 ResourceCard 四列网格 + 标题栏挂四个按钮，问题有两个：卡片里没有封面可放，
// 预览区只能塞进度条，四列下按钮挤成两行；动作越加越多时更没法看。请求页那种横条
// 天生适合「一条任务 + 一条进度」，与训练列表是同一种东西。

import React from 'react';
import { useTranslation } from 'react-i18next';
import dayjs from 'dayjs';
import Card from 'antd/lib/card';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import Progress from 'antd/lib/progress';
import Button from 'antd/lib/button';
import Dropdown from 'antd/lib/dropdown';
import Menu from 'antd/lib/menu';
import { Col, Row } from 'antd/lib/grid';
import { MoreOutlined } from '@ant-design/icons';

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

// 与训练任务类型一一对应（见 services/training.py::SUPPORTED_TASKS）
const TASK_LABEL: Record<string, string> = {
    detect: markKey('Detect'),
    segment: markKey('Segment'),
    obb: markKey('Oriented boxes'),
};

export function formatDuration(seconds: number | null | undefined): string {
    if (!seconds || seconds < 0) return '—';
    if (seconds < 60) return i18n.t('{{seconds}} s', { seconds });
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return i18n.t('{{minutes}} min {{seconds}} s', { minutes, seconds: seconds % 60 });
    return i18n.t('{{hours}} h {{minutes}} min', { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

function formatDate(value: string | null | undefined): string {
    // 不用 dayjs 的 'MMM Do YY'：中文 locale 下会拼成「12月 11日 26」，既不像日期
    // 也不像时间。这里用无歧义的写法，中英文都读得通。
    return value ? dayjs(value).format('YYYY-MM-DD HH:mm') : '—';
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
    const percent = run.status === 'finished' ? 100 : Math.round((run.progress || 0) * 100);
    const taskLabel = TASK_LABEL[run.config.task ?? 'detect'] ?? TASK_LABEL.detect;

    // 菜单项按状态裁剪：能点的才出现，不能点的写成 disabled 并留在原位，
    // 这样用户不会因为「按钮忽然消失」而以为卡了。
    const menuItems = [
        {
            key: 'log',
            label: t('Log'),
            onClick: () => onLog(run),
        },
        {
            key: 'weights',
            label: t('Download pt'),
            disabled: !run.has_weights,
            onClick: () => onDownloadWeights(run),
        },
        {
            key: 'onnx',
            label: t('Export onnx'),
            disabled: run.status !== 'finished' || exporting,
            onClick: () => onExportOnnx(run),
        },
        {
            key: 'cancel',
            label: t('Cancel'),
            disabled: !active,
            onClick: () => onCancel(run),
        },
        { type: 'divider' as const },
        {
            key: 'delete',
            label: t('Delete'),
            danger: true,
            disabled: active,
            onClick: () => onDelete(run),
        },
    ];

    return (
        <Card className='cvat-training-row' onClick={() => onOpen(run)}>
            <Row justify='space-between'>
                <Col span={12}>
                    <Row gutter={8} align='middle'>
                        <Col className='cvat-training-row-name'>
                            <Text ellipsis={{ tooltip: run.name }} strong>{run.name}</Text>
                        </Col>
                        <Col>
                            <Tag color={meta.color}>{t(meta.text)}</Tag>
                        </Col>
                    </Row>
                    <Row>
                        <Text type='secondary' ellipsis>
                            {t('{{project}} · {{model}} · {{task}}', {
                                project: run.project_name || t('Project #{{id}}', { id: run.project_id }),
                                model: run.base_model || '—',
                                task: t(taskLabel),
                            })}
                        </Text>
                    </Row>
                    <Row>
                        <Text type='secondary' ellipsis={{ tooltip: t('Started by {{date}}', { date: formatDate(run.started_at || run.created_at) }) }}>
                            {t('Started by {{date}}', { date: formatDate(run.started_at || run.created_at) })}
                        </Text>
                    </Row>
                    <Row>
                        <Text type='secondary'>
                            {run.status === 'finished'
                                ? t('Finished on {{date}}', { date: formatDate(run.ended_at) })
                                : t('Created {{date}}', { date: formatDate(run.created_at) })}
                        </Text>
                    </Row>
                </Col>

                <Col span={12} className='cvat-training-row-progress-wrapper'>
                    {/* 右栏用 flex 而不是 24 栅格：进度条要吃掉剩余宽度，三点按钮固定宽度，
                        用栅格算 span 会在窄屏上把按钮顶到卡片边缘外 */}
                    <Row gutter={16} align='middle' wrap={false}>
                        <Col flex='auto' style={{ minWidth: 0 }}>
                            <Row>
                                <Text type='secondary' ellipsis={{ tooltip: run.message }}>
                                    {run.message || t(meta.text)}
                                </Text>
                            </Row>
                            <Row className='cvat-training-row-progress' align='middle' wrap={false}>
                                <Col flex='auto' style={{ minWidth: 0 }}>
                                    <Progress
                                        percent={percent}
                                        strokeColor={{ from: '#108ee9', to: '#87d068' }}
                                        showInfo={false}
                                        strokeWidth={5}
                                        size='small'
                                        status={active ? 'active' : 'normal'}
                                    />
                                </Col>
                                <Col className='cvat-training-row-percent'>
                                    {`${percent}%`}
                                </Col>
                            </Row>
                            <Row>
                                <Text type='secondary' ellipsis>
                                    {t('{{epoch}} / {{epochs}} epochs · mAP50 {{map50}} · {{duration}}', {
                                        epoch: epoch || 0,
                                        epochs: totalEpochs || '?',
                                        map50: map50 == null ? '—' : Number(map50).toFixed(3),
                                        duration: active
                                            ? formatDuration(Math.floor(
                                                (Date.now() - new Date(run.started_at || run.created_at).getTime()) / 1000,
                                            ))
                                            : formatDuration(run.duration_seconds),
                                    })}
                                </Text>
                            </Row>
                        </Col>
                        <Col flex='none' className='cvat-training-row-actions'>
                            <Dropdown
                                trigger={['click']}
                                menu={{ items: menuItems }}
                            >
                                <Button
                                    type='link'
                                    size='middle'
                                    className='cvat-training-row-actions-button cvat-actions-menu-button'
                                    icon={<MoreOutlined className='cvat-menu-icon' />}
                                    // 点「...」不该把详情弹窗也带出来
                                    onClick={(event) => event.stopPropagation()}
                                />
                            </Dropdown>
                        </Col>
                    </Row>
                </Col>
            </Row>
        </Card>
    );
}
