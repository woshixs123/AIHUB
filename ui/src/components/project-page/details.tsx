// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import { useSelector } from 'react-redux';
import { CombinedState } from 'reducers';
import { canAssignProject } from 'components/projects-page/permissions';
import dayjs from 'dayjs';
import { useTranslation } from 'react-i18next';
import { Row, Col } from 'antd/lib/grid';
import Title from 'antd/lib/typography/Title';
import Text from 'antd/lib/typography/Text';

import { getCore, Project, User } from 'cvat-core-wrapper';
import LabelsEditor from 'components/labels-editor/labels-editor';
import BugTrackerEditor from 'components/task-page/bug-tracker-editor';
import UserSelector from 'components/task-page/user-selector';
import MdGuideControl from 'components/md-guide/md-guide-control';

const core = getCore();

type DetailsComponentProps = {
    project: Project;
    onUpdateProject: (project: Project) => Promise<Project>;
} | {
    name: string;
    onRename?: (value: string) => void;
    description: React.ReactNode;
    assignee: Pick<User, 'id' | 'username'> | null;
    onAssign?: (user: User | null) => void;
    children: React.ReactNode;
};

export default function DetailsComponent(props: DetailsComponentProps): JSX.Element {
    const { t } = useTranslation();
    const currentUser = useSelector((state: CombinedState) => state.auth.user);
    const [projectName, setProjectName] = useState('project' in props ? props.project.name : '');
    let name: string;
    let editable: React.ComponentProps<typeof Title>['editable'];
    let description: React.ReactNode;
    let assignee: Pick<User, 'id' | 'username'> | null;
    let onAssign: ((user: User | null) => void) | undefined;
    let content: React.ReactNode;
    if ('project' in props) {
        const { project, onUpdateProject } = props;
        name = projectName;
        editable = {
            onChange: (value: string): void => {
                setProjectName(value);
                project.name = value;
                onUpdateProject(project);
            },
        };
        description = (
            <>
                <Text type='secondary'>
                    {t('Project #{{id}} created', { id: project.id })}
                    {project.owner ? t(' by {{name}}', { name: project.owner.username }) : null}
                    {t(' on {{date}}', { date: dayjs(project.createdDate).format('MMMM Do YYYY') })}
                </Text>
                <MdGuideControl instanceType='project' id={project.id} />
                <BugTrackerEditor
                    instance={project}
                    onChange={(bugTracker): void => {
                        project.bugTracker = bugTracker;
                        onUpdateProject(project);
                    }}
                />
            </>
        );
        assignee = project.assignee;
        if (canAssignProject(project, currentUser)) {
            onAssign = (user) => {
                project.assignee = user;
                onUpdateProject(project);
            };
        }
        content = (
            <LabelsEditor
                labels={project.labels.map((label) => label.toJSON())}
                onSubmit={(labels: any[]): void => {
                    project.labels = labels.map((labelData): any => new core.classes.Label(labelData));
                    onUpdateProject(project);
                }}
            />
        );
    } else {
        name = props.name;
        editable = props.onRename ? { onChange: props.onRename, maxLength: 128 } : false;
        description = <Text type='secondary'>{props.description}</Text>;
        assignee = props.assignee;
        onAssign = props.onAssign;
        content = props.children;
    }

    return (
        <div data-cvat-project-id={'project' in props ? props.project.id : undefined} className='cvat-project-details'>
            <Row>
                <Col>
                    <Title level={4} editable={editable} className='cvat-text-color cvat-project-name'>
                        {name}
                    </Title>
                </Col>
            </Row>
            <Row justify='space-between' className='cvat-project-description'>
                <Col>{description}</Col>
                <Col>
                    <Text type='secondary'>{t('Assignee')}</Text>
                    {onAssign ? <UserSelector value={assignee} onSelect={onAssign} /> :
                        <Text>{assignee?.username || '—'}</Text>}
                </Col>
            </Row>
            {content}
        </div>
    );
}
