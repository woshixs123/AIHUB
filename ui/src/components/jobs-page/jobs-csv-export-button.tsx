// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { JobsQuery } from 'reducers';
import { CSVColumn } from 'utils/csv-writer';
import { getCore, Job } from 'cvat-core-wrapper';
import i18n from 'i18n';
import createCSVExportButton from '../export-csv-button-hoc';

const cvat = getCore();

const columns: CSVColumn<Job>[] = [
    { header: 'ID', accessor: (job) => job.id },
    { header: i18n.t('Job URL'), accessor: (job) => `${window.location.origin}/tasks/${job.taskId}/jobs/${job.id}` },
    { header: i18n.t('Task ID'), accessor: (job) => job.taskId },
    { header: i18n.t('Task Name'), accessor: (job) => job.taskName ?? '' },
    { header: i18n.t('Task URL'), accessor: (job) => `${window.location.origin}/tasks/${job.taskId}` },
    { header: i18n.t('Project ID'), accessor: (job) => job.projectId },
    { header: i18n.t('Project Name'), accessor: (job) => job.projectName ?? '' },
    { header: i18n.t('Project URL'), accessor: (job) => (job.projectId ? `${window.location.origin}/projects/${job.projectId}` : '') },
    { header: i18n.t('Assignee'), accessor: (job) => job.assignee?.username ?? '' },
    { header: i18n.t('Stage'), accessor: (job) => job.stage },
    { header: i18n.t('State'), accessor: (job) => job.state },
    { header: i18n.t('Type'), accessor: (job) => job.type },
    { header: i18n.t('Start Frame'), accessor: (job) => job.startFrame },
    { header: i18n.t('Stop Frame'), accessor: (job) => job.stopFrame },
    { header: i18n.t('Frame Count'), accessor: (job) => job.stopFrame - job.startFrame + 1 },
    {
        header: i18n.t('Created Date'),
        accessor: (job) => job.createdDate,
    },
    {
        header: i18n.t('Updated Date'),
        accessor: (job) => job.updatedDate,
    },
];

const JobsCSVExportButton = createCSVExportButton<Job, JobsQuery>({
    resourceName: 'jobs',
    className: 'cvat-jobs-export-csv-button',
    tooltipTitle: i18n.t('Export jobs to CSV'),
    columns,
    uniqueKey: 'id',
    fetchPage: async (query) => {
        const jobs = await cvat.jobs.get(query);
        return {
            results: jobs,
            count: jobs.count,
        };
    },
});

export default JobsCSVExportButton;
