// 训练列表的筛选字段。键名必须与 training-list.ts 里 TrainingData 的键一致。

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
        status: {
            label: t('Status'),
            type: 'select',
            valueSources: ['value'],
            operators: ['select_equals'],
            fieldSettings: {
                listValues: [
                    { value: 'queued', title: t('Queued') },
                    { value: 'running', title: t('Training') },
                    { value: 'finished', title: t('Completed') },
                    { value: 'failed', title: t('Failed') },
                ],
            },
        },
        project: {
            label: t('Project'),
            type: 'text',
            valueSources: ['value'],
            operators: ['like'],
        },
        base_model: {
            label: t('Base model'),
            type: 'text',
            valueSources: ['value'],
            operators: ['like'],
        },
        created_date: {
            label: t('Created date'),
            type: 'datetime',
            operators: ['between', 'greater', 'greater_or_equal', 'less', 'less_or_equal'],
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
export const localStorageRecentKeyword = 'recentlyAppliedTrainingsFilters';
export const predefinedFilterValues = {};
