// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { MenuProps } from 'antd/lib/menu';
import { usePlugins } from 'utils/hooks';
import { CVATMenuEditLabel } from 'components/common/cvat-menu-edit-label';
import { LabelWithCountHOF } from 'components/common/label-with-count';
import i18n from 'i18n';

interface MenuItemsData {
    canAssign: boolean;
    projectId: number;
    startEditField: (key: string) => void;
    pluginActions: ReturnType<typeof usePlugins>;
    onExportDataset: () => void;
    onImportDataset: () => void;
    onBackupProject: () => void;
    onTrainProject: () => void;
    onDeleteProject: () => void;
    selectedIds: number[];
}

export default function ProjectActionsItems(
    menuItemsData: MenuItemsData,
    projectMenuProps: unknown,
): MenuProps['items'] {
    const {
        canAssign,
        projectId,
        startEditField,
        pluginActions,
        onExportDataset,
        onImportDataset,
        onBackupProject,
        onTrainProject,
        onDeleteProject,
        selectedIds = [],
    } = menuItemsData;

    const isBulkMode = selectedIds.length > 1;
    const bulkAllowedKeys = ['edit_assignee', 'backup-project', 'export-dataset', 'delete'];
    const isDisabled = (key: string): boolean => isBulkMode && !bulkAllowedKeys.includes(key);
    const withCount = LabelWithCountHOF(selectedIds, bulkAllowedKeys);

    const menuItems: [NonNullable<MenuProps['items']>[0], number][] = [];

    menuItems.push([{
        key: 'export-dataset',
        onClick: onExportDataset,
        label: withCount(i18n.t('Export dataset'), 'export-dataset'),
        disabled: isDisabled('export-dataset'),
    }, 0]);

    menuItems.push([{
        key: 'import-dataset',
        onClick: onImportDataset,
        label: i18n.t('Import dataset'),
        disabled: isDisabled('import-dataset'),
    }, 10]);

    menuItems.push([{
        key: 'backup-project',
        onClick: onBackupProject,
        label: withCount(i18n.t('Backup Project'), 'backup-project'),
        disabled: isDisabled('backup-project'),
    }, 20]);

    menuItems.push([{
        key: 'train-project',
        onClick: onTrainProject,
        label: i18n.t('Train Project'),
        disabled: isDisabled('train-project'),
    }, 25]);

    menuItems.push([{
        key: 'edit_assignee',
        onClick: () => startEditField('assignee'),
        label: <CVATMenuEditLabel>{withCount(i18n.t('Assignee'), 'edit_assignee')}</CVATMenuEditLabel>,
        disabled: !canAssign,
    }, 30]);

    // 「查看分析」已移除（原因见任务页 actions-menu-items 的注释）。

    // 「配置 Webhook」已移除：上游 CVAT 有完整实现（cvat-ui/src/components/webhooks-page/ +
    // cvat/apps/webhooks/），本项目后端没有对应模块，点进去的 /projects/:id/webhooks
    // 在 cvat-app 里也没有注册路由（只有 /projects/:id 与 /projects/:id/guide），
    // 结果是静默弹回列表。要做就按上游整页移植，不做就先把入口摘掉。

    menuItems.push([{
        type: 'divider',
    }, 69]);

    menuItems.push([{
        key: 'delete',
        onClick: onDeleteProject,
        label: withCount(i18n.t('Delete'), 'delete'),
        disabled: isDisabled('delete'),
    }, 80]);

    menuItems.push(
        ...pluginActions.map(({ component: Component, weight }, index) => {
            const menuItem = Component({ key: index, targetProps: projectMenuProps });
            return [menuItem, weight] as [NonNullable<MenuProps['items']>[0], number];
        }),
    );

    return [...menuItems].sort((menuItem1, menuItem2) => menuItem1[1] - menuItem2[1]).map((menuItem) => menuItem[0]);
}
