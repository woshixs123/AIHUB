// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { TFunction } from 'i18next';
import { getCVATStore } from 'cvat-store';
import i18n, { translate } from 'i18n';
import { KeyMapItem } from 'utils/mousetrap-react';
import { ActionUnion, createAction } from 'utils/redux';

export enum ShortcutsActionsTypes {
    SWITCH_SHORTCUT_DIALOG = 'SWITCH_SHORTCUT_DIALOG',
    UPDATE_SEQUENCE = 'UPDATE_SEQUENCE',
    REGISTER_SHORTCUTS = 'REGISTER_SHORTCUTS',
    SET_SHORTCUTS = 'SET_SHORTCUTS',
    SET_DEFAULT_SHORTCUTS = 'SET_DEFAULT_SHORTCUTS',
}

export const shortcutsActions = {
    switchShortcutsModalVisible: (visible: boolean) => (
        createAction(ShortcutsActionsTypes.SWITCH_SHORTCUT_DIALOG, { visible })
    ),
    registerShortcuts: (shortcuts: Record<string, KeyMapItem>) => (
        createAction(ShortcutsActionsTypes.REGISTER_SHORTCUTS, { shortcuts })
    ),
    updateSequence: (shortcutID: string, updatedSequence: string[]) => (
        createAction(ShortcutsActionsTypes.UPDATE_SEQUENCE, { shortcutID, updatedSequence })
    ),
    setDefaultShortcuts: (shortcuts: Record<string, KeyMapItem>) => (
        createAction(ShortcutsActionsTypes.SET_DEFAULT_SHORTCUTS, { shortcuts })
    ),
};

/**
 * 快捷键名称工厂：`t` 由注册层注入，模块加载时不再求值。
 *
 * 为什么用工厂而不是对象字面量：`name: i18n.t('...')` 在 import 时算一次就是死字符串，
 * 之后切语言（不刷新页面）永远不变。工厂把求值推迟到「注册时」和「语言切换时」。
 */
export type ComponentShortcutsFactory = (t: TFunction) => Record<string, KeyMapItem>;

/** 已注册的工厂。语言切换后要按新语言把 name/description 重算一遍。 */
const componentShortcutsFactories: ComponentShortcutsFactory[] = [];

function localizeShortcuts(factory: ComponentShortcutsFactory): Record<string, KeyMapItem> {
    // 名字按**当前**语言生成；语言切换时再调用一次即可覆盖。
    return factory(translate);
}

/**
 * 注册组件快捷键。
 *
 * - 传对象：老用法，原样 dispatch（对象里的文案已经是死的，不参与语言切换）。
 * - 传工厂：注册时按当前语言生成一次，并登记下来；语言切换时重新生成并覆盖，
 *   这样 `name` / `description` 不需要刷新页面也不需要组件自己订阅。
 *
 * 语言切换后 REGISTER_SHORTCUTS 会改 redux 里的 keyMap，订阅 keyMap 的组件随之重渲染，
 * GlobalHotKeys 的 effect（无依赖数组，每次渲染都跑）再把 applicationKeyMap 刷新成新名字，
 * 快捷键说明弹窗（读 getApplicationKeyMap）即可拿到新语言。3 个 class 组件
 * （canvas-wrapper / objects-list / skeleton-configurator）因此不需要 useTranslation。
 */
export function registerComponentShortcuts(shortcuts: Record<string, KeyMapItem> | ComponentShortcutsFactory): void {
    const store = getCVATStore();
    const { registerShortcuts } = shortcutsActions;

    if (typeof shortcuts === 'function') {
        // 工厂都是模块级常量，同一引用只登记一次；否则重复登记会在切语言时重复 dispatch
        if (!componentShortcutsFactories.includes(shortcuts)) componentShortcutsFactories.push(shortcuts);
        store.dispatch(registerShortcuts(localizeShortcuts(shortcuts)));
        return;
    }

    store.dispatch(registerShortcuts(shortcuts));
}

// 只注册一次监听：工厂数量与组件数相同，逐个订阅会重复 dispatch。
i18n.on('languageChanged', () => {
    if (!componentShortcutsFactories.length) return;
    const store = getCVATStore();
    const { registerShortcuts } = shortcutsActions;
    for (const factory of componentShortcutsFactories) {
        store.dispatch(registerShortcuts(localizeShortcuts(factory)));
    }
});

export type ShortcutsActions = ActionUnion<typeof shortcutsActions>;
