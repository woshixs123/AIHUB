// Copyright (C) 2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { useResourceCard } from 'components/common/use-resource-card';
import React from 'react';
import { useTranslation } from 'react-i18next';
import { useSelector } from 'react-redux';
import Card from 'antd/lib/card';
import Descriptions from 'antd/lib/descriptions';
import { MoreOutlined } from '@ant-design/icons';

import { Job, JobType } from 'cvat-core-wrapper';
import { useCardHeightHOC, useContextMenuClick } from 'utils/hooks';
import Preview from 'components/common/preview';
import { CombinedState } from 'reducers';
import JobActionsComponent from './actions-menu';

const useCardHeight = useCardHeightHOC({
    containerClassName: 'cvat-jobs-page',
    siblingClassNames: ['cvat-jobs-page-pagination', 'cvat-jobs-page-top-bar'],
    paddings: 80,
    minHeight: 200,
    numberOfRows: 3,
});

interface Props {
    job: Job;
    selected: boolean;
    onClick: (event: React.MouseEvent) => boolean;
    onApplyFilter?: (filter: string | null) => void;
}

function JobCardComponent(props: Readonly<Props>): JSX.Element {
    const {
        job, selected, onClick, onApplyFilter,
    } = props;

    const { t } = useTranslation();
    const deletes = useSelector((state: CombinedState) => state.jobs.activities.deletes);
    const deleted = job.id in deletes ? deletes[job.id] === true : false;

    const height = useCardHeight();
    const { itemRef, handleContextMenuClick, handleContextMenuCapture } = useContextMenuClick<HTMLDivElement>();
    const style = {};
    if (deleted) {
        (style as any).pointerEvents = 'none';
        (style as any).opacity = 0.5;
    }

    let tag = null;
    if (job.type === JobType.GROUND_TRUTH) {
        tag = t('Ground truth');
    } else if (job.replicasCount > 0) {
        tag = t('Parent');
    } else if (job.parentJobId !== null) {
        tag = t('Replica');
    }

    const cardClassName = `cvat-job-page-list-item${selected ? ' cvat-item-selected' : ''}`;

    /* eslint-disable jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions */
    const cardEvents = useResourceCard(`/tasks/${job.taskId}/jobs/${job.id}`, onClick);
    const card = (
        <Card
            ref={itemRef}
            style={{ ...style, height }}
            className={cardClassName}
            cover={(
                <>
                    <Preview
                        job={job}
                        loadingClassName='cvat-job-item-loading-preview'
                        emptyPreviewClassName='cvat-job-item-empty-preview'
                        previewWrapperClassName='cvat-jobs-page-job-item-card-preview-wrapper'
                        previewClassName='cvat-jobs-page-job-item-card-preview'
                    />
                    <div className='cvat-job-page-list-item-id'>
                        ID:
                        {` ${job.id}`}
                    </div>
                    {tag && <div className='cvat-job-page-list-item-type'>{tag}</div>}
                    <div className='cvat-job-page-list-item-dimension'>{job.dimension.toUpperCase()}</div>
                </>
            )}
            hoverable
            {...cardEvents}
            onContextMenuCapture={handleContextMenuCapture}
        >
            <Descriptions column={1} size='small'>
                <Descriptions.Item label={t('Stage and state')}>
                    {`${t(job.stage)} ${t(job.state)}`}
                </Descriptions.Item>
                <Descriptions.Item label={t('Frames')}>{job.stopFrame - job.startFrame + 1}</Descriptions.Item>
                {job.assignee ? (
                    <Descriptions.Item label={t('Assignee')}>{job.assignee.username}</Descriptions.Item>
                ) : (
                    <Descriptions.Item label={t('Assignee')}> </Descriptions.Item>
                )}
            </Descriptions>
            <div
                onClick={handleContextMenuClick}
                className='cvat-job-card-more-button cvat-actions-menu-button'
            >
                <MoreOutlined className='cvat-menu-icon' />
            </div>
        </Card>
    );

    return (
        <JobActionsComponent
            jobInstance={job}
            dropdownTrigger={['contextMenu']}
            triggerElement={card}
            onApplyFilter={onApplyFilter}
        />
    );
}

export default React.memo(JobCardComponent);
