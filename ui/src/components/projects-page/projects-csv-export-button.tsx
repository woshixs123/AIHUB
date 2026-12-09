// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { ProjectsQuery } from 'reducers';
import { CSVColumn } from 'utils/csv-writer';
import { getCore, Project } from 'cvat-core-wrapper';
import i18n from 'i18n';
import createCSVExportButton from '../export-csv-button-hoc';

const cvat = getCore();

const columns: CSVColumn<Project>[] = [
    { header: 'ID', accessor: (project) => project.id },
    { header: i18n.t('Name'), accessor: (project) => project.name },
    { header: i18n.t('Project URL'), accessor: (project) => `${window.location.origin}/projects/${project.id}` },
    { header: i18n.t('Owner'), accessor: (project) => project.owner?.username ?? '' },
    { header: i18n.t('Assignee'), accessor: (project) => project.assignee?.username ?? '' },
    { header: i18n.t('Status'), accessor: (project) => project.status },
    { header: i18n.t('Dimension'), accessor: (project) => project.dimension },
    {
        header: i18n.t('Task Subsets'),
        accessor: (project) => (
            project.subsets && project.subsets.length > 0 ?
                project.subsets.join(', ') :
                ''
        ),
    },
    {
        header: i18n.t('Created Date'),
        accessor: (project) => project.createdDate,
    },
    {
        header: i18n.t('Updated Date'),
        accessor: (project) => project.updatedDate,
    },
    { header: i18n.t('Bug Tracker'), accessor: (project) => project.bugTracker ?? '' },
];

const ProjectsCSVExportButton = createCSVExportButton<Project, ProjectsQuery>({
    resourceName: 'projects',
    className: 'cvat-projects-export-csv-button',
    tooltipTitle: i18n.t('Export projects to CSV'),
    columns,
    uniqueKey: 'id',
    fetchPage: async (query) => {
        const projects = await cvat.projects.get(query);
        return {
            results: projects,
            count: projects.count,
        };
    },
});

export default ProjectsCSVExportButton;
