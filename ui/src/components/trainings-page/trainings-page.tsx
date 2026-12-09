// AIHUB 训练页：发起 YOLO 训练、看进度/指标、看日志、下载权重

import './styles.scss';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Modal from 'antd/lib/modal';
import Progress from 'antd/lib/progress';
import Select from 'antd/lib/select';
import Space from 'antd/lib/space';
import Table from 'antd/lib/table';
import Tag from 'antd/lib/tag';
import Text from 'antd/lib/typography/Text';
import Title from 'antd/lib/typography/Title';
import message from 'antd/lib/message';
import dayjs from 'dayjs';
import { useTranslation } from 'react-i18next';
import i18n from 'i18n';
import { markKey } from 'i18n/mark-key';
import { getCore } from 'cvat-core-wrapper';

const core = getCore();

interface Run {
    id: number;
    name: string;
    project_id: number | null;
    project_name: string | null;
    status: 'queued' | 'running' | 'finished' | 'failed';
    progress: number;
    message: string;
    cancelled: boolean;
    metrics: Record<string, number | null | undefined>;
    config: {
        epochs?: number;
        imgsz?: number;
        batch?: number;
        device?: string;
        classes?: string[];
        frames?: number;
    };
    base_model: string;
    has_weights: boolean;
    created_at: string;
    started_at: string | null;
    ended_at: string | null;
    duration_seconds: number | null;
}

interface ProjectOption {
    id: number;
    name: string;
}

interface Preset {
    name: string;
    label: string;
}

// 渲染处是 t(meta.text)，参数非字面量 → 用 markKey 标记，门禁才校验得到。
const STATUS_META: Record<Run['status'], { text: string; color: string }> = {
    queued: { text: markKey('Queued'), color: 'default' },
    running: { text: markKey('Training'), color: 'processing' },
    finished: { text: markKey('Completed'), color: 'success' },
    failed: { text: markKey('Failed'), color: 'error' },
};

const ACTIVE = new Set(['queued', 'running']);

function formatDuration(seconds: number | null | undefined): string {
    if (!seconds || seconds < 0) return '—';
    if (seconds < 60) return i18n.t('{{seconds}} s', { seconds });
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return i18n.t('{{minutes}} min {{seconds}} s', { minutes, seconds: seconds % 60 });
    return i18n.t('{{hours}} h {{minutes}} min', { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
}

function TrainingsPage(): JSX.Element {
    const { t } = useTranslation();
    const [runs, setRuns] = useState<Run[]>([]);
    const [loading, setLoading] = useState(false);
    const [projects, setProjects] = useState<ProjectOption[]>([]);
    const [presets, setPresets] = useState<Preset[]>([]);
    const [gpu, setGpu] = useState<{ cuda: boolean; device_name: string }>({ cuda: false, device_name: '' });
    const [createOpen, setCreateOpen] = useState(false);
    const [importOpen, setImportOpen] = useState(false);
    const [importName, setImportName] = useState('');
    const [importFile, setImportFile] = useState<File | null>(null);
    const [importCover, setImportCover] = useState<File | null>(null);
    const [importing, setImporting] = useState(false);
    const [logRun, setLogRun] = useState<Run | null>(null);
    const [logText, setLogText] = useState('');
    const [form, setForm] = useState({
        projectId: undefined as number | undefined,
        name: '',
        baseModel: 'yolo11n.pt',
        epochs: 50,
        imgsz: 640,
        batch: 8,
    });

    const fetchRuns = useCallback(async (silent = false) => {
        if (!silent) setLoading(true);
        try {
            const res = await core.server.request('/api/trainings', {}) as {
                data?: { results?: Run[] };
            };
            setRuns(res.data?.results ?? []);
        } catch (error) {
            if (!silent) {
                message.error(i18n.t('Failed to load the training list: {{error}}', {
                    error: (error as Error).message,
                }));
            }
        } finally {
            if (!silent) setLoading(false);
        }
    }, []);

    const loadMeta = useCallback(async () => {
        try {
            const [projectRes, presetRes] = await Promise.all([
                core.server.request('/api/projects?page_size=200', {}),
                core.server.request('/api/trainings/presets', {}),
            ]) as Array<{ data?: any }>;
            setProjects((projectRes.data?.results ?? []).map((p: ProjectOption) => ({ id: p.id, name: p.name })));
            setPresets(presetRes.data?.base_models ?? []);
            setGpu(presetRes.data?.gpu ?? { cuda: false, device_name: '' });
        } catch (error) {
            message.error(i18n.t('Failed to load the training settings: {{error}}', {
                error: (error as Error).message,
            }));
        }
    }, []);

    useEffect(() => {
        fetchRuns();
        loadMeta();
    }, [fetchRuns, loadMeta]);

    const hasActive = useMemo(() => runs.some((run) => ACTIVE.has(run.status)), [runs]);

    useEffect(() => {
        if (!hasActive) return undefined;
        const timer = setInterval(() => fetchRuns(true), 3000);
        return () => clearInterval(timer);
    }, [hasActive, fetchRuns]);

    const submit = useCallback(async () => {
        if (!form.projectId) {
            message.warning(t('Please select a project'));
            return;
        }
        try {
            await core.server.request('/api/trainings', {
                method: 'POST',
                data: {
                    project_id: form.projectId,
                    name: form.name.trim(),
                    base_model: form.baseModel,
                    epochs: form.epochs,
                    imgsz: form.imgsz,
                    batch: form.batch,
                    // 平台只允许 GPU：设备固定 0，不再按有没有卡切换成 ''
                    device: '0',
                },
            });
            message.success(t('The training has been submitted, the progress will be refreshed automatically'));
            setCreateOpen(false);
            setForm({ ...form, name: '' });
            await fetchRuns(true);
        } catch (error) {
            message.error(t('Failed to submit: {{error}}', { error: (error as Error).message }));
        }
    }, [form, fetchRuns]);

    const act = useCallback(async (url: string, okText: string) => {
        try {
            await core.server.request(url, { method: 'POST' });
            message.success(okText);
            await fetchRuns(true);
        } catch (error) {
            message.error((error as Error).message);
        }
    }, [fetchRuns]);

    const importModel = useCallback(async () => {
        if (!importFile) {
            message.warning(t('Please select a .onnx or .pt weights file'));
            return;
        }
        setImporting(true);
        try {
            const form = new FormData();
            form.append('file', importFile);
            form.append('name', importName.trim());
            if (importCover) {
                form.append('cover', importCover);
            }
            const created = await core.server.request('/api/models', {
                method: 'POST',
                data: form,
            }) as { data?: { name?: string; labels?: string[] } };
            const labels = created.data?.labels ?? [];
            message.success(
                t('Imported "{{name}}": {{count}} classes. ', {
                    name: created.data?.name ?? '',
                    count: labels.length,
                }) + t('You can use it in Actions → Automatic annotation on the tasks page'),
            );
            setImportOpen(false);
            setImportFile(null);
            setImportCover(null);
            setImportName('');
        } catch (error) {
            message.error(t('Failed to import: {{error}}', { error: (error as Error).message }));
        } finally {
            setImporting(false);
        }
    }, [importFile, importCover, importName]);

    const openLog = useCallback(async (run: Run) => {
        setLogRun(run);
        setLogText(i18n.t('Loading…'));
        try {
            const res = await core.server.request(`/api/trainings/${run.id}/log`, {
                responseType: 'text',
            }) as { data?: string };
            setLogText(res.data || i18n.t('(empty log)'));
        } catch (error) {
            setLogText(i18n.t('Failed to read the log: {{error}}', {
                error: (error as Error).message,
            }));
        }
    }, []);

    const columns = [
        {
            title: t('Training'),
            key: 'name',
            render: (_: unknown, run: Run) => (
                <Space direction='vertical' size={2}>
                    <Text strong>{run.name}</Text>
                    <Text type='secondary'>
                        {run.project_name || t('Project #{{id}}', { id: run.project_id })}
                    </Text>
                </Space>
            ),
        },
        {
            title: t('Status'),
            dataIndex: 'status',
            width: 100,
            render: (value: Run['status'], run: Run) => {
                // 取消后状态落成 failed（表里只有 4 种状态），展示上区分开。
                // 后端为此单独返回 cancelled 字段（api/v1/trainings.py），前端不再比对中文文案。
                const cancelled = value === 'failed' && run.cancelled;
                const meta = cancelled ? { text: t('Cancelled'), color: 'default' } : STATUS_META[value];
                return <Tag color={meta?.color || 'default'}>{t(meta?.text || value)}</Tag>;
            },
        },
        {
            title: t('Progress'),
            key: 'progress',
            width: 200,
            render: (_: unknown, run: Run) => {
                const epoch = run.metrics?.epoch ?? 0;
                const epochs = run.metrics?.epochs ?? run.config?.epochs ?? 0;
                return (
                    <Space direction='vertical' size={0} style={{ width: '100%' }}>
                        {/* 不显示 100% 的对勾：它挤在条形末端，表格里看着像错位 */}
                        <Progress
                            percent={Math.round((run.progress || 0) * 100)}
                            size='small'
                            showInfo={false}
                            status={ACTIVE.has(run.status) ? 'active' : 'normal'}
                        />
                        <Text type='secondary' className='cvat-training-epoch'>
                            {t('{{epoch}} / {{epochs}} epochs · {{percent}}%', {
                                epoch: epoch || 0,
                                epochs: epochs || '?',
                                percent: Math.round((run.progress || 0) * 100),
                            })}
                        </Text>
                    </Space>
                );
            },
        },
        {
            title: t('Metrics'),
            key: 'metrics',
            width: 150,
            render: (_: unknown, run: Run) => {
                const map50 = run.metrics?.['mAP50'];
                const map5095 = run.metrics?.['mAP50-95'];
                if (map50 == null && map5095 == null) return <Text type='secondary'>—</Text>;
                return (
                    <Space direction='vertical' size={0}>
                        <Text>{`mAP50 ${map50 != null ? Number(map50).toFixed(3) : '—'}`}</Text>
                        <Text type='secondary'>{`mAP50-95 ${map5095 != null ? Number(map5095).toFixed(3) : '—'}`}</Text>
                    </Space>
                );
            },
        },
        {
            title: t('Data / Parameters'),
            key: 'config',
            width: 170,
            render: (_: unknown, run: Run) => (
                <Space direction='vertical' size={0}>
                    <Text type='secondary'>
                        {t('{{frames}} frames · {{classes}} classes', {
                            frames: run.config?.frames ?? '?',
                            classes: run.config?.classes?.length ?? '?',
                        })}
                    </Text>
                    <Text type='secondary'>
                        {t('{{epochs}} epochs · {{imgsz}}px · batch {{batch}}', {
                            epochs: run.config?.epochs ?? '?',
                            imgsz: run.config?.imgsz ?? '?',
                            batch: run.config?.batch ?? '?',
                        })}
                    </Text>
                </Space>
            ),
        },
        {
            title: t('Duration'),
            key: 'duration',
            width: 120,
            render: (_: unknown, run: Run) => (
                <Text type='secondary'>
                    {run.status === 'running'
                        ? formatDuration(Math.floor((Date.now() - new Date(run.started_at || run.created_at).getTime()) / 1000))
                        : formatDuration(run.duration_seconds)}
                </Text>
            ),
        },
        {
            title: t('Actions'),
            key: 'actions',
            width: 260,
            render: (_: unknown, run: Run) => (
                <Space size={2} wrap>
                    <Button type='link' size='small' onClick={() => openLog(run)}>{t('Log')}</Button>
                    {run.has_weights && (
                        <Button
                            type='link'
                            size='small'
                            onClick={() => {
                                const anchor = document.createElement('a');
                                anchor.href = `/api/trainings/${run.id}/weights`;
                                anchor.download = '';
                                anchor.click();
                            }}
                        >
                            {t('Download weights')}
                        </Button>
                    )}
                    {ACTIVE.has(run.status) && (
                        <Button
                            type='link'
                            size='small'
                            danger
                            onClick={() => act(`/api/trainings/${run.id}/cancel`, t('The training has been cancelled'))}
                        >
                            {t('Cancel')}
                        </Button>
                    )}
                    {!ACTIVE.has(run.status) && (
                        <Button
                            type='link'
                            size='small'
                            danger
                            onClick={() => {
                                Modal.confirm({
                                    title: t('Delete the training "{{name}}"?', { name: run.name }),
                                    content: t('Only the record is deleted, weights and logs on the disk are kept.'),
                                    okText: t('Delete'),
                                    okButtonProps: { danger: true },
                                    cancelText: t('Cancel'),
                                    onOk: async () => {
                                        await core.server.request(`/api/trainings/${run.id}`, { method: 'DELETE' });
                                        await fetchRuns(true);
                                    },
                                });
                            }}
                        >
                            {t('Delete')}
                        </Button>
                    )}
                </Space>
            ),
        },
    ];

    return (
        <div className='cvat-trainings-page'>
            <div className='cvat-trainings-page-header'>
                <Space size={12}>
                    <Title level={3}>{t('Trainings')}</Title>
                    <Text type={gpu.cuda ? 'secondary' : 'danger'}>
                        {gpu.cuda
                            ? `GPU：${gpu.device_name}`
                            : t('No available CUDA detected, training is unavailable '
                                + '(this platform does not provide CPU training)')}
                    </Text>
                </Space>
                <Space>
                    <Button onClick={() => fetchRuns()} loading={loading}>{t('Refresh')}</Button>
                    <Button onClick={() => setImportOpen(true)}>{t('Import model')}</Button>
                    <Button
                        type='primary'
                        disabled={!gpu.cuda}
                        onClick={() => setCreateOpen(true)}
                    >
                        {t('New training')}
                    </Button>
                </Space>
            </div>

            <Table
                rowKey='id'
                size='middle'
                loading={loading}
                dataSource={runs}
                columns={columns}
                pagination={false}
                locale={{ emptyText: t('No training jobs yet, click "New training" in the top right corner') }}
            />

            <Modal
                title={t('New YOLO training')}
                open={createOpen}
                okText={t('Start training')}
                cancelText={t('Cancel')}
                onOk={submit}
                onCancel={() => setCreateOpen(false)}
                destroyOnClose
            >
                <Space direction='vertical' size={12} style={{ width: '100%' }}>
                    <div>
                        <Text strong>{t('Project')}</Text>
                        <Select
                            style={{ width: '100%', marginTop: 4 }}
                            placeholder={t('Select a project to train')}
                            value={form.projectId}
                            onChange={(value: number) => setForm({ ...form, projectId: value })}
                            options={projects.map((p) => ({ value: p.id, label: `${p.name} (#${p.id})` }))}
                        />
                        <Text type='secondary'>
                            {t('Training automatically exports all images and annotations of the project.')}
                        </Text>
                    </div>
                    <div>
                        <Text strong>{t('Training name')}</Text>
                        <Input
                            style={{ marginTop: 4 }}
                            placeholder={t('Leave empty to use "project-name-train"')}
                            value={form.name}
                            onChange={(event) => setForm({ ...form, name: event.target.value })}
                        />
                    </div>
                    <div>
                        <Text strong>{t('Base model')}</Text>
                        <Select
                            style={{ width: '100%', marginTop: 4 }}
                            value={form.baseModel}
                            onChange={(value: string) => setForm({ ...form, baseModel: value })}
                            options={presets.map((p) => ({ value: p.name, label: p.label }))}
                        />
                    </div>
                    <Space size={12} wrap>
                        <div>
                            <Text strong>{t('Epochs')}</Text>
                            <InputNumber
                                min={1}
                                max={1000}
                                style={{ width: 110, marginTop: 4 }}
                                value={form.epochs}
                                onChange={(value) => setForm({ ...form, epochs: value || 1 })}
                            />
                        </div>
                        <div>
                            <Text strong>{t('Image size')}</Text>
                            <InputNumber
                                min={64}
                                max={2048}
                                step={32}
                                style={{ width: 110, marginTop: 4 }}
                                value={form.imgsz}
                                onChange={(value) => setForm({ ...form, imgsz: value || 640 })}
                            />
                        </div>
                        <div>
                            <Text strong>batch</Text>
                            <InputNumber
                                min={1}
                                max={512}
                                style={{ width: 110, marginTop: 4 }}
                                value={form.batch}
                                onChange={(value) => setForm({ ...form, batch: value || 8 })}
                            />
                        </div>
                    </Space>
                </Space>
            </Modal>

            <Modal
                title={t('Import model')}
                open={importOpen}
                okText={importing ? t('Importing…') : t('Import')}
                cancelText={t('Cancel')}
                confirmLoading={importing}
                onOk={importModel}
                onCancel={() => setImportOpen(false)}
                destroyOnClose
            >
                <Space direction='vertical' size={12} style={{ width: '100%' }}>
                    <div>
                        <Text strong>{t('Weights file')}</Text>
                        <div style={{ marginTop: 4 }}>
                            <input
                                type='file'
                                accept='.onnx,.pt'
                                onChange={(event) => {
                                    setImportFile(event.target.files?.[0] ?? null);
                                    if (!importName && event.target.files?.[0]) {
                                        setImportName(event.target.files[0].name.replace(/\.[^.]+$/, ''));
                                    }
                                }}
                            />
                        </div>
                        <Text type='secondary'>
                            {t('Supports .onnx and .pt exported by Ultralytics, '
                                + 'class names are read from the weights metadata.')}
                        </Text>
                    </div>
                    <div>
                        <Text strong>{t('Name')}</Text>
                        <Input
                            style={{ marginTop: 4 }}
                            placeholder={t('Leave empty to use the file name')}
                            value={importName}
                            onChange={(event) => setImportName(event.target.value)}
                        />
                    </div>
                    <div>
                        <Text strong>{t('Cover (optional)')}</Text>
                        <div style={{ marginTop: 4 }}>
                            <input
                                type='file'
                                accept='.png,.jpg,.jpeg,.webp'
                                onChange={(event) => setImportCover(event.target.files?.[0] ?? null)}
                            />
                        </div>
                        <Text type='secondary'>
                            {t('Cover image of the model page card, 3:2 and at least 720px wide is recommended, '
                                + 'a gray placeholder is shown if omitted.')}
                        </Text>
                    </div>
                </Space>
            </Modal>

            <Modal
                title={logRun ? t('Training log · {{name}}', { name: logRun.name }) : t('Training log')}
                open={!!logRun}
                width={900}
                footer={null}
                onCancel={() => setLogRun(null)}
            >
                <pre className='cvat-training-log'>{logText}</pre>
            </Modal>
        </div>
    );
}

export default TrainingsPage;
