// 训练列表项：逐段照 requests-page/request-card.tsx 的横条卡片。
//
// 对齐点（用户要求「严格像请求卡片」）：
// - 卡片本身：高 12 个格、左右各留一格、1px 边框、圆角、hover 阴影
// - 左栏 span=12：第一行「项目链接 + 训练名 + 状态标签」，下面两行时间，
//   时间格式与请求页**完全相同**（`MMM Do YY, H:mm`）
// - 右栏 span=10：message、渐变进度条 + 百分比（18/2 栅格）、一行补充信息
// - 最右 slot=3 只放「...」按钮，所有动作在菜单里
// - 卡片本身打开训练详情，下载与取消/删除操作留在三点菜单里
//
// 与请求页唯一的结构差异：请求页第二行是 `Finished on {{date}}` / `Expires on`，
// 训练没有过期时间，用「已完成于 / 创建于」占同一位置。

import React from 'react';
import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import dayjs from 'dayjs';
import Card from 'antd/lib/card';
import Text from 'antd/lib/typography/Text';
import Progress from 'antd/lib/progress';
import Button from 'antd/lib/button';
import Dropdown, { DropdownProps } from 'antd/lib/dropdown';
import type { MenuProps } from 'antd/lib/menu';
import notification from 'antd/lib/notification';
import { getCore, User } from 'cvat-core-wrapper';
import { useDropdownEditField } from 'utils/hooks';
import { CVATMenuEditLabel } from 'components/common/cvat-menu-edit-label';
import UserSelector from 'components/task-page/user-selector';
import { Col, Row } from 'antd/lib/grid';
import { MoreOutlined } from '@ant-design/icons';
import { BaseType } from 'antd/lib/typography/Base';

import i18n from 'i18n';
import { markKey } from 'i18n/mark-key';
import { TrainingRun, TrainingStatus, isActive } from './types';

// 状态文案只在右栏消息为空时兜底（请求卡也是这样：状态靠 StatusMessage 表达，
// 左栏不挂标签）。value 存 i18n key，渲染处 t()。
export function phaseLabel(run: TrainingRun): string {
    if (run.status === 'queued') return run.message || i18n.t('Queued');
    if (run.status !== 'running') return '';
    switch (run.phase) {
        case 'preparing': return i18n.t('Preparing dataset');
        case 'starting': return i18n.t('Starting training');
        case 'stopping': return i18n.t('Cancelling training');
        case 'finalizing': return i18n.t('Finalizing training');
        default: return '';
    }
}

const STATUS_TEXT: Record<TrainingStatus, string> = {
    queued: markKey('Queued'),
    running: markKey('Training'),
    finished: markKey('Completed'),
    failed: markKey('Failed'),
};

// 与训练任务类型一一对应（见 services/training.py::SUPPORTED_TASKS）
const TASK_LABEL: Record<string, string> = {
    detect: markKey('Detect'),
    segment: markKey('Segment'),
    obb: markKey('Oriented boxes'),
    pose: markKey('Pose estimation'),
    classify: markKey('Classification'),
};

// 首列（训练名）宽度。请求卡首列是 8/24，但那边放的是「Export」这类短词，
// 训练名由用户输入、通常更长，给到 10/24；项目链接紧随其后。
const nameDimensions = {
    xs: 12,
    sm: 12,
    md: 10,
    lg: 10,
    xl: 10,
    xxl: 9,
};

export function formatDuration(seconds: number | null | undefined): string {
    if (!seconds || seconds < 0) return '—';
    if (seconds < 60) return i18n.t('{{seconds}} s', { seconds });
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return i18n.t('{{minutes}} min {{seconds}} s', { minutes, seconds: seconds % 60 });
    return i18n.t('{{hours}} h {{minutes}} min', { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

// 与 requests-page/request-card.tsx::constructTimestamps 同一个格式串。
// 中文 locale 下 dayjs 会拼成「12月 11日 26, 4:02」——两页完全一致是有意为之，
// 要改就两个页面一起改（用户要求训练卡与请求卡对齐）。
function formatDate(value: string | null | undefined): string {
    return value ? dayjs(value).format('MMM Do YY, H:mm') : '—';
}

function renderEllipsisText(text: string, type?: BaseType): JSX.Element {
    return (
        <Text ellipsis={{ tooltip: text }} type={type}>
            {text}
        </Text>
    );
}

// 时间两行，逐条照请求卡的 constructTimestamps（训练没有「过期」概念）
function constructTimestamps(run: TrainingRun): JSX.Element {
    const started = formatDate(run.started_at);
    const finished = formatDate(run.ended_at);
    const created = formatDate(run.created_at);
    const owner = run.owner?.username || '';
    const startedBy = i18n.t('Started by {{owner}} on {{date}}', { owner, date: started });
    const enqueuedBy = i18n.t('Enqueued by {{owner}} on {{date}}', { owner, date: created });

    switch (run.status) {
        case 'finished':
            return (
                <>
                    <Row>{renderEllipsisText(startedBy, 'secondary')}</Row>
                    <Row>
                        <Text type='secondary'>{i18n.t('Finished on {{date}}', { date: finished })}</Text>
                    </Row>
                </>
            );
        case 'failed':
            return (
                <Row>
                    {renderEllipsisText(run.started_at ? startedBy : enqueuedBy, 'secondary')}
                </Row>
            );
        case 'running':
            return (
                <>
                    <Row>{renderEllipsisText(enqueuedBy, 'secondary')}</Row>
                    <Row>
                        <Text type='secondary'>
                            {i18n.t('Started on {{date}}', { date: started })}
                        </Text>
                    </Row>
                </>
            );
        default:
            return <Row>{renderEllipsisText(enqueuedBy, 'secondary')}</Row>;
    }
}

export interface TrainingActions {
    run: TrainingRun;
    onCancel: (run: TrainingRun) => void;
    onAssigned: (id: number, assignee: TrainingRun['assignee']) => void;
    onDownloadWeights: (run: TrainingRun) => void;
    onDownloadOnnx: (run: TrainingRun) => void;
    onDelete: (run: TrainingRun) => void;
    // 只有发起人本人或管理员能停止 / 删除（后端 _require_run_owner 同口径）
    canManage: boolean;
}

export function useTrainingMenu(props: Readonly<TrainingActions>) {
    const { dropdownOpen, editField, startEditField, stopEditField, onOpenChange, onMenuClick } = useDropdownEditField();
    const { run, onCancel, onDownloadWeights, onDownloadOnnx, onDelete, canManage } = props;
    const active = isActive(run);
    const pending = React.useRef<number | null>();
    const assign = async (user: User | null): Promise<void> => {
        stopEditField();
        const id = user?.id ?? null;
        if (!canManage || (run.assignee?.id ?? null) === id || pending.current === id) return;
        pending.current = id;
        try {
            const response = await getCore().server.request(`/api/trainings/${run.id}`, {
                method: 'PATCH', data: { assignee_id: id },
            }) as { data: Pick<TrainingRun, 'assignee'> };
            if (pending.current === id) props.onAssigned(run.id, response.data.assignee);
        } catch (error) {
            notification.error({
                message: i18n.t('Could not update the training assignee'),
                description: (error as Error).message,
            });
        } finally {
            if (pending.current === id) pending.current = undefined;
        }
    };
    const items: MenuProps['items'] = editField && canManage ? [{
        key: 'assignee-selector',
        label: <UserSelector value={run.assignee} onSelect={assign} />,
    }] : [
        {
            key: 'weights',
            label: i18n.t('Download pt'),
            disabled: !run.has_weights,
            onClick: () => onDownloadWeights(run),
        },
        {
            key: 'onnx',
            label: i18n.t('Download onnx'),
            disabled: run.status !== 'finished',
            onClick: () => onDownloadOnnx(run),
        },
        {
            key: 'edit_assignee',
            label: <CVATMenuEditLabel>{i18n.t('Assignee')}</CVATMenuEditLabel>,
            disabled: !canManage,
            onClick: () => startEditField('assignee'),
        },
        { type: 'divider' },
        {
            key: active ? 'cancel' : 'delete',
            label: active ? i18n.t('Cancel') : i18n.t('Delete'),
            danger: !active,
            disabled: !canManage || (active && ['stopping', 'finalizing'].includes(run.phase)),
            onClick: () => (active ? onCancel(run) : onDelete(run)),
        },
    ];
    const dropdown: DropdownProps = {
        destroyPopupOnHide: true,
        trigger: ['click'],
        open: dropdownOpen,
        onOpenChange,
        menu: { selectable: false, className: 'cvat-project-actions-menu', items, onClick: onMenuClick },
    };
    return { dropdown, assign: canManage ? assign : undefined };
}

interface Props extends TrainingActions {
    onOpen: (run: TrainingRun) => void;
}

export default function TrainingItem(props: Readonly<Props>): JSX.Element {
    const { run, onOpen } = props;
    const { dropdown } = useTrainingMenu(props);
    const { t } = useTranslation();

    const cancelled = run.status === 'failed' && run.cancelled;
    const statusText = cancelled ? markKey('Cancelled') : STATUS_TEXT[run.status];
    const epoch = (run.metrics?.epoch as number | undefined) ?? 0;
    const totalEpochs = (run.metrics?.epochs as number | undefined) ?? run.config.epochs ?? 0;
    const classification = run.config.task === 'classify';
    const map50 = classification ? run.metrics?.top1 : run.metrics?.mAP50;
    const active = isActive(run);
    const percent = run.status === 'finished' ? 100 : Math.round((run.progress || 0) * 100);
    const percentProgress = (run.status === 'failed' || !percent) ? '' : `${percent.toFixed(2)}%`;
    const taskLabel = TASK_LABEL[run.config.task ?? 'detect'] ?? TASK_LABEL.detect;

    return (
        <Card className='cvat-training-row' hoverable onClick={() => onOpen(run)}>
            <Row justify='space-between'>
                <Col span={12}>
                    <Row gutter={8}>
                        {/* 训练名在前、项目链接在后（请求卡是「动作 + Project #7」，
                            这里换成「训练名 + Project #7」，链接文字与请求卡一致） */}
                        <Col className='cvat-trainings-name' {...nameDimensions}>
                            <Text ellipsis={{ tooltip: run.name }}>{run.name}</Text>
                        </Col>
                        {run.project_id && (
                            <Col className='cvat-trainings-project'>
                                <Link to={`/projects/${run.project_id}`} onClick={(event) => event.stopPropagation()}>
                                    {i18n.t('Project #{{id}}', { id: run.project_id })}
                                </Link>
                            </Col>
                        )}
                    </Row>
                    {constructTimestamps(run)}
                </Col>

                <Col span={10} className='cvat-training-row-progress-wrapper'>
                    <Row>
                        <Col span={21}>
                            <Row />
                            <Row>
                                <Text type='secondary' ellipsis={{ tooltip: run.message }}>
                                    {phaseLabel(run) || (cancelled ? t(statusText) : run.message || t(statusText))}
                                </Text>
                            </Row>
                            <Row>
                                <Col span={18} className='cvat-trainings-progress'>
                                    {run.status !== 'failed' && (
                                        <Progress
                                            percent={percent}
                                            strokeColor={{ from: '#108ee9', to: '#87d068' }}
                                            showInfo={false}
                                            strokeWidth={5}
                                            size='small'
                                            status={active ? 'active' : 'normal'}
                                        />
                                    )}
                                </Col>
                                <Col span={2} className='cvat-trainings-percent'>
                                    {percentProgress}
                                </Col>
                            </Row>
                            <Row>
                                <Col className='cvat-trainings-summary'>
                                    {renderEllipsisText(
                                        t('{{model}} · {{task}} · {{epoch}}/{{epochs}} · {{metric}} {{map50}} · {{duration}}', {
                                            metric: classification ? 'Top-1' : 'mAP50',
                                            model: run.base_model || '—',
                                            task: t(taskLabel),
                                            epoch: epoch || 0,
                                            epochs: totalEpochs || '?',
                                            map50: map50 == null ? '—' : Number(map50).toFixed(3),
                                            duration: active
                                                ? formatDuration(Math.floor(
                                                    (Date.now() - new Date(run.started_at || run.created_at).getTime()) / 1000,
                                                ))
                                                : formatDuration(run.duration_seconds),
                                        }),
                                        'secondary',
                                    )}
                                </Col>
                            </Row>
                        </Col>
                        <Col span={3} className='cvat-training-row-actions' onClick={(event) => event.stopPropagation()}>
                            <Dropdown {...dropdown}>
                                <Button
                                    type='link'
                                    size='middle'
                                    className='cvat-trainings-page-actions-button cvat-actions-menu-button'
                                    icon={<MoreOutlined className='cvat-menu-icon' />}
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
