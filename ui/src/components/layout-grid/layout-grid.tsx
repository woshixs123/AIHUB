// Copyright (C) 2020-2022 Intel Corporation
//
// SPDX-License-Identifier: MIT

import React, { useCallback, useMemo, useState } from 'react';
import ReactDOM from 'react-dom';
import { useSelector } from 'react-redux';

import GlobalHotKeys from 'utils/mousetrap-react';
import { CombinedState } from 'reducers';
import './styles.scss';
import { ShortcutScope } from 'utils/enums';
import { registerComponentShortcuts } from 'actions/shortcuts-actions';
import { subKeyMap } from 'utils/component-subkeymap';
import { useTranslation } from 'react-i18next';
import { TFunction } from 'i18next';

const getComponentShortcuts = (t: TFunction) => ({
    TOGGLE_ANNOTATION_PAGE: {
        name: t('Toggle layout grid'),
        description: t('The grid is used to UI development'),
        sequences: ['ctrl+alt+enter'],
        scope: ShortcutScope.GENERAL,
    },
});

registerComponentShortcuts(getComponentShortcuts);

const LayoutGrid = (): React.ReactPortal => {
    const { t } = useTranslation();
    const componentShortcuts = useMemo(() => getComponentShortcuts(t), [t]);
    const [showGrid, setShowGrid] = useState(false);
    const keyMap = useSelector((state: CombinedState) => state.shortcuts.keyMap);
    const toggleLayoutGrid = useCallback((): void => {
        setShowGrid((prevState: boolean) => !prevState);
    }, [showGrid]);

    const handlers: Record<keyof typeof componentShortcuts, (event?: KeyboardEvent) => void> = {
        TOGGLE_ANNOTATION_PAGE: toggleLayoutGrid,
    };

    const portalContent: JSX.Element = (
        <GlobalHotKeys keyMap={subKeyMap(componentShortcuts, keyMap)} handlers={handlers}>
            <>
                {showGrid && <div className='grid sm' />}
                {showGrid && <div className='grid lg' />}
            </>
        </GlobalHotKeys>
    );

    return ReactDOM.createPortal(portalContent, document.getElementById('layout-grid') as HTMLElement);
};

export default LayoutGrid;
