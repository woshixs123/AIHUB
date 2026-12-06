// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';

import { Row, Col } from 'antd/lib/grid';
import Card from 'antd/lib/card';
import Text from 'antd/lib/typography/Text';
import Progress from 'antd/lib/progress';
import { MoreOutlined } from '@ant-design/icons';
import Button from 'antd/lib/button';
import { MenuProps } from 'antd/lib/menu';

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

// 后端 operation.type 直接是 requests.action（autoannotate/create/import/export/train），
// operation.format 是 subresource（dataset/annotations/backup/weights）。
// CVAT 原版把 type 按 ':' 拆开首字母大写显示，这里换成中文名词。
const ACTION_LABELS: Record<string, string> = {
    autoannotate: '自动标注',
    create: '创建',
    import: '导入',
    export: '导出',
    train: '训练',
};

const SUBRESOURCE_LABELS: Record<string, string> = {
    dataset: '数据集',
    annotations: '标注',
    backup: '备份',
    weights: '权重',
};

function describeAction(type: string): string {
    return ACTION_LABELS[type] || type;
}

function describeSubresource(format?: string): string {
    if (!format) {
        return '';
    }
    return SUBRESOURCE_LABELS[format] || format;
}

function constructName(operation: Request['operation']): string | null {
    const {
        target, jobID, taskID, projectID,
    } = operation;

    if (target === 'project' && projectID) {
        return `项目 #${projectID}`;
    }
    if (target === 'task' && taskID) {
        return `任务 #${taskID}`;
    }
    if (target === 'job' && jobID) {
        return `作业 #${jobID}`;
    }
    return null;
}

function constructTimestamps(request: Request): JSX.Element {
    const started = dayjs(request.startedDate).format('YY年M月D日 H:mm');
    const finished = dayjs(request.finishedDate).format('YY年M月D日 H:mm');
    const created = dayjs(request.createdDate).format('YY年M月D日 H:mm');
    const expired = dayjs(request.expiryDate).format('YY年M月D日 H:mm');
    const { operation: { type }, url } = request;
    const ownerName = request.owner?.username || '';
    const startedBy = `${ownerName ? `由 ${ownerName} ` : ''}于 ${started} 发起`;
    const createdBy = `${ownerName ? `由 ${ownerName} ` : ''}于 ${created} 提交`;

    switch (request.status) {
        case RQStatus.FINISHED: {
            const exportToCloudStorage = type.includes('export') && !url;
            if (request.expiryDate && !type.includes('create') && !type.includes('import') && !exportToCloudStorage) {
                return (
                    <>
                        <Row>
                            <Text type='secondary'>{startedBy}</Text>
                        </Row>
                        <Row>
                            <Text type='secondary'>{`有效期至 ${expired}`}</Text>
                        </Row>
                    </>
                );
            }
            return (
                <>
                    <Row>
                        <Text type='secondary'>{startedBy}</Text>
                    </Row>
                    <Row>
                        <Text type='secondary'>{`于 ${finished} 完成`}</Text>
                    </Row>
                </>
            );
        }
        case RQStatus.FAILED: {
            return (request.startedDate ? (
                <Row>
                    <Text type='secondary'>{startedBy}</Text>
                </Row>
            ) : (
                <Row>
                    <Text type='secondary'>{createdBy}</Text>
                </Row>
            ));
        }
        case RQStatus.STARTED: {
            return (
                <>
                    <Row>
                        <Text type='secondary'>{createdBy}</Text>
                    </Row>
                    <Row>
                        <Text type='secondary'>{`于 ${started} 开始`}</Text>
                    </Row>
                </>
            );
        }
        default: {
            return (
                <Row>
                    <Text type='secondary'>{createdBy}</Text>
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
    xxl: 6,
};

function RequestCard(props: Readonly<Props>): JSX.Element {
    const {
        request, cancelled, selected, onClick,
    } = props;
    const { operation } = request;
    const { itemRef, handleContextMenuClick, handleContextMenuCapture } = useContextMenuClick<HTMLDivElement>();
    const { type } = operation;

    const linkToEntity = constructLink(request);
    const percent = request.status === RQStatus.FINISHED ? 100 : (request.progress ?? 0) * 100;
    const timestamps = constructTimestamps(request);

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
                    <Row style={{ paddingBottom: [RQStatus.FAILED].includes(request.status) ? '10px' : '0' }}>
                        <Col className='cvat-requests-type' {...dimensions}>
                            <Text>
                                {describeAction(type)}
                                {' '}
                            </Text>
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
                                        <Text type='secondary'>{describeSubresource(operation.format)}</Text>
                                    </Col>
                                </Row>
                            )}
                            {operation?.lightweight && (
                                <Row>
                                    <Col className='cvat-lightweight-label'>
                                        <Text type='secondary'>轻量备份</Text>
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
