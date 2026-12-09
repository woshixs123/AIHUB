// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { useTranslation } from 'react-i18next';
import Select from 'antd/lib/select';
import { JobStage, JobState } from 'cvat-core-wrapper';
import { handleDropdownKeyDown } from 'utils/dropdown-utils';

interface JobStateSelectorProps {
    value: JobState | null;
    onSelect: (newValue: JobState) => void;
}

export function JobStateSelector({ value, onSelect }: Readonly<JobStateSelectorProps>): JSX.Element {
    const { t } = useTranslation();
    const stateLabels: Record<string, string> = {
        [JobState.NEW]: t('new'),
        [JobState.IN_PROGRESS]: t('in progress'),
        [JobState.REJECTED]: t('rejected'),
        [JobState.COMPLETED]: t('completed'),
    };
    return (
        <Select
            className='cvat-job-item-state'
            popupClassName='cvat-job-item-state-dropdown'
            value={value}
            onChange={onSelect}
            onKeyDown={handleDropdownKeyDown}
            placeholder={t('Select a state')}
        >
            <Select.Option value={JobState.NEW}>{stateLabels[JobState.NEW]}</Select.Option>
            <Select.Option value={JobState.IN_PROGRESS}>{stateLabels[JobState.IN_PROGRESS]}</Select.Option>
            <Select.Option value={JobState.REJECTED}>{stateLabels[JobState.REJECTED]}</Select.Option>
            <Select.Option value={JobState.COMPLETED}>{stateLabels[JobState.COMPLETED]}</Select.Option>
        </Select>
    );
}

interface JobStageSelectorProps {
    value: JobStage | null;
    onSelect: (newValue: JobStage) => void;
}

export function JobStageSelector({ value, onSelect }: Readonly<JobStageSelectorProps>): JSX.Element {
    const { t } = useTranslation();
    const stageLabels: Record<string, string> = {
        [JobStage.ANNOTATION]: t('annotation'),
        [JobStage.VALIDATION]: t('validation'),
        [JobStage.ACCEPTANCE]: t('acceptance'),
    };
    return (
        <Select
            className='cvat-job-item-stage'
            popupClassName='cvat-job-item-stage-dropdown'
            value={value}
            onChange={onSelect}
            onKeyDown={handleDropdownKeyDown}
            placeholder={t('Select a stage')}
        >
            <Select.Option value={JobStage.ANNOTATION}>
                {stageLabels[JobStage.ANNOTATION]}
            </Select.Option>
            <Select.Option value={JobStage.VALIDATION}>
                {stageLabels[JobStage.VALIDATION]}
            </Select.Option>
            <Select.Option value={JobStage.ACCEPTANCE}>
                {stageLabels[JobStage.ACCEPTANCE]}
            </Select.Option>
        </Select>
    );
}
