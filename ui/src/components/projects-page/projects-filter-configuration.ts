// Copyright (C) 2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { Config } from '@react-awesome-query-builder/antd';
import asyncFetchUsers from 'components/resource-sorting-filtering/request-users';
import { TFunction } from 'i18next';
import { markKey } from 'i18n/mark-key';
import i18n from 'i18n';

// i18n: 过滤字段标签是模块级常量（ResourceFilterHOC 在模块加载时创建），
// 用 i18n.t 直接求值 —— 切语言后需刷新页面才更新，与上游「常量配置」结构保持一致。
export const getConfig = (t: TFunction): Partial<Config> => ({
    fields: {
        id: {
            label: 'ID',
            type: 'number',
            operators: ['equal', 'between', 'greater', 'greater_or_equal', 'less', 'less_or_equal'],
            fieldSettings: { min: 0 },
            valueSources: ['value'],
        },
        name: {
            label: t('Name'),
            type: 'text',
            valueSources: ['value'],
            operators: ['like'],
        },
        assignee: {
            label: t('Assignee'),
            type: 'select',
            valueSources: ['value'],
            operators: ['select_equals'],
            fieldSettings: {
                useAsyncSearch: true,
                forceAsyncSearch: true,
                asyncFetch: asyncFetchUsers,
            },
        },
        owner: {
            label: t('Owner'),
            type: 'select',
            valueSources: ['value'],
            operators: ['select_equals'],
            fieldSettings: {
                useAsyncSearch: true,
                forceAsyncSearch: true,
                asyncFetch: asyncFetchUsers,
            },
        },
        updated_date: {
            label: t('Last updated'),
            type: 'datetime',
            operators: ['between', 'greater', 'greater_or_equal', 'less', 'less_or_equal'],
        },
        status: {
            label: t('Status'),
            type: 'select',
            valueSources: ['value'],
            operators: ['select_equals', 'select_any_in', 'select_not_any_in'],
            fieldSettings: {
                listValues: [
                    { value: 'annotation', title: t('Annotation') },
                    { value: 'validation', title: t('Validation') },
                    { value: 'completed', title: t('Completed') },
                ],
            },
        },
    },
});

export const localStorageRecentCapacity = 10;
export const localStorageRecentKeyword = 'recentlyAppliedProjectsFilters';

// key 保持英文原文：它同时是「预设筛选」的身份标识（localStorage 与过滤串都对得上），
// 显示时由 filtering.tsx 用 t(key) 翻译。
export const predefinedFilterValues = {
    [markKey('Assigned to me')]: '{"and":[{"==":[{"var":"assignee"},"<username>"]}]}',
    [markKey('Owned by me')]: '{"and":[{"==":[{"var":"owner"},"<username>"]}]}',
    [markKey('Not completed')]: '{"!":{"and":[{"==":[{"var":"status"},"completed"]}]}}',
};
