// 训练接口的返回结构（`GET /api/trainings`，见 server/app/api/v1/trainings.py::_run_json）

export type TrainingStatus = 'queued' | 'running' | 'finished' | 'failed';

export interface TrainingRun {
    id: number;
    name: string;
    project_id: number | null;
    project_name: string | null;
    // 「Started by <谁>」用；形状对齐 CVAT 的 owner.username
    owner?: { username?: string };
    status: TrainingStatus;
    phase: 'waiting' | 'preparing' | 'starting' | 'training' | 'stopping' | 'finalizing' | 'done' | 'cancelled' | 'error';
    queue_position?: number;
    progress: number;
    message: string;
    cancelled: boolean;
    resource_peaks?: Record<string, { value: number; at: string }>;
    metrics: Record<string, number | null | undefined>;
    config: {
        epochs?: number;
        imgsz?: number;
        batch?: number;
        device?: string;
        classes?: string[];
        frames?: number;
        copy_warning?: boolean;
        storage?: Record<string, number>;
        task?: string;
        base_model?: string;
        // 验证集占比（0~0.9）；阶段 17 之前的 run 没有这个键
        val_split?: number;
        include_empty?: boolean;
    };
    train_args: Record<string, number | boolean | string>;
    base_model: string;
    has_weights: boolean;
    onnx_status: 'not_applicable' | 'pending' | 'ready' | 'failed';
    weights_ref: string | null;
    dataset_id: number | null;
    owner_id: number | null;
    assignee: { id: number; username: string } | null;
    created_at: string;
    started_at: string | null;
    ended_at: string | null;
    duration_seconds: number | null;
}

export interface BaseModelItem {
    name: string;
    label: string;
    family: string;
    scale: string;
    task: string;
    builtin: boolean;
    trainable?: boolean;
    unavailable_reason?: string | null;
    available: boolean;
    size_bytes: number | null;
}

export interface TrainingCurves {
    epochs: number[];
    series: Record<string, (number | null)[]>;
    source: 'csv' | 'state';
    epochs_total: number;
}

export const ACTIVE_STATUSES: TrainingStatus[] = ['queued', 'running'];

export function isActive(run: TrainingRun): boolean {
    return ACTIVE_STATUSES.includes(run.status);
}
