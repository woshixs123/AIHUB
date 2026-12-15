// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { useTranslation } from 'react-i18next';
import { shallowEqual } from 'utils/redux';
import Dropdown from 'antd/lib/dropdown';

import {
    Job, JobStage, JobState, User,
} from 'cvat-core-wrapper';
import { useDropdownEditField, usePlugins } from 'utils/hooks';
import { CombinedState } from 'reducers';
import { exportActions } from 'actions/export-actions';
import { importActions } from 'actions/import-actions';
import { updateJobAsync } from 'actions/jobs-actions';
import { makeBulkOperationAsync } from 'actions/bulk-actions';
import { selectionActions } from 'actions/selection-actions';

import UserSelector from 'components/task-page/user-selector';
import { JobStageSelector, JobStateSelector } from 'components/job-item/job-selectors';
import JobActionsItems from './actions-menu-items';

interface Props {
    jobInstance: Job;
    triggerElement: JSX.Element;
    dropdownTrigger?: ('click' | 'hover' | 'contextMenu')[];
    onApplyFilter?: (filter: string | null) => void;
}

function JobActionsComponent(
    props: Readonly<Props>,
): JSX.Element {
    const {
        jobInstance,
        triggerElement,
        dropdownTrigger,
        onApplyFilter,
    } = props;
    const dispatch = useDispatch();
    const { t } = useTranslation();

    const pluginActions = usePlugins((state: CombinedState) => state.plugins.components.jobActions.items, props);
    const {
        selectedIds,
        allJobs,
    } = useSelector((state: CombinedState) => ({
        selectedIds: state.jobs.selected,
        allJobs: state.jobs.current,
    }), shallowEqual);
    const isBulkMode = selectedIds.length > 1;

    let jobsToAct: Job[] = [jobInstance];
    if (selectedIds.includes(jobInstance.id)) {
        jobsToAct = allJobs.filter((m) => selectedIds.includes(m.id));
    }

    const {
        dropdownOpen,
        editField,
        startEditField,
        stopEditField,
        onOpenChange,
        onMenuClick,
    } = useDropdownEditField();

    const onOpenBugTracker = useCallback(() => {
        if (jobInstance.bugTracker) {
            window.open(jobInstance.bugTracker, '_blank', 'noopener noreferrer');
        }
    }, [jobInstance.bugTracker]);

    const onImportAnnotations = useCallback(() => {
        dispatch(importActions.openImportDatasetModal(jobInstance));
    }, [jobInstance]);

    const onExportAnnotations = useCallback(() => {
        dispatch(exportActions.openExportDatasetModal(jobInstance));
    }, [jobInstance]);

    // 「删除作业」已摘除：后端没有 DELETE /api/jobs/{id}（见 server/app/api/v1/jobs.py
    // 只有 GET 列表 / GET 详情 / PATCH），旧实现点下去必然 405；批量模式下
    // 又只在 GROUND_TRUTH 作业上真正执行、对其余作业静默跳过，确认框说的
    // 「N 个作业」和实际删掉的个数对不上。作业生命周期跟随任务（删除任务即级联）。

    const onGoToParent = useCallback(() => {
        if (onApplyFilter) {
            const parentIds = [...new Set(
                jobsToAct.map((j) => j?.parentJobId).filter((id) => id != null),
            )];
            const logic = JSON.stringify({
                or: parentIds.map((id) => ({ '==': [{ var: 'id' }, id] })),
            });
            onApplyFilter(logic);
            dispatch(selectionActions.clearSelectedResources());
        }
    }, [jobsToAct, onApplyFilter, dispatch]);

    const onGoToReplicas = useCallback(() => {
        if (onApplyFilter) {
            const jobIds = selectedIds.length ? selectedIds : [jobInstance.id];
            const logic = JSON.stringify({
                or: jobIds.map((id) => ({ '==': [{ var: 'parent_job_id' }, id] })),
            });
            onApplyFilter(logic);
            dispatch(selectionActions.clearSelectedResources());
        }
    }, [jobInstance.id, onApplyFilter, selectedIds, dispatch]);

    const onUpdateJobField = useCallback((
        fields: Partial<{ assignee: User | null; state: JobState; stage: JobStage; }>,
    ) => {
        const jobsNeedingUpdate = jobsToAct.filter((job) => {
            if (fields.assignee !== undefined) {
                return job.assignee?.id !== fields.assignee?.id;
            }
            if (fields.state !== undefined) {
                return job.state !== fields.state;
            }
            if (fields.stage !== undefined) {
                return job.stage !== fields.stage;
            }
            return true;
        });

        stopEditField();
        if (jobsNeedingUpdate.length === 0) {
            return;
        }

        dispatch(makeBulkOperationAsync(
            jobsNeedingUpdate,
            async (job) => {
                await dispatch(updateJobAsync(job, fields));
            },
                        (job, idx, total) => t('Updating job #{{id}} ({{current}}/{{total}})', {
                id: job.id, current: idx + 1, total,
            }),
        ));
    }, [jobsToAct, dispatch, stopEditField]);

    let menuItems;
    if (editField) {
        const fieldSelectors: Record<string, JSX.Element> = {
            assignee: (
                <UserSelector
                    value={isBulkMode ? null : jobInstance.assignee}
                    onSelect={(value: User | null): void => {
                        onUpdateJobField({ assignee: value });
                    }}
                />
            ),
            state: (
                <JobStateSelector
                    value={isBulkMode ? null : jobInstance.state}
                    onSelect={(value) => onUpdateJobField({ state: value })}
                />
            ),
            stage: (
                <JobStageSelector
                    value={isBulkMode ? null : jobInstance.stage}
                    onSelect={(value) => onUpdateJobField({ stage: value })}
                />
            ),
        };
        menuItems = [{
            key: `${editField}-selector`,
            label: fieldSelectors[editField],
        }];
    } else {
        menuItems = JobActionsItems({
            startEditField,
            jobId: jobInstance.id,
            taskId: jobInstance.taskId,
            projectId: jobInstance.projectId,
            pluginActions,
            onOpenBugTracker: jobInstance.bugTracker ? onOpenBugTracker : null,
            onImportAnnotations,
            onExportAnnotations,
            onGoToParent: jobInstance.parentJobId ? onGoToParent : null,
            onGoToReplicas: jobInstance.replicasCount > 0 ? onGoToReplicas : null,
            jobsToAct,
        }, props);
    }

    return (
        <Dropdown
            destroyPopupOnHide
            trigger={dropdownTrigger || ['click']}
            open={dropdownOpen}
            onOpenChange={onOpenChange}
            className='job-actions-menu'
            menu={{
                selectable: false,
                className: 'cvat-job-item-menu',
                items: menuItems,
                onClick: onMenuClick,
            }}
        >
            {triggerElement}
        </Dropdown>
    );
}

export default React.memo(JobActionsComponent);
