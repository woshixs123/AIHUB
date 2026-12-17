// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { useTranslation } from 'react-i18next';
import React, { useState } from 'react';
import { DownOutlined, EyeInvisibleFilled, EyeOutlined, RightOutlined } from '@ant-design/icons';

import Text from 'antd/lib/typography/Text';

import { StatesOrdering, Workspace } from 'reducers';
import ObjectItemContainer from 'containers/annotation-page/standard-workspace/objects-side-bar/object-item';
import { ObjectState, ObjectType } from 'cvat-core-wrapper';
import ObjectListHeader from './objects-list-header';

interface Props {
    workspace: Workspace;
    statesHidden: boolean;
    statesLocked: boolean;
    statesCollapsedAll: boolean;
    statesOrdering: StatesOrdering;
    sortedStatesID: number[];
    objectStates: ObjectState[];
    switchLockAllShortcut: string;
    switchHiddenAllShortcut: string;
    showGroundTruth: boolean;
    changeStatesOrdering(value: StatesOrdering): void;
    lockAllStates(): void;
    unlockAllStates(): void;
    collapseAllStates(): void;
    expandAllStates(): void;
    hideAllStates(): void;
    setLayerHidden(layer: number, hidden: boolean): void;
    showAllStates(): void;
    changeShowGroundTruth(): void;
}

function ObjectListComponent(props: Props): JSX.Element {
    const {
        workspace,
        statesHidden,
        statesLocked,
        statesCollapsedAll,
        statesOrdering,
        sortedStatesID,
        objectStates,
        switchLockAllShortcut,
        switchHiddenAllShortcut,
        showGroundTruth,
        changeStatesOrdering,
        lockAllStates,
        unlockAllStates,
        collapseAllStates,
        expandAllStates,
        hideAllStates,
        setLayerHidden,
        showAllStates,
        changeShowGroundTruth,
    } = props;
    const { t } = useTranslation();

    const [collapsedLayers, setCollapsedLayers] = useState(new Set<number>());
    const byLayer = statesOrdering === StatesOrdering.Z_ORDER;
    const layers = new Map<number, number>();
    const visibleLayers = new Set<number>();
    const orderByID = new Map<number, number>();
    if (byLayer) {
        for (const object of objectStates) {
            if (object.objectType !== ObjectType.TAG && object.clientID != null && object.zOrder != null) {
                orderByID.set(object.clientID, object.zOrder);
                if (!object.hidden) visibleLayers.add(object.zOrder);
                layers.set(object.zOrder, (layers.get(object.zOrder) ?? 0) + 1);
            }
        }
    }
    const toggleLayer = (layer: number): void => {
        setCollapsedLayers((previous) => {
            const next = new Set(previous);
            if (next.has(layer)) next.delete(layer);
            else next.add(layer);
            return next;
        });
    };
    return (
        <>
            <ObjectListHeader
                workspace={workspace}
                statesHidden={statesHidden}
                statesLocked={statesLocked}
                statesCollapsed={statesCollapsedAll}
                statesOrdering={statesOrdering}
                switchLockAllShortcut={switchLockAllShortcut}
                switchHiddenAllShortcut={switchHiddenAllShortcut}
                showGroundTruth={showGroundTruth}
                count={objectStates.length}
                changeStatesOrdering={changeStatesOrdering}
                lockAllStates={lockAllStates}
                unlockAllStates={unlockAllStates}
                collapseAllStates={collapseAllStates}
                expandAllStates={expandAllStates}
                hideAllStates={hideAllStates}
                showAllStates={showAllStates}
                changeShowGroundTruth={changeShowGroundTruth}
            />
            <div className='cvat-objects-sidebar-states-list'>
                {sortedStatesID.map(
                    (id: number, index: number): JSX.Element | null => {
                        const zOrder = orderByID.get(id);
                        const collapsed = zOrder !== undefined && collapsedLayers.has(zOrder);
                        const renderZLayer = zOrder !== undefined && zOrder !== orderByID.get(sortedStatesID[index - 1]);
                        if (collapsed && !renderZLayer) return null;

                        return (
                            <React.Fragment key={id}>
                                {renderZLayer && (
                                    <div className='cvat-objects-sidebar-z-layer-mark'>
                                        <button
                                            type='button'
                                            aria-expanded={!collapsed}
                                            onClick={() => toggleLayer(zOrder)}
                                        >
                                            {collapsed ? <RightOutlined /> : <DownOutlined />}
                                            <Text strong>{t('Layer {{zOrder}}', { zOrder })}</Text>
                                            <Text type='secondary'>{layers.get(zOrder)}</Text>
                                        </button>
                                        <button
                                            type='button'
                                            aria-label={visibleLayers.has(zOrder) ?
                                                t('Hide layer {{zOrder}}', { zOrder }) :
                                                t('Show layer {{zOrder}}', { zOrder })}
                                            onClick={() => setLayerHidden(zOrder, visibleLayers.has(zOrder))}
                                        >
                                            {visibleLayers.has(zOrder) ? <EyeOutlined /> : <EyeInvisibleFilled />}
                                        </button>
                                    </div>
                                )}
                                {!collapsed && (
                                    <ObjectItemContainer
                                        objectStates={objectStates}
                                        clientID={id}
                                        allowSimplifyLifecycle
                                    />
                                )}
                            </React.Fragment>
                        );
                    },
                )}
            </div>
        </>
    );
}

export default React.memo(ObjectListComponent);
