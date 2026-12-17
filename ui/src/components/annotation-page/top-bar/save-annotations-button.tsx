// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useMemo, useRef } from 'react';
import { useSelector, useDispatch } from 'react-redux';
import { shallowEqual } from 'utils/redux';
import Icon from '@ant-design/icons';
import Button from 'antd/lib/button';
import message from 'antd/lib/message';

import { CombinedState } from 'reducers';
import { registerComponentShortcuts } from 'actions/shortcuts-actions';
import CVATTooltip from 'components/common/cvat-tooltip';
import GlobalHotKeys from 'utils/mousetrap-react';
import { ShortcutScope } from 'utils/enums';
import { subKeyMap } from 'utils/component-subkeymap';
import { saveAnnotationsAsync } from 'actions/annotation-actions';
import { SaveIcon } from 'icons';
import { useTranslation } from 'react-i18next';
import { TFunction } from 'i18next';

const getComponentShortcuts = (t: TFunction) => ({
    SAVE_JOB: {
        name: t('Save the job'),
        description: t('Submit unsaved changes of annotations to the server'),
        sequences: ['ctrl+s'],
        scope: ShortcutScope.ANNOTATION_PAGE,
    },
});

registerComponentShortcuts(getComponentShortcuts);

function SaveAnnotationsButton() {
    const { t } = useTranslation();
    const componentShortcuts = useMemo(() => getComponentShortcuts(t), [t]);
    const dispatch = useDispatch();
    const { isSaving, keyMap, normKeyMap } = useSelector((state: CombinedState) => ({
        isSaving: state.annotation.annotations.saving.uploading,
        keyMap: state.shortcuts.keyMap,
        normKeyMap: state.shortcuts.normalizedKeyMap,
    }), shallowEqual);

    const pending = useRef(false);
    const save = async (): Promise<void> => {
        if (pending.current || isSaving) return;
        pending.current = true;
        message.destroy('annotation-save');
        try {
            await dispatch(saveAnnotationsAsync());
            message.success({
                key: 'annotation-save',
                content: t('Annotations saved'),
                duration: 2,
            });
        } catch {
            // SAVE_ANNOTATIONS_FAILED already displays the server error.
        } finally {
            pending.current = false;
        }
    };

    const handlers: Record<keyof typeof componentShortcuts, (event?: KeyboardEvent) => void> = {
        SAVE_JOB: (event: KeyboardEvent | undefined) => {
            event?.preventDefault();
            void save();
        },
    };

    return (
        <>
            <GlobalHotKeys keyMap={subKeyMap(componentShortcuts, keyMap)} handlers={handlers} />
            <CVATTooltip overlay={t('Save current changes {{normKeyMap_SAVE_JOB}}', { normKeyMap_SAVE_JOB: normKeyMap.SAVE_JOB })}>
                <Button
                    type='link'
                    onClick={save}
                    aria-busy={isSaving}
                    disabled={isSaving}
                    className={isSaving ? 'cvat-annotation-header-save-button cvat-annotation-disabled-header-button' :
                        'cvat-annotation-header-save-button cvat-annotation-header-button'}
                >
                    <Icon component={SaveIcon} />
                    {isSaving ? t('Saving...') : t('Save')}
                </Button>
            </CVATTooltip>
        </>
    );
}

function SaveAnnotationsButtonWrap(): JSX.Element {
    const overrides = useSelector(
        (state: CombinedState) => state.plugins.overridableComponents.annotationPage.header.saveAnnotationButton,
    );

    if (overrides.length) {
        const [Component] = overrides.slice(-1);
        return <Component />;
    }

    return <SaveAnnotationsButton />;
}

export default React.memo(SaveAnnotationsButtonWrap);
