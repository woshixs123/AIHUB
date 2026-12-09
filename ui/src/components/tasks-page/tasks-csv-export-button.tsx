// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { TasksQuery } from 'reducers';
import { CSVColumn } from 'utils/csv-writer';
import { getCore, Task } from 'cvat-core-wrapper';
import i18n from 'i18n';
import createCSVExportButton from '../export-csv-button-hoc';

const cvat = getCore();

const columns: CSVColumn<Task>[] = [
    { header: 'ID', accessor: (task) => task.id },
    { header: i18n.t('Name'), accessor: (task) => task.name },
    { header: i18n.t('Task URL'), accessor: (task) => `${window.location.origin}/tasks/${task.id}` },
    { header: i18n.t('Project ID'), accessor: (task) => task.projectId },
    { header: i18n.t('Project Name'), accessor: (task) => task.projectName ?? '' },
    { header: i18n.t('Project URL'), accessor: (task) => (task.projectId ? `${window.location.origin}/projects/${task.projectId}` : '') },
    { header: i18n.t('Owner'), accessor: (task) => task.owner?.username ?? '' },
    { header: i18n.t('Assignee'), accessor: (task) => task.assignee?.username ?? '' },
    { header: i18n.t('Status'), accessor: (task) => task.status },
    { header: i18n.t('Mode'), accessor: (task) => task.mode },
    { header: i18n.t('Size'), accessor: (task) => task.size },
    { header: i18n.t('Subset'), accessor: (task) => task.subset ?? '' },
    {
        header: i18n.t('Created Date'),
        accessor: (task) => task.createdDate,
    },
    {
        header: i18n.t('Updated Date'),
        accessor: (task) => task.updatedDate,
    },
    { header: i18n.t('Bug Tracker'), accessor: (task) => task.bugTracker ?? '' },
];

const TasksCSVExportButton = createCSVExportButton<Task, TasksQuery>({
    resourceName: 'tasks',
    className: 'cvat-tasks-export-csv-button',
    tooltipTitle: i18n.t('Export tasks to CSV'),
    columns,
    uniqueKey: 'id',
    fetchPage: async (query) => {
        const tasks = await cvat.tasks.get(query);
        return {
            results: tasks,
            count: tasks.count,
        };
    },
});

export default TasksCSVExportButton;
