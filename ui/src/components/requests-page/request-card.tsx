// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';
import i18n from 'i18n';
import { markKey } from 'i18n/mark-key';
import { useTranslation } from 'react-i18next';
import { TFunction } from 'i18next';

import { Row, Col } from 'antd/lib/grid';
import Card from 'antd/lib/card';
import Text from 'antd/lib/typography/Text';
import Progress from 'antd/lib/progress';
import { MoreOutlined } from '@ant-design/icons';
import Button from 'antd/lib/button';
import { MenuProps } from 'antd/lib/menu';
import { BaseType } from 'antd/lib/typography/Base';

import { RQStatus, Request } from 'cvat-core-wrapper';
import { useContextMenuClick } from 'utils/hooks';

import StatusMessage from './request-status';
import RequestActionsComponent from './actions-menu';

export interface Props {
    request: Request;
    cancelled: boolean;
    selected?: boolean;
    onClick?: (event?: React.MouseEvent) => void;
}

function constructLink(request: Request): string | null {
    const {
        type, target, jobID, taskID, projectID,
    } = request.operation;

    if (request.status === RQStatus.FAILED && type.includes('create')) {
        return null;
    }

    if (target === 'project' && projectID) {
        return `/projects/${projectID}`;
    }
    if (target === 'task' && taskID) {
        return `/tasks/${taskID}`;
    }
    if (target === 'job' && jobID) {
        return `/tasks/${taskID}/jobs/${jobID}`;
    }
    return null;
}

// CVAT 原文为 `Project #${projectID}` / `Task #${taskID}` / `Job #${jobID}`
function constructName(operation: Request['operation']): string | null {
    const {
        target, jobID, taskID, projectID,
    } = operation;

    if (target === 'project' && projectID) {
        return i18n.t('Project #{{id}}', { id: projectID });
    }
    if (target === 'task' && taskID) {
        return i18n.t('Task #{{id}}', { id: taskID });
    }
    if (target === 'job' && jobID) {
        return i18n.t('Job #{{id}}', { id: jobID });
    }
    return null;
}

function constructTypeText(type: string): string {
    return type.split(':').map((word) => word.charAt(0).toUpperCase() + word.slice(1)).join(' ');
}

// 汉化层：CVAT 的 operation.type 形如 `export:annotations`，直接 split(':') 后首字母大写；
// 本项目后端 operation.type 就是 requests.action（autoannotate/create/import/export/train），
// 已知动作换成中文名词，未知动作仍回落到 constructTypeText，保持与 CVAT 相同的兜底行为。
// value 存 i18n key（英文原文），翻译推迟到 describeAction 调用时（组件渲染阶段），
// 避免模块加载时把语言固定死。
const ACTION_LABELS: Record<string, string> = {
    autoannotate: markKey('Auto annotation'),
    create: markKey('Creation'),
    import: markKey('Import'),
    export: markKey('Export'),
    train: markKey('Training'),
};

// operation.format：CVAT 里是导出格式（如 `COCO 1.0`）原样显示；
// 本项目存的是 subresource（dataset/annotations/backup/weights），同样原样兜底。
const SUBRESOURCE_LABELS: Record<string, string> = {
    dataset: markKey('Dataset'),
    annotations: markKey('Annotations'),
    backup: markKey('Backup'),
    weights: markKey('Weights'),
};

function describeAction(type: string, t: TFunction): string {
    return ACTION_LABELS[type] ? t(ACTION_LABELS[type]) : constructTypeText(type);
}

function describeSubresource(format: string, t: TFunction): string {
    return SUBRESOURCE_LABELS[format] ? t(SUBRESOURCE_LABELS[format]) : format;
}

function renderEllipsisText(text: string, type?: BaseType): JSX.Element {
    return (
        <Text ellipsis={{ tooltip: text }} type={type}>
            {text}
        </Text>
    );
}

function constructTimestamps(request: Request): JSX.Element {
    const started = dayjs(request.startedDate).format('MMM Do YY, H:mm');
    const finished = dayjs(request.finishedDate).format('MMM Do YY, H:mm');
    const created = dayjs(request.createdDate).format('MMM Do YY, H:mm');
    const expired = dayjs(request.expiryDate).format('MMM Do YY, H:mm');
    const { operation: { type }, url } = request;

    switch (request.status) {
        case RQStatus.FINISHED: {
            const exportToCloudStorage = type.includes('export') && !url;
            if (request.expiryDate && !type.includes('create') && !type.includes('import') && !exportToCloudStorage) {
                return (
                    <>
                        <Row>
                            {renderEllipsisText(i18n.t('Started by {{owner}} on {{date}}', { owner: request.owner.username, date: started }), 'secondary')}
                        </Row>
                        <Row>
                            <Text type='secondary'>{i18n.t('Expires on {{date}}', { date: expired })}</Text>
                        </Row>
                    </>
                );
            }
            return (
                <>
                    <Row>
                        {renderEllipsisText(i18n.t('Started by {{owner}} on {{date}}', { owner: request.owner.username, date: started }), 'secondary')}
                    </Row>
                    <Row>
                        <Text type='secondary'>{i18n.t('Finished on {{date}}', { date: finished })}</Text>
                    </Row>
                </>
            );
        }
        case RQStatus.FAILED: {
            return (request.startedDate ? (
                <Row>
                    {renderEllipsisText(i18n.t('Started by {{owner}} on {{date}}', { owner: request.owner.username, date: started }), 'secondary')}
                </Row>
            ) : (
                <Row>
                    {renderEllipsisText(i18n.t('Enqueued by {{owner}} on {{date}}', { owner: request.owner.username, date: created }), 'secondary')}
                </Row>
            ));
        }
        case RQStatus.STARTED: {
            return (
                <>
                    <Row>
                        {renderEllipsisText(i18n.t('Enqueued by {{owner}} on {{date}}', { owner: request.owner.username, date: created }), 'secondary')}
                    </Row>
                    <Row>
                        <Text type='secondary'>{i18n.t('Started on {{date}}', { date: started })}</Text>
                    </Row>
                </>
            );
        }
        default: {
            return (
                <Row>
                    {renderEllipsisText(i18n.t('Enqueued by {{owner}} on {{date}}', { owner: request.owner.username, date: created }), 'secondary')}
                </Row>
            );
        }
    }
}

const dimensions = {
    xs: 6,
    sm: 6,
    md: 8,
    lg: 8,
    xl: 8,
    xxl: 7,
};

function RequestCard(props: Readonly<Props>): JSX.Element {
    // 订阅语言变化：这个卡片里的文案大多走 i18n.t，没有 useTranslation 就不会重渲染
    const { t } = useTranslation();
    const {
        request, cancelled, selected, onClick,
    } = props;
    const { operation } = request;
    const { itemRef, handleContextMenuClick, handleContextMenuCapture } = useContextMenuClick<HTMLDivElement>();
    const { type } = operation;

    const linkToEntity = constructLink(request);
    const percent = request.status === RQStatus.FINISHED ? 100 : (request.progress ?? 0) * 100;
    const timestamps = constructTimestamps(request);
    const typeText = describeAction(type, t);

    const name = constructName(operation);

    const percentProgress = (request.status === RQStatus.FAILED || !percent) ? '' : `${percent.toFixed(2)}%`;

    const style: React.CSSProperties = {};
    if (cancelled) {
        style.pointerEvents = 'none';
        style.opacity = 0.5;
    }

    const card = (menuItems: NonNullable<MenuProps['items']>): JSX.Element => (
        <Card
            ref={itemRef}
            className={`cvat-requests-card${selected ? ' cvat-item-selected' : ''}`}
            style={style}
            onClick={onClick}
            onContextMenuCapture={handleContextMenuCapture}
        >
            <Row justify='space-between'>
                <Col span={12}>
                    <Row style={{ paddingBottom: [RQStatus.FAILED].includes(request.status) ? '10px' : '0' }} gutter={8}>
                        <Col className='cvat-requests-type' {...dimensions}>
                            {renderEllipsisText(typeText)}
                        </Col>
                        {name && (
                            <Col className='cvat-requests-name'>
                                {linkToEntity ?
                                    (<Link to={linkToEntity}>{name}</Link>) :
                                    <Text>{name}</Text>}
                            </Col>
                        )}
                    </Row>
                    {timestamps}
                </Col>
                <Col span={10} className='cvat-request-item-progress-wrapper'>
                    <Row>
                        <Col span={21}>
                            <Row />
                            <StatusMessage
                                message={request.message}
                                status={request.status}
                                cancelled={cancelled}
                            />
                            <Row>
                                <Col span={18} className='cvat-requests-progress'>
                                    {request.status !== RQStatus.FAILED && (
                                        <Progress
                                            percent={percent}
                                            strokeColor={{
                                                from: '#108ee9',
                                                to: '#87d068',
                                            }}
                                            showInfo={false}
                                            strokeWidth={5}
                                            size='small'
                                        />
                                    )}
                                </Col>
                                <Col span={2} className='cvat-requests-percent'>
                                    {percentProgress}
                                </Col>
                            </Row>
                            {operation?.format && (
                                <Row>
                                    <Col className='cvat-format-name'>
                                        {renderEllipsisText(describeSubresource(operation.format, t), 'secondary')}
                                    </Col>
                                </Row>
                            )}
                            {operation?.lightweight && (
                                <Row>
                                    <Col className='cvat-lightweight-label'>
                                        <Text type='secondary'>{i18n.t('Lightweight backup')}</Text>
                                    </Col>
                                </Row>
                            )}
                        </Col>
                        <Col span={3} style={{ display: 'flex', justifyContent: 'end' }}>
                            {menuItems.length > 0 && (
                                <Button
                                    type='link'
                                    size='middle'
                                    className='cvat-requests-page-actions-button cvat-actions-menu-button'
                                    icon={<MoreOutlined className='cvat-menu-icon' />}
                                    onClick={handleContextMenuClick}
                                />
                            )}
                        </Col>
                    </Row>
                </Col>
            </Row>
        </Card>
    );

    return (
        <RequestActionsComponent
            requestInstance={request}
            dropdownTrigger={['contextMenu']}
            triggerElement={card}
        />
    );
}

export default React.memo(RequestCard);
