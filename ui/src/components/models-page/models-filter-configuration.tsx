// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// 对齐 cvat-src/cvat-ui/src/components/models-page/models-filter-configuration.tsx。
// 字段名必须与 model-list.ts 里 ModelData 的键一致，否则 json-logic 取不到值，
// 筛选会「点了没反应」。原来的版本抄的是另一类资源的字段（target_url / type），
// 从来没有生效过。

import { Config } from '@react-awesome-query-builder/antd';
import { TFunction } from 'i18next';

export const getConfig = (t: TFunction): Partial<Config> => ({
    fields: {
        name: {
            label: t('Name'),
            type: 'text',
            valueSources: ['value'],
            operators: ['like'],
        },
        description: {
            label: t('Description'),
            type: 'text',
            valueSources: ['value'],
            operators: ['like'],
        },
        owner: {
            label: t('Owner'),
            type: 'text',
            valueSources: ['value'],
            operators: ['like'],
        },
        created_date: {
            label: t('Created date'),
            type: 'datetime',
            operators: ['between', 'greater', 'greater_or_equal', 'less', 'less_or_equal'],
        },
        kind: {
            label: t('Kind'),
            type: 'select',
            valueSources: ['value'],
            operators: ['select_equals'],
            fieldSettings: {
                listValues: [
                    { value: 'detector', title: t('Detector') },
                    { value: 'segmenter', title: t('Segmenter') },
                    { value: 'interactor', title: t('Interactor') },
                    { value: 'tracker', title: t('Tracker') },
                ],
            },
        },
        id: {
            label: 'ID',
            type: 'number',
            operators: ['equal', 'between', 'greater', 'greater_or_equal', 'less', 'less_or_equal'],
            fieldSettings: { min: 0 },
            valueSources: ['value'],
        },
    },
});

export const localStorageRecentCapacity = 10;
export const localStorageRecentKeyword = 'recentlyAppliedModelsFilters';
export const predefinedFilterValues = {};
