// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { shallowEqual } from 'utils/redux';
import { useTranslation } from 'react-i18next';
import Modal from 'antd/lib/modal';
import Dropdown from 'antd/lib/dropdown';

import {
    RQStatus, Task, User,
} from 'cvat-core-wrapper';
import { useDropdownEditField, usePlugins } from 'utils/hooks';

import { CombinedState } from 'reducers';
import { exportActions } from 'actions/export-actions';
import { importActions } from 'actions/import-actions';
import { modelsActions } from 'actions/models-actions';

import {
    deleteTaskAsync, switchMoveTaskModalVisible, updateTaskAsync,
} from 'actions/tasks-actions';
import UserSelector from 'components/task-page/user-selector';

import { makeBulkOperationAsync } from 'actions/bulk-actions';
import useYoloAvailability from 'use-yolo-availability';
import TaskActionsItems from './actions-menu-items';

interface Props {
    taskInstance: Task;
    triggerElement: JSX.Element;
    dropdownTrigger?: ('click' | 'hover' | 'contextMenu')[];
    onUpdateTask?: (task: Task) => Promise<Task>;
}

function TaskActionsComponent(props: Readonly<Props>): JSX.Element {
    const {
        taskInstance, triggerElement, dropdownTrigger, onUpdateTask,
    } = props;
    const { t } = useTranslation();
    const yoloAvailable = useYoloAvailability();
    const dispatch = useDispatch();
    const pluginActions = usePlugins((state: CombinedState) => state.plugins.components.taskActions.items, props);
    const {
        activeInference,
        selectedIds,
        currentTasks,
    } = useSelector((state: CombinedState) => ({
        activeInference: state.models.inferences[taskInstance.id],
        selectedIds: state.tasks.selected,
        currentTasks: state.tasks.current,
    }), shallowEqual);

    const isBulkMode = selectedIds.length > 1;
    const {
        dropdownOpen,
        editField,
        startEditField,
        stopEditField,
        onOpenChange,
        onMenuClick,
    } = useDropdownEditField();

    const onOpenBugTracker = useCallback(() => {
        if (taskInstance.bugTracker) {
            window.open(taskInstance.bugTracker, '_blank', 'noopener noreferrer');
        }
    }, [taskInstance.bugTracker]);

    const onExportDataset = useCallback(() => {
        dispatch(exportActions.openExportDatasetModal(taskInstance));
    }, [taskInstance]);

    const onBackupTask = useCallback(() => {
        dispatch(exportActions.openExportBackupModal(taskInstance));
    }, [taskInstance]);

    const onUploadAnnotations = useCallback(() => {
        dispatch(importActions.openImportDatasetModal(taskInstance));
    }, [taskInstance]);

    const onRunAutoAnnotation = useCallback(() => {
        dispatch(modelsActions.showRunModelDialog(taskInstance));
    }, [taskInstance]);

    const onMoveTaskToProject = useCallback(() => {
        if (taskInstance.projectId === null) {
            dispatch(switchMoveTaskModalVisible(true, taskInstance.id));
        }
    }, [taskInstance.id]);

    const collectObjectsForBulkUpdate = useCallback((): Task[] => {
        const taskIdsToUpdate = selectedIds.includes(taskInstance.id) ? selectedIds : [taskInstance.id];
        const tasksToUpdate = selectedIds.includes(taskInstance.id) ?
            currentTasks.filter((task) => taskIdsToUpdate.includes(task.id)) : [taskInstance];
        return tasksToUpdate;
    }, [selectedIds, currentTasks, taskInstance]);

    const onUpdateTaskAssignee = useCallback(async (assignee: User | null) => {
        stopEditField();
        const tasksToUpdate = collectObjectsForBulkUpdate()
            .filter((task) => task.assignee?.id !== assignee?.id);

        if (tasksToUpdate.length === 0) {
            return;
        }

        await dispatch(makeBulkOperationAsync(
            tasksToUpdate,
            async (task) => {
                task.assignee = assignee;
                if (onUpdateTask && task.id === taskInstance.id) {
                    onUpdateTask(task);
                } else {
                    await dispatch(updateTaskAsync(task, { assignee }));
                }
            },
                    (task, idx, total) => t('Updating assignee for task #{{id}} ({{current}}/{{total}})', {
                id: task.id, current: idx + 1, total,
            }),
        ));
    }, [taskInstance, stopEditField, dispatch, collectObjectsForBulkUpdate]);

    const onDeleteTask = useCallback(() => {
        const tasksToDelete = currentTasks.filter((task) => selectedIds.includes(task.id));
        Modal.confirm({
            title: isBulkMode ?
                t('Delete {{count}} selected tasks', { count: tasksToDelete.length }) :
                t('The task {{id}} will be deleted', { id: taskInstance.id }),
            content: isBulkMode ?
                t('All related data (images, annotations) for all selected tasks will be lost. Continue?') :
                t('All related data (images, annotations) will be lost. Continue?'),
            className: 'cvat-modal-confirm-delete-task',
            onOk: () => {
                dispatch(makeBulkOperationAsync(
                    tasksToDelete.length ? tasksToDelete : [taskInstance],
                    async (task) => {
                        await dispatch(deleteTaskAsync(task));
                    },
                            (task, idx, total) => t('Deleting task #{{id}} ({{current}}/{{total}})', {
                        id: task.id, current: idx + 1, total,
                    }),
                ));
            },
            okButtonProps: {
                type: 'primary',
                danger: true,
            },
            okText: isBulkMode ? t('Delete selected') : t('Delete'),
        });
    }, [taskInstance, currentTasks, selectedIds, isBulkMode]);

    let menuItems;
    if (editField) {
        const fieldSelectors: Record<string, JSX.Element> = {
            assignee: (
                <UserSelector
                    value={isBulkMode ? null : taskInstance.assignee}
                    onSelect={onUpdateTaskAssignee}
                />
            ),
        };
        menuItems = [{
            key: `${editField}-selector`,
            label: fieldSelectors[editField],
        }];
    } else {
        menuItems = TaskActionsItems({
            startEditField,
            taskId: taskInstance.id,
            projectId: taskInstance.projectId,
            yoloAvailable,
            isAutomaticAnnotationEnabled: (
                activeInference &&
                ![RQStatus.FAILED, RQStatus.FINISHED].includes(activeInference.status)
            ),
            pluginActions,
            onOpenBugTracker: taskInstance.bugTracker ? onOpenBugTracker : null,
            onUploadAnnotations,
            onExportDataset,
            onBackupTask,
            onRunAutoAnnotation,
            onMoveTaskToProject,
            onDeleteTask,
            selectedIds,
        }, props);
    }

    return (
        <Dropdown
            destroyPopupOnHide
            trigger={dropdownTrigger || ['click']}
            open={dropdownOpen}
            onOpenChange={onOpenChange}
            menu={{
                selectable: false,
                className: 'cvat-actions-menu',
                items: menuItems,
                onClick: onMenuClick,
            }}
        >
            {triggerElement}
        </Dropdown>
    );
}

export default React.memo(TaskActionsComponent);
