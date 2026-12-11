// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// 移植自 cvat-src/cvat-ui/src/components/models-page/model-list.ts（2.84.1-alpha）。
// 上游在浏览器端做搜索/筛选/排序：数据一次取全，query 变化时只在内存里重算，
// 所以 models-page.tsx 不需要把 query 传给后端（我们的后端也没有这些参数）。

import _ from 'lodash';
import jsonLogic from 'json-logic-js';

import { MLModel } from 'cvat-core-wrapper';
import { ModelsQuery } from 'reducers';

interface ModelData {
    id: string;
    name: string;
    provider: string;
    kind: string;
    owner: string;
    description: string;
    created_date: string;
    updated_date: string;
    labels: string;
}

interface ModelEntry {
    model: MLModel;
    data: ModelData;
}

function modelData(model: MLModel): ModelData {
    return {
        id: String(model.id),
        name: model.name,
        provider: model.provider,
        kind: model.displayKind,
        owner: model.owner,
        description: model.description ?? '',
        created_date: model.createdDate ?? '',
        updated_date: model.updatedDate ?? '',
        labels: model.labels.map((label) => label.name).join(' '),
    };
}

function defaultOrder(models: MLModel[]): MLModel[] {
    // 上游按 provider === 'cvat' 分系统/第三方；本项目的 provider 已经被后端
    // 换成「AIHUB / 上传者用户名」（见 models_api._model_json），不再有 'cvat'，
    // 所以改用语义标记 is_system（source === 'builtin'）。
    const builtInModels = models.filter((model) => model.isSystem);
    const externalModels = models
        .filter((model) => !model.isSystem)
        .sort((left, right) => (
            new Date(left.createdDate || 0).valueOf() - new Date(right.createdDate || 0).valueOf()
        ));

    return [...builtInModels, ...externalModels];
}

export function filterModels(models: MLModel[], query: ModelsQuery): MLModel[] {
    let entries: ModelEntry[] = models.map((model) => ({ model, data: modelData(model) }));

    if (query.search) {
        const phrase = query.search.trim().toLowerCase();
        if (phrase) {
            entries = entries.filter(({ data }) => Object.values(data)
                .some((value) => String(value).toLowerCase().includes(phrase)));
        }
    }

    if (query.filter) {
        try {
            const filter = JSON.parse(query.filter);
            entries = entries.filter(({ data }) => jsonLogic.apply(filter, data));
        } catch (_error) {
            // Ignore malformed filters supplied manually in the URL.
        }
    }

    if (!query.sort) {
        return defaultOrder(entries.map(({ model }) => model));
    }

    const fields = query.sort.split(',').filter(Boolean);
    const orders = fields.map((field) => (field.startsWith('-') ? 'desc' : 'asc'));
    const iteratees = fields.map((field) => {
        const key = field.replace(/^-/, '') as keyof ModelData;
        return ({ data, model }: ModelEntry): string | number => {
            if (key === 'id' && typeof model.id === 'number') {
                return model.id;
            }
            const value = data[key];
            return typeof value === 'string' ? value.toLowerCase() : value;
        };
    });

    return _.orderBy(entries, iteratees, orders).map(({ model }) => model);
}
