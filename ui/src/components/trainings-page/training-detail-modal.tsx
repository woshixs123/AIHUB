// 训练详情弹窗：概览 / 曲线 / 日志 + 下载 pt / 导出 onnx / 取消 / 删除。
// 结构照 models-page/deployed-model-item.tsx 里的 Modal（width 720 + footer null）。

import React, { useRef, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import Modal from 'antd/lib/modal';
import Tabs from 'antd/lib/tabs';
import Button from 'antd/lib/button';
import Space from 'antd/lib/space';
import Progress from 'antd/lib/progress';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import Descriptions from 'antd/lib/descriptions';
import dayjs from 'dayjs';
import { getCore } from 'cvat-core-wrapper';
import i18n from 'i18n';
import { markKey } from 'i18n/mark-key';
import { formatDuration } from './training-item';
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
    run: TrainingRun | null;
    onClose: () => void;
    onCancel: (run: TrainingRun) => void;
    onDelete: (run: TrainingRun) => void;
    onExportOnnx: (run: TrainingRun) => void;
    onDownloadWeights: (run: TrainingRun) => void;
    exporting: boolean;
    // 只有发起人本人或管理员能停止 / 删除（与列表页同一个判定，见 trainings-page.tsx）
    canManage: boolean;
    // 卡片上点「日志」直接落到日志页签，点卡片本体从概览看起
    initialTab?: 'overview' | 'curves' | 'log';
}

export default function TrainingDetailModal(props: Readonly<Props>): JSX.Element {
    const {
        run, onClose, onCancel, onDelete, onExportOnnx, onDownloadWeights, exporting, canManage,
        initialTab,
    } = props;
    const { t } = useTranslation();
    const curvesLoading = <div className='cvat-training-curves-empty'><Text type='secondary'>{t('Loading…')}</Text></div>;
    const [curves, setCurves] = useState<TrainingCurves | null>(null);
    const [log, setLog] = useState('');
    const [activeTab, setActiveTab] = useState('overview');

    const active = run ? isActive(run) : false;

    const cursor = useRef<{ offset: number; generation: string } | null>(null);
    useEffect(() => {
        cursor.current = null;
        setCurves(null);
        setLog('');
        setActiveTab(initialTab ?? 'overview');
    }, [run?.id, initialTab]);

    useEffect(() => {
        if (!run || activeTab === 'overview') return undefined;
        const controller = new AbortController();
        let timer: number;
        let loading = false;
        const refresh = async (): Promise<void> => {
            if (loading || document.hidden || controller.signal.aborted) return;
            loading = true;
            let more = false;
            try {
                const options = { signal: controller.signal };
                if (activeTab === 'log') {
                    const query = cursor.current ?
                        '?offset=' + cursor.current.offset + '&generation=' + encodeURIComponent(cursor.current.generation) : '';
                    const { data } = await core.server.request('/api/trainings/' + run.id + '/log/tail' + query, options) as {
                        data: { text: string; generation: string; offset: number; reset: boolean; has_more: boolean };
                    };
                    if (controller.signal.aborted) return;
                    cursor.current = { generation: data.generation, offset: data.offset };
                    more = data.has_more;
                    if (data.text || data.reset) {
                        setLog((previous) => {
                            const combined = (data.reset ? '' : previous) + data.text;
                            const lines = combined.replace(/\r\n?/g, '\n').split('\n').slice(-1000).join('\n');
                            const bytes = new TextEncoder().encode(lines);
                            return bytes.length > 524288 ? new TextDecoder().decode(bytes.slice(-524288)) : lines;
                        });
                    }
                } else {
                    const res = await core.server.request('/api/trainings/' + run.id + '/metrics', options) as {
                        data?: TrainingCurves;
                    };
                    if (!controller.signal.aborted) setCurves(res.data ?? null);
                }
            } catch (error) {
                if (activeTab === 'log' && !controller.signal.aborted && !cursor.current) {
                    setLog(i18n.t('Failed to read the log: {{error}}', { error: (error as Error).message }));
                }
            } finally {
                loading = false;
                if ((active || more) && !controller.signal.aborted && !document.hidden) {
                    timer = window.setTimeout(refresh, more ? 80 : 5000);
                }
            }
        };
        const onVisibility = (): void => {
            window.clearTimeout(timer);
            if (!document.hidden) refresh();
        };
        document.addEventListener('visibilitychange', onVisibility);
        refresh();
        return () => {
            controller.abort();
            window.clearTimeout(timer);
            document.removeEventListener('visibilitychange', onVisibility);
        };
    }, [run?.id, run?.status, activeTab, active]);

    if (!run) {
        return <></>;
    }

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
        <Modal
            className='cvat-training-info-modal'
            title={run.name}
            open
            onCancel={onClose}
            footer={null}
            width={720}
        >
            <Space direction='vertical' size={12} style={{ width: '100%' }}>
                <Space size={12} wrap>
                    <Tag color={meta.color}>{t(meta.text)}</Tag>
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
                            children: <pre className='cvat-training-log'>{log || t('(empty log)')}</pre>,
                        },
                    ]}
                />
                <Space size={8} wrap>
                    <Button onClick={() => onDownloadWeights(run)} disabled={!run.has_weights}>
                        {t('Download pt')}
                    </Button>
                    <Button
                        onClick={() => onExportOnnx(run)}
                        loading={exporting}
                        disabled={run.status !== 'finished'}
                    >
                        {t('Export onnx')}
                    </Button>
                    {active && (
                        <Button danger onClick={() => onCancel(run)} disabled={!canManage}>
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
        </Modal>
    );
}
