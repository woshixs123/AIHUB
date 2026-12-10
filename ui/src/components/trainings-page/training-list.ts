// AIHUB 训练卡片列表的搜索/排序/筛选
//
// 照 cvat-src/cvat-ui/src/components/models-page/model-list.ts 的写法移植：
// 数据一次取全（训练列表本来就不分页，接口也没有 page 参数），query 变化时
// 只在内存里重算。filter 交给 json-logic，排序交给 lodash。

import _ from 'lodash';
import jsonLogic from 'json-logic-js';

import { TrainingsQuery } from 'reducers';
import { TrainingRun } from './types';

interface TrainingData {
    id: string;
    name: string;
    status: string;
    project: string;
    base_model: string;
    owner: string;
    created_date: string;
    updated_date: string;
}

interface TrainingEntry {
    run: TrainingRun;
    data: TrainingData;
}

function trainingData(run: TrainingRun): TrainingData {
    return {
        id: String(run.id),
        name: run.name,
        status: run.status,
        project: run.project_name ?? '',
        base_model: run.base_model ?? '',
        owner: String(run.owner_id ?? ''),
        created_date: run.created_at ?? '',
        updated_date: run.ended_at ?? run.created_at ?? '',
    };
}

function defaultOrder(runs: TrainingRun[]): TrainingRun[] {
    // 新任务在前：训练是有先后顺序的，默认按 id 倒序（接口也是这个顺序）。
    return [...runs].sort((left, right) => Number(right.id) - Number(left.id));
}

export function filterTrainings(runs: TrainingRun[], query: TrainingsQuery): TrainingRun[] {
    let entries: TrainingEntry[] = runs.map((run) => ({ run, data: trainingData(run) }));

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
            // 手改 URL 里的 filter 时可能出现坏 JSON，忽略即可（上游同款）
        }
    }

    if (!query.sort) {
        return defaultOrder(entries.map(({ run }) => run));
    }

    const fields = query.sort.split(',').filter(Boolean);
    const orders = fields.map((field) => (field.startsWith('-') ? 'desc' : 'asc'));
    const iteratees = fields.map((field) => {
        const key = field.replace(/^-/, '') as keyof TrainingData;
        return ({ data }: TrainingEntry): string | number => {
            const value = data[key];
            // id 按数字比，否则 "10" < "9"
            if (key === 'id') {
                return Number(value);
            }
            return typeof value === 'string' ? value.toLowerCase() : value;
        };
    });

    return _.orderBy(entries, iteratees, orders).map(({ run }) => run);
}
