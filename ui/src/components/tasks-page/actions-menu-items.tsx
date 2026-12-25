// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { MenuProps } from 'antd/lib/menu';
import { usePlugins } from 'utils/hooks';
import { LabelWithCountHOF } from 'components/common/label-with-count';
import { CVATMenuEditLabel } from '../common/cvat-menu-edit-label';
import i18n from 'i18n';
import type { YoloAvailability } from 'use-yolo-availability';

interface MenuItemsData {
    taskId: number;
    projectId: number | null;
    yoloAvailable: YoloAvailability;
    isAutomaticAnnotationEnabled: boolean;
    pluginActions: ReturnType<typeof usePlugins>;
    onOpenBugTracker: (() => void) | null;
    onUploadAnnotations: () => void;
    onExportDataset: () => void;
    onBackupTask: () => void;
    onRunAutoAnnotation: (() => void) | null;
    onMoveTaskToProject: () => void;
    onDeleteTask: () => void;
    startEditField: (key: string) => void;
    selectedIds: number[];
}

const bulkAllowedKeys = ['edit_assignee', 'backup_task', 'export_task_dataset', 'delete_task'];

export default function TaskActionsItems(menuItemsData: MenuItemsData, taskMenuProps: unknown): MenuProps['items'] {
    const {
        startEditField,
        taskId,
        selectedIds,
        projectId,
        pluginActions,
        isAutomaticAnnotationEnabled,
        onUploadAnnotations,
        onExportDataset,
        onOpenBugTracker,
        onBackupTask,
        onRunAutoAnnotation,
        onMoveTaskToProject,
        onDeleteTask,
    } = menuItemsData;

    const isBulkMode = selectedIds.length > 1;
    const isDisabled = (key: string): boolean => isBulkMode && !bulkAllowedKeys.includes(key);
    const withCount = LabelWithCountHOF(selectedIds, bulkAllowedKeys);
    const menuItems: [NonNullable<MenuProps['items']>[0], number][] = [];

    menuItems.push([{
        key: 'load_task_anno',
        onClick: onUploadAnnotations,
        label: withCount(i18n.t('Upload annotations'), 'load_task_anno'),
        disabled: isDisabled('load_task_anno'),
    }, 0]);

    menuItems.push([{
        key: 'export_task_dataset',
        onClick: onExportDataset,
        label: withCount(i18n.t('Export task dataset'), 'export_task_dataset'),
        disabled: isDisabled('export_task_dataset'),
    }, 10]);

    if (onOpenBugTracker) {
        menuItems.push([{
            key: 'open_bug_tracker',
            onClick: onOpenBugTracker,
            label: withCount(i18n.t('Open bug tracker'), 'open_bug_tracker'),
            disabled: isDisabled('open_bug_tracker'),
        }, 20]);
    }

    menuItems.push([{
        disabled: menuItemsData.yoloAvailable !== true || isAutomaticAnnotationEnabled || isDisabled('run_auto_annotation'),
        key: 'run_auto_annotation',
        onClick: onRunAutoAnnotation ?? undefined,
        label: menuItemsData.yoloAvailable === true ? withCount(i18n.t('Automatic annotation'), 'run_auto_annotation') :
            menuItemsData.yoloAvailable === 'loading' ? i18n.t('Checking automatic annotation availability…') :
                menuItemsData.yoloAvailable === 'error' ? i18n.t('Could not check automatic annotation availability. Retrying…') :
                    i18n.t('Automatic annotation is unavailable during training'),
    }, 30]);

    menuItems.push([{
        key: 'backup_task',
        onClick: onBackupTask,
        label: withCount(i18n.t('Backup Task'), 'backup_task'),
        disabled: isDisabled('backup_task'),
    }, 40]);

    menuItems.push([{
        key: 'edit_assignee',
        onClick: () => startEditField('assignee'),
        label: <CVATMenuEditLabel>{withCount(i18n.t('Assignee'), 'edit_assignee')}</CVATMenuEditLabel>,
        disabled: isDisabled('edit_assignee'),
    }, 50]);

    // 「查看分析」「质量控制」两项已移除：
    // 分析在 CVAT 是付费功能（docs.cvat.ai: "Analytics is a paid feature ... Business/Enterprise"），
    // 且自托管需要 ClickHouse + Grafana + vector 三个额外容器收集事件，本项目不引入；
    // 质量控制需要 GT 作业、Honeypot、共识合并三条链路（后端 quality_control 一行未实现），
    // 保留入口只会点了静默跳回任务列表。故按能力裁剪入口，而不是留假按钮。

    menuItems.push([{ type: 'divider' }, 89]);

    if (!projectId) {
        menuItems.push([{
            key: 'move_task_to_project',
            onClick: onMoveTaskToProject,
            label: withCount(i18n.t('Move to project'), 'move_task_to_project'),
            disabled: isDisabled('move_task_to_project'),
        }, 90]);
    }

    menuItems.push([{
        key: 'delete_task',
        onClick: onDeleteTask,
        label: withCount(i18n.t('Delete'), 'delete_task'),
        disabled: isDisabled('delete_task'),
    }, 110]);

    menuItems.push(
        ...pluginActions.map(({ component: Component, weight }, index) => {
            const menuItem = Component({ key: index, targetProps: taskMenuProps });
            return [menuItem, weight] as [NonNullable<MenuProps['items']>[0], number];
        }),
    );

    const sortedMenuItems = [...menuItems].sort((menuItem1, menuItem2) => menuItem1[1] - menuItem2[1]);
    return sortedMenuItems.map((menuItem) => menuItem[0]);
}
