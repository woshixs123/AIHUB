// 查询构建器（@react-awesome-query-builder）外壳文案的本地化。
//
// 背景：资源页与标注页的筛选器移植自 CVAT，上游只覆盖了 `fields`（字段名/选项名），
// `settings` / `operators` / `conjunctions` 全部沿用包里自带的英文默认值
// （node_modules/@react-awesome-query-builder/core/esm/config/default.js 的 settings、
// config/index.js 的 operators 与 conjunctions）。所以字段下拉是中文、旁边
// 「Select field」「Add rule」「AND」还是英文。
//
// 两条实现约束：
//   1. **必须深合并**。QB 的装配是浅合并（`{...AntdConfig, ...overrides}`），
//      若只交一份含少数字段的 `operators`，其余运算符会被整体冲掉、筛选器直接崩。
//      所以这里每一项都 `{...AntdConfig.xxx[name], label: ...}`。
//   2. **只翻有词义的**。`==` `!=` `<` `>` 这类符号保持原样，中文界面下也是这个习惯。
//
// 翻译 key 用英文原文（项目约定），中文在 locales/zh.json；这里是把 key 放进映射表
// 再 `t()`，属于「值当 key 用」，因此都过 markKey 让 i18n 门禁能校验。

import { AntdConfig, Config } from '@react-awesome-query-builder/antd';
import type { TFunction } from 'i18next';

import { markKey } from 'i18n/mark-key';

// 运算符：key 是 QB 的 operator 名，value 是翻译 key（英文原文）。
const OPERATOR_LABELS: Record<string, string> = {
    like: 'Contains',
    not_like: 'Not contains',
    starts_with: 'Starts with',
    ends_with: 'Ends with',
    between: 'Between',
    not_between: 'Not between',
    is_empty: 'Is empty',
    is_not_empty: 'Is not empty',
    is_null: 'Is null',
    is_not_null: 'Is not null',
    select_any_in: 'Any in',
    select_not_any_in: 'Not in',
    multiselect_contains: 'Contains',
    multiselect_not_contains: 'Not contains',
    multiselect_equals: 'Equals',
    multiselect_not_equals: 'Not equals',
    proximity: 'Proximity search',
    some: 'Some',
    all: 'All',
};

export function getQbLocale(t: TFunction): Pick<Config, 'settings' | 'operators' | 'conjunctions'> {
    const operators = { ...AntdConfig.operators };
    for (const [name, key] of Object.entries(OPERATOR_LABELS)) {
        const operator = operators[name];
        if (operator) {
            operators[name] = { ...operator, label: t(markKey(key)) };
        }
    }

    return {
        settings: {
            ...AntdConfig.settings,
            valueLabel: t(markKey('Value')),
            valuePlaceholder: t(markKey('Value')),
            fieldLabel: t(markKey('Field')),
            operatorLabel: t(markKey('Operator')),
            funcLabel: t(markKey('Function')),
            fieldPlaceholder: t(markKey('Select field')),
            funcPlaceholder: t(markKey('Select function')),
            operatorPlaceholder: t(markKey('Select operator')),
            lockLabel: t(markKey('Lock')),
            lockedLabel: t(markKey('Locked')),
            deleteLabel: t(markKey('Delete')),
            addGroupLabel: t(markKey('Add group')),
            addCaseLabel: t(markKey('Add condition')),
            addDefaultCaseLabel: t(markKey('Add default condition')),
            defaultCaseLabel: t(markKey('Default:')),
            addRuleLabel: t(markKey('Add rule')),
            addSubRuleLabel: t(markKey('Add sub rule')),
            addSubGroupLabel: t(markKey('Add sub group')),
            delGroupLabel: t(markKey('Delete')),
            notLabel: t(markKey('Not')),
            fieldSourcesPopupTitle: t(markKey('Select source')),
            valueSourcesPopupTitle: t(markKey('Select value source')),
            loadMoreLabel: t(markKey('Load more...')),
            loadingMoreLabel: t(markKey('Loading more...')),
            typeToSearchLabel: t(markKey('Type to search')),
            loadingLabel: t(markKey('Loading...')),
            notFoundLabel: t(markKey('Not found')),
        },
        operators,
        conjunctions: {
            ...AntdConfig.conjunctions,
            AND: { ...AntdConfig.conjunctions.AND, label: t(markKey('And')) },
            OR: { ...AntdConfig.conjunctions.OR, label: t(markKey('Or')) },
        },
    };
}
