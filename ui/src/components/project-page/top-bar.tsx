// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { useHistory } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Row, Col } from 'antd/lib/grid';
import { LeftOutlined, MoreOutlined } from '@ant-design/icons';
import Button from 'antd/lib/button';
import Dropdown from 'antd/lib/dropdown';
import type { DropdownProps } from 'antd/lib/dropdown';
import Text from 'antd/lib/typography/Text';

import { Project } from 'cvat-core-wrapper';
import ActionsMenu from 'components/projects-page/actions-menu';

type DetailsComponentProps = {
    projectInstance: Project;
    onUpdateProject: (project: Project) => Promise<Project>;
} | {
    backPath: string;
    backLabel: string;
    dropdown: DropdownProps;
};

export default function ProjectTopBar(props: DetailsComponentProps): JSX.Element {
    const history = useHistory();
    const { t } = useTranslation();
    const backPath = 'backPath' in props ? props.backPath : '/projects';
    const triggerElement = (
        <Button size='middle' className='cvat-project-page-actions-button'>
            <Text className='cvat-text-color'>{t('Actions')}</Text>
            <MoreOutlined className='cvat-menu-icon' />
        </Button>
    );

    return (
        <Row className='cvat-task-top-bar' justify='space-between' align='middle'>
            <Col>
                <Button
                    className='cvat-back-to-projects-button'
                    onClick={() => {
                        const from = (history.location.state as { returnTo?: string })?.returnTo;
                        if (from?.split('?')[0] === backPath) history.goBack();
                        else history.push(backPath);
                    }}
                    type='link'
                    size='large'
                >
                    <LeftOutlined />
                    {'backLabel' in props ? props.backLabel : t('Back to projects')}
                </Button>
            </Col>
            <Col className='cvat-project-top-bar-actions'>
                {'projectInstance' in props ? (
                    <ActionsMenu {...props} triggerElement={triggerElement} />
                ) : (
                    <Dropdown {...props.dropdown}>
                        {triggerElement}
                    </Dropdown>
                )}
            </Col>
        </Row>
    );
}
