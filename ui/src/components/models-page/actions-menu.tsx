// Copyright (C) 2020-2025 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import Dropdown from 'antd/lib/dropdown';
import Modal from 'antd/lib/modal';
import notification from 'antd/lib/notification';
import { useTranslation } from 'react-i18next';
import { useDispatch } from 'react-redux';
import { MLModel } from 'cvat-core-wrapper';
import { usePlugins } from 'utils/hooks';
import { CombinedState } from 'reducers';
import { MenuProps } from 'antd/lib/menu';
import { useSelector } from 'react-redux';
import { shallowEqual } from 'utils/redux';
import { deleteModelAsync } from 'actions/models-actions';

interface ModelActionsProps {
    model: MLModel;
    triggerElement: (menuItems: NonNullable<MenuProps['items']>) => JSX.Element | null;
    dropdownTrigger?: ('click' | 'hover' | 'contextMenu')[];
}

function ModelActionsComponent(props: Readonly<ModelActionsProps>): JSX.Element | null {
    const {
        model,
        triggerElement,
        dropdownTrigger,
    } = props;
    const {
        interactors,
        detectors,
        trackers,
        reid,
        selectedIds,
    } = useSelector((state: CombinedState) => ({
        interactors: state.models.interactors,
        detectors: state.models.detectors,
        trackers: state.models.trackers,
        reid: state.models.reid,
        selectedIds: state.models.selected,
    }), shallowEqual);

    const allModels = [
        ...interactors,
        ...detectors,
        ...trackers,
        ...reid,
    ];

    const menuPlugins = usePlugins(
        (state: CombinedState) => state.plugins.components.modelsPage.modelItem.menu.items,
        { model },
        { allModels, selectedIds },
    );
    const menuItems: [NonNullable<MenuProps['items']>[0], number][] = [];
    menuItems.push(...menuPlugins
        .map(({ component, weight }): typeof menuItems[0] => [component({
            targetProps: props, targetState: { allModels, selectedIds },
        }) as any, weight]),
    );

    const dispatch = useDispatch();
    const { t } = useTranslation();

    // AIHUB 扩展：上游模型页没有删除入口（模型是服务端注册的 serverless 函数），
    // 本项目的模型由用户导入 / 训练产生，需要能删。系统自带模型
    // （后端 source='builtin'，is_system=true）不渲染入口，后端另有 403 兜底。
    if (model.isDeletable) {
        menuItems.push([{
            key: 'delete-model',
            danger: true,
            label: t('Delete'),
            onClick: (): void => {
                Modal.confirm({
                    title: t('Delete the model "{{name}}"?', { name: model.name }),
                    content: t('The model card and its weights on the disk will be removed. This cannot be undone.'),
                    okText: t('Delete'),
                    okButtonProps: { danger: true },
                    cancelText: t('Cancel'),
                    onOk: async (): Promise<void> => {
                        try {
                            await dispatch(deleteModelAsync(model));
                            notification.success({ message: t('The model has been deleted') });
                        } catch (error) {
                            notification.error({
                                message: t('Could not delete the model'),
                                description: (error as Error).message,
                            });
                        }
                    },
                });
            },
        }, 1000]);
    }

    // Sort menu items by weight before passing to Dropdown
    const sortedMenuItems = [...menuItems].sort((menuItem1, menuItem2) => menuItem1[1] - menuItem2[1]);
    const finalMenuItems = sortedMenuItems.map((menuItem) => menuItem[0]);

    const renderedTrigger = triggerElement(finalMenuItems);
    if (!renderedTrigger) {
        return null;
    }

    return (
        <Dropdown
            trigger={dropdownTrigger || ['click']}
            destroyPopupOnHide
            menu={{
                items: finalMenuItems,
                triggerSubMenuAction: 'click',
            }}
        >
            {renderedTrigger}
        </Dropdown>
    );
}

export default React.memo(ModelActionsComponent);
