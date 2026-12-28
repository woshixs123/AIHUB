// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback } from 'react';
import { useDispatch, useSelector } from 'react-redux';
import { useHistory } from 'react-router';
import { shallowEqual } from 'utils/redux';
import { useTranslation } from 'react-i18next';
import Dropdown from 'antd/lib/dropdown';
import Modal from 'antd/lib/modal';

import { Project, User } from 'cvat-core-wrapper';
import { useDropdownEditField, usePlugins } from 'utils/hooks';
import { CombinedState } from 'reducers';
import { deleteProjectAsync, updateProjectAsync } from 'actions/projects-actions';
import { exportActions } from 'actions/export-actions';
import { importActions } from 'actions/import-actions';
import UserSelector from 'components/task-page/user-selector';

import { makeBulkOperationAsync } from 'actions/bulk-actions';
import ProjectActionsItems from './actions-menu-items';
import { canAssignProject } from './permissions';

interface Props {
    projectInstance: Project;
    triggerElement: JSX.Element;
    dropdownTrigger?: ('click' | 'hover' | 'contextMenu')[];
    onUpdateProject?: (project: Project) => Promise<Project>;
}

function ProjectActionsComponent(props: Readonly<Props>): JSX.Element {
    const {
        projectInstance, triggerElement, dropdownTrigger, onUpdateProject,
    } = props;

    const { t } = useTranslation();
    const dispatch = useDispatch();
    const history = useHistory();
    const pluginActions = usePlugins((state: CombinedState) => state.plugins.components.projectActions.items, props);

    const {
        user,
        selectedIds,
        currentProjects,
    } = useSelector((state: CombinedState) => ({
        user: state.auth.user,
        selectedIds: state.projects.selected,
        currentProjects: state.projects.current,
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

    const onExportDataset = useCallback(() => {
        dispatch(exportActions.openExportDatasetModal(projectInstance));
    }, [projectInstance]);

    const onImportDataset = useCallback(() => {
        dispatch(importActions.openImportDatasetModal(projectInstance));
    }, [projectInstance]);

    const onBackupProject = useCallback(() => {
        dispatch(exportActions.openExportBackupModal(projectInstance));
    }, [projectInstance]);

    const onTrainProject = useCallback(() => {
        history.push(`/trainings/create?project_id=${projectInstance.id}`);
    }, [history, projectInstance.id]);

    const bulkAssign = !onUpdateProject && isBulkMode && selectedIds.includes(projectInstance.id);
    const targets = bulkAssign ?
        currentProjects.filter((project) => selectedIds.includes(project.id)) : [projectInstance];
    const canAssign = (!bulkAssign || targets.length === selectedIds.length) &&
        targets.every((project) => canAssignProject(project, user));

    const onUpdateProjectAssignee = (assignee: User | null): void => {
        stopEditField();
        if (!canAssign) return;

        if (onUpdateProject) {
            // details page
            projectInstance.assignee = assignee;
            onUpdateProject(projectInstance);
        } else {
            const projectsToUpdate = targets
                .filter((project) => project.assignee?.id !== assignee?.id);

            if (projectsToUpdate.length === 0) {
                return;
            }

            dispatch(makeBulkOperationAsync(
                projectsToUpdate,
                async (project) => {
                    project.assignee = assignee;
                    await dispatch(updateProjectAsync(project));
                },
                        (project, idx, total) => t('Updating assignee for project #{{id}} ({{current}}/{{total}})', {
                    id: project.id, current: idx + 1, total,
                }),
            ));
        }
    };

    const onDeleteProject = useCallback((): void => {
        const projectsToDelete = currentProjects.filter((project) => selectedIds.includes(project.id));
        Modal.confirm({
            title: isBulkMode ?
                t('Delete {{count}} selected projects', { count: projectsToDelete.length }) :
                t('The project {{id}} will be deleted', { id: projectInstance.id }),
            content: isBulkMode ?
                t('All related data (images, annotations) for all selected projects will be lost. Continue?') :
                t('All related data (images, annotations) will be lost. Continue?'),
            className: 'cvat-modal-confirm-remove-project',
            onOk: () => {
                dispatch(makeBulkOperationAsync<Project>(
                    projectsToDelete.length ? projectsToDelete : [projectInstance],
                    async (project) => {
                        await dispatch(deleteProjectAsync(project));
                    },
                            (project, idx, total) => t('Deleting project #{{id}} ({{current}}/{{total}})', {
                        id: project.id, current: idx + 1, total,
                    }),
                ));
            },
            okButtonProps: {
                type: 'primary',
                danger: true,
            },
            okText: isBulkMode ? t('Delete selected') : t('Delete'),
        });
    }, [projectInstance, currentProjects, selectedIds, isBulkMode]);
    let menuItems;
    if (editField && canAssign) {
        const fieldSelectors: Record<string, JSX.Element> = {
            assignee: (
                <UserSelector
                    value={bulkAssign ? null : projectInstance.assignee}
                    onSelect={onUpdateProjectAssignee}
                />
            ),
        };
        menuItems = [{
            key: `${editField}-selector`,
            label: fieldSelectors[editField],
        }];
    } else {
        menuItems = ProjectActionsItems({
            canAssign,
            startEditField,
            projectId: projectInstance.id,
            pluginActions,
            onExportDataset,
            onImportDataset,
            onBackupProject,
            onTrainProject,
            onDeleteProject,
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
                className: 'cvat-project-actions-menu',
                items: menuItems,
                onClick: onMenuClick,
            }}
        >
            {triggerElement}
        </Dropdown>
    );
}

export default React.memo(ProjectActionsComponent);
