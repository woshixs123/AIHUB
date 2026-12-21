// 训练详情页内容：概览 / 曲线 / 日志 + 下载产物 / 取消 / 删除。

import React, { useRef, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import Tabs from 'antd/lib/tabs';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Progress from 'antd/lib/progress';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import Descriptions from 'antd/lib/descriptions';
import { Row, Col } from 'antd/lib/grid';
import dayjs from 'dayjs';
import { getCore } from 'cvat-core-wrapper';
import i18n from 'i18n';
import { subscribe } from '../../live';
import { markKey } from 'i18n/mark-key';
import { formatDuration, phaseLabel } from './training-item';
import {
    TrainingCurves, TrainingRun, TrainingStatus, isActive,
} from './types';

const TrainingCurvesComponent = React.lazy(() => import('./training-curves'));
const core = getCore();

const STATUS_META: Record<TrainingStatus, { text: string; color: string }> = {
    queued: { text: markKey('Queued'), color: 'default' },
    running: { text: markKey('Training'), color: 'processing' },
    finished: { text: markKey('Completed'), color: 'success' },
    failed: { text: markKey('Failed'), color: 'error' },
};

interface Props {
    userId: number;
    run: TrainingRun;
    onCancel: (run: TrainingRun) => void;
    onDelete: (run: TrainingRun) => void;
    onDownloadWeights: (run: TrainingRun) => void;
    onDownloadOnnx: (run: TrainingRun) => void;
    // 只有发起人本人或管理员能停止 / 删除（与列表页同一个判定，见 trainings-page.tsx）
    canManage: boolean;
}

export default function TrainingDetailPanel(props: Readonly<Props>): JSX.Element {
    const {
        run, onCancel, onDelete, onDownloadWeights, onDownloadOnnx, canManage,
    } = props;
    const { t } = useTranslation();
    const curvesLoading = <div className='cvat-training-curves-empty'><Text type='secondary'>{t('Loading…')}</Text></div>;
    const [curves, setCurves] = useState<TrainingCurves | null>(null);
    const [log, setLog] = useState('');
    const [activeTab, setActiveTab] = useState('overview');

    const active = run ? isActive(run) : false;

    const logBox = useRef<HTMLPreElement>(null);
    const follow = useRef(true);
    const pending = useRef('');
    const cursor = useRef<{ offset: number; generation: string } | null>(null);
    useEffect(() => {
        cursor.current = null;
        follow.current = true;
        pending.current = '';
        setCurves(null);
        setLog('');
        setActiveTab('overview');
    }, [run.id]);

    useEffect(() => {
        if (!run || activeTab !== 'curves') return undefined;
        const controller = new AbortController();
        let loading = false;
        const refresh = async (): Promise<void> => {
            if (loading || document.hidden) return;
            loading = true;
            try {
                const res = await core.server.request('/api/trainings/' + run.id + '/metrics', {
                    signal: controller.signal,
                }) as { data?: TrainingCurves };
                if (!controller.signal.aborted) setCurves(res.data ?? null);
            } catch {
                // Keep the previous chart until the next epoch or resume.
            } finally {
                loading = false;
            }
        };
        document.addEventListener('visibilitychange', refresh);
        refresh();
        return () => {
            controller.abort();
            document.removeEventListener('visibilitychange', refresh);
        };
    }, [run?.id, run?.metrics?.epoch, run?.status, activeTab]);

    useEffect(() => {
        if (logBox.current && follow.current) logBox.current.scrollTop = logBox.current.scrollHeight;
    }, [log, activeTab]);

    useEffect(() => {
        if (!run || activeTab !== 'log') return undefined;
        type Chunk = {
            kind: string; text: string; generation: string; offset: number;
            reset: boolean; start: number; has_more: boolean;
        };
        const base = '/api/trainings/' + run.id;
        const controller = new AbortController();
        let flushTimer: number | undefined;
        let retryTimer: number | undefined;
        let replace = false;
        let loading = false;
        let again = false;
        const flush = (): void => {
            window.clearTimeout(flushTimer);
            flushTimer = undefined;
            const addition = pending.current;
            pending.current = '';
            const reset = replace;
            replace = false;
            if (!reset && !addition) return;
            setLog((previous) => {
                const lines = ((reset ? '' : previous) + addition).replace(/\r\n?/g, '\n').split('\n').slice(-1000).join('\n');
                const bytes = new TextEncoder().encode(lines);
                if (bytes.length <= 524288) return lines;
                let start = bytes.length - 524288;
                while ((bytes[start] & 192) === 128) start += 1;
                return new TextDecoder().decode(bytes.slice(start));
            });
        };
        const accept = (chunk: Chunk): void => {
            if (chunk.reset) {
                replace = true;
                pending.current = cursor.current?.generation ?
                    i18n.t('Log rotated. Reloaded the latest lines.') + '\n' : '';
            }
            pending.current = (pending.current + chunk.text).slice(-524288);
            cursor.current = { generation: chunk.generation, offset: chunk.offset };
            if (flushTimer === undefined) flushTimer = window.setTimeout(flush, 150);
        };
        const catchUp = async (): Promise<void> => {
            if (document.hidden || controller.signal.aborted) return;
            window.clearTimeout(retryTimer);
            retryTimer = undefined;
            if (loading) { again = true; return; }
            loading = true;
            try {
                do {
                    again = false;
                    const query = cursor.current ?
                        '?offset=' + cursor.current.offset + '&generation=' + encodeURIComponent(cursor.current.generation) : '';
                    const { data } = await core.server.request(base + '/log/tail' + query, {
                        signal: controller.signal,
                    }) as { data: Chunk };
                    if (controller.signal.aborted || document.hidden) return;
                    accept(data);
                    again = again || data.has_more;
                } while (again && !document.hidden);
            } catch (error) {
                if (controller.signal.aborted || document.hidden) return;
                retryTimer = window.setTimeout(catchUp, 5000);
                if (!cursor.current) {
                    setLog(i18n.t('Failed to read the log: {{error}}', { error: (error as Error).message }));
                }
            } finally {
                loading = false;
            }
        };
        const onChunk = (chunk: Chunk): void => {
            if (chunk.kind === 'revoked' || chunk.kind === 'deleted') {
                controller.abort();
                pending.current = '';
                cursor.current = null;
                setLog('');
                return;
            }
            if (document.hidden && chunk.kind === 'log') return;
            if (chunk.kind === 'end') {
                if (loading) again = true;
                flush();
            }
            if (chunk.kind !== 'log') return;
            if (loading) { again = true; return; }
            if (cursor.current?.generation && (chunk.start == null ||
                (!chunk.reset && (chunk.start !== cursor.current.offset || chunk.generation !== cursor.current.generation)))) {
                catchUp();
            } else accept(chunk);
        };
        let unsubscribe: (() => void) | undefined;
        const connect = (): void => {
            if (document.hidden || unsubscribe) return;
            unsubscribe = subscribe<Chunk>(base + '/logs/stream', props.userId, onChunk, catchUp);
            void catchUp();
        };
        const resume = (): void => {
            if (document.hidden) {
                unsubscribe?.();
                unsubscribe = undefined;
            } else connect();
        };
        document.addEventListener('visibilitychange', resume);
        connect();
        return () => {
            document.removeEventListener('visibilitychange', resume);
            window.clearTimeout(retryTimer);
            unsubscribe?.();
            controller.abort();
            flush();
        };
    }, [run?.id, activeTab, props.userId]);

    const cancelled = run.status === 'failed' && run.cancelled;
    const meta = cancelled ? { text: markKey('Cancelled'), color: 'default' } : STATUS_META[run.status];
    const epoch = (run.metrics?.epoch as number | undefined) ?? 0;
    const totalEpochs = (run.metrics?.epochs as number | undefined) ?? run.config.epochs ?? 0;
    const map50 = run.metrics?.mAP50 as number | undefined;
    const map5095 = run.metrics?.['mAP50-95'] as number | undefined;

    const resources = [
        ['gpu_pct', t('GPU utilization')], ['vram_used', t('GPU memory')],
        ['gpu_temp', t('GPU temperature')], ['cpu_pct', t('CPU usage')],
        ['ram_used', t('System memory')],
    ];
    const overview = (
        <>
            <Descriptions bordered size='small' column={2} className='cvat-training-info'>
                <Descriptions.Item label={t('Project')}>
                    {run.project_name || t('Project #{{id}}', { id: run.project_id })}
                </Descriptions.Item>
                <Descriptions.Item label={t('Base model')}>{run.base_model || '—'}</Descriptions.Item>
                <Descriptions.Item label={t('Task')}>
                    {run.config.task === 'segment' ? t('Segment') : t('Detect')}
                </Descriptions.Item>
                <Descriptions.Item label={t('Settings')}>
                    {t('{{epochs}} epochs · {{imgsz}}px · batch {{batch}}', {
                        epochs: run.config.epochs ?? '?',
                        imgsz: run.config.imgsz ?? '?',
                        batch: run.config.batch ?? '?',
                    })}
                </Descriptions.Item>
                <Descriptions.Item label={t('Validation split')}>
                    {/* 老 run 的 config 里没有这个键（阶段 17 之前的记录），显示 — 而不是 0% */}
                    {typeof run.config.val_split === 'number'
                        ? `${Math.round(run.config.val_split * 100)}%`
                        : '—'}
                </Descriptions.Item>
                <Descriptions.Item label={t('Keep images without labels')}>
                    {run.config.include_empty === false ? t('No') : t('Yes')}
                </Descriptions.Item>
                <Descriptions.Item label={t('Data')}>
                    {t('{{frames}} frames · {{classes}} classes', {
                        frames: run.config.frames ?? '?',
                        classes: run.config.classes?.length ?? '?',
                    })}
                </Descriptions.Item>
                <Descriptions.Item label={t('Duration')}>
                    {formatDuration(run.duration_seconds)}
                </Descriptions.Item>
                <Descriptions.Item label='mAP50'>{map50 == null ? '—' : Number(map50).toFixed(3)}</Descriptions.Item>
                <Descriptions.Item label='mAP50-95'>
                    {map5095 == null ? '—' : Number(map5095).toFixed(3)}
                </Descriptions.Item>
                <Descriptions.Item label={t('Created')}>
                    {dayjs(run.created_at).format('YYYY-MM-DD HH:mm')}
                </Descriptions.Item>
                <Descriptions.Item label={t('Classes')}>
                    {(run.config.classes ?? []).join(', ') || '—'}
                </Descriptions.Item>
            </Descriptions>
            <div className='cvat-training-advanced'>
                <Text strong>{t('Whole-GPU peaks during training')}</Text>
                <div><Text type='secondary'>{t('Includes SAM, auto-annotation and other GPU workloads.')}</Text></div>
                {Object.keys(run.resource_peaks ?? {}).length ? (
                    <Descriptions size='small' column={2} className='cvat-training-info'>
                        {resources.map(([key, label]) => {
                            const peak = run.resource_peaks?.[key];
                            if (!peak) return null;
                            const value = key.endsWith('_used') ? (peak.value / 1048576).toFixed(0) + ' MiB'
                                : peak.value + (key === 'gpu_temp' ? ' °C' : '%');
                            return (
                                <Descriptions.Item key={key} label={label}>
                                    <Space direction='vertical' size={0}>
                                        <Text>{value}</Text>
                                        <Text type='secondary'>{dayjs(peak.at).format('YYYY-MM-DD HH:mm:ss')}</Text>
                                    </Space>
                                </Descriptions.Item>
                            );
                        })}
                    </Descriptions>
                ) : <Text type='secondary'>{t('No data')}</Text>}
            </div>
            {!!Object.keys(run.train_args ?? {}).length && (
                <div className='cvat-training-advanced'>
                    <Text strong>{t('Advanced parameters')}</Text>
                    <Space size={[16, 4]} wrap className='cvat-training-advanced-list'>
                        {Object.entries(run.train_args).map(([key, value]) => (
                            <Text key={key} type='secondary'>{`${key}=${String(value)}`}</Text>
                        ))}
                    </Space>
                </div>
            )}
        </>
    );

    return (
        <Row justify='center' align='top' className='cvat-training-detail-page'>
            <Col span={22} xl={18} xxl={14}>
                <Space direction='vertical' size={12} style={{ width: '100%' }}>
                <Text className='cvat-title'>{run.name}</Text>
                <Space size={12} wrap>
                    <Tag color={meta.color}>{phaseLabel(run) || t(meta.text)}</Tag>
                    <Text type='secondary'>
                        {t('{{epoch}} / {{epochs}} epochs', { epoch, epochs: totalEpochs || '?' })}
                    </Text>
                    <Progress
                        style={{ width: 260 }}
                        percent={Math.round((run.progress || 0) * 100)}
                        size='small'
                        status={active ? 'active' : 'normal'}
                    />
                    {run.message && !active && <Text type='secondary'>{run.message}</Text>}
                </Space>
                <Tabs
                    activeKey={activeTab}
                    onChange={setActiveTab}
                    items={[
                        { key: 'overview', label: t('Overview'), children: overview },
                        {
                            key: 'curves',
                            label: t('Curves'),
                            children: (
                                <React.Suspense fallback={curvesLoading}>
                                    {curves ? <TrainingCurvesComponent curves={curves} active={activeTab === 'curves'} /> : curvesLoading}
                                </React.Suspense>
                            ),
                        },
                        {
                            key: 'log',
                            label: t('Log'),
                            children: <pre className='cvat-training-log' ref={logBox} onScroll={({ currentTarget: box }) => {
                                follow.current = box.scrollHeight - box.clientHeight - box.scrollTop < 24;
                            }}>{log || t('(empty log)')}</pre>,
                        },
                    ]}
                />
                <Space size={8} wrap>
                    <Button onClick={() => onDownloadWeights(run)} disabled={!run.has_weights}>
                        {t('Download pt')}
                    </Button>
                    <Button
                        onClick={() => onDownloadOnnx(run)}
                        disabled={run.status !== 'finished'}
                    >
                        {t('Download onnx')}
                    </Button>
                    {active && (
                        <Button danger onClick={() => onCancel(run)} disabled={!canManage || ['stopping', 'finalizing'].includes(run.phase)}>
                            {t('Cancel')}
                        </Button>
                    )}
                    {!active && (
                        <Button danger onClick={() => onDelete(run)} disabled={!canManage}>
                            {t('Delete')}
                        </Button>
                    )}
                </Space>
                </Space>
            </Col>
        </Row>
    );
}
