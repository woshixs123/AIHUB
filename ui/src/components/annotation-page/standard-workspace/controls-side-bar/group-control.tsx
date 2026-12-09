// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import Icon from '@ant-design/icons';

import { GroupIcon } from 'icons';
import CVATTooltip from 'components/common/cvat-tooltip';
import { useSelector } from 'react-redux';
import { CombinedState } from 'reducers';
import { Canvas3d } from 'cvat-canvas3d-wrapper';
import { Canvas } from 'cvat-canvas-wrapper';
import { useTranslation } from 'react-i18next';

export interface Props {
    disabled?: boolean;
    dynamicIconProps: Record<string, any>;
    canvasInstance: Canvas | Canvas3d;
}

function GroupControl(props: Props): JSX.Element {
    const { t } = useTranslation();
    const {
        disabled,
        dynamicIconProps,
        canvasInstance,
    } = props;

    const { normalizedKeyMap } = useSelector((state: CombinedState) => state.shortcuts);

    const title = [];
    if (canvasInstance instanceof Canvas) {
        title.push(t('Group shapes {{normalizedKeyMap_SWITCH_GROUP_MODE_STANDARD_CONTROLS}}', { normalizedKeyMap_SWITCH_GROUP_MODE_STANDARD_CONTROLS: normalizedKeyMap.SWITCH_GROUP_MODE_STANDARD_CONTROLS }));
        title.push(t('Select and press {{normalizedKeyMap_RESET_GROUP_STANDARD_CONTROLS}} to reset a group.', { normalizedKeyMap_RESET_GROUP_STANDARD_CONTROLS: normalizedKeyMap.RESET_GROUP_STANDARD_CONTROLS }));
    } else if (canvasInstance instanceof Canvas3d) {
        title.push(t('Group shapes/tracks {{normalizedKeyMap_SWITCH_GROUP_MODE_STANDARD_3D_CONTROLS}}', { normalizedKeyMap_SWITCH_GROUP_MODE_STANDARD_3D_CONTROLS: normalizedKeyMap.SWITCH_GROUP_MODE_STANDARD_3D_CONTROLS }));
        title.push(t('Select and press {{normalizedKeyMap_RESET_GROUP_STANDARD_3D_CONTROLS}} to reset a group.', { normalizedKeyMap_RESET_GROUP_STANDARD_3D_CONTROLS: normalizedKeyMap.RESET_GROUP_STANDARD_3D_CONTROLS }));
    }

    return disabled ? (
        <Icon className='cvat-group-control cvat-disabled-canvas-control' component={GroupIcon} />
    ) : (
        <CVATTooltip title={title.join(' ')} placement='right'>
            <Icon {...dynamicIconProps} component={GroupIcon} />
        </CVATTooltip>
    );
}

Object.assign(GroupControl, { displayName: 'GroupControl' });
export default React.memo(GroupControl);
