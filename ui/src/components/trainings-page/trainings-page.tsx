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

const STATUS_META: Record<Run['status'], { text: string; color: string }> = {
    queued: { text: '排队中', color: 'default' },
    running: { text: '训练中', color: 'processing' },
    finished: { text: '已完成', color: 'success' },
    failed: { text: '失败', color: 'error' },
};

const ACTIVE = new Set(['queued', 'running']);

function formatDuration(seconds: number | null | undefined): string {
    if (!seconds || seconds < 0) return '—';
    if (seconds < 60) return `${seconds} 秒`;
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} 分 ${seconds % 60} 秒`;
    return `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

function TrainingsPage(): JSX.Element {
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
            if (!silent) message.error(`加载训练列表失败：${(error as Error).message}`);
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
            message.error(`加载训练配置失败：${(error as Error).message}`);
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
            message.warning('请选择项目');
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
            message.success('训练已提交，进度会自动刷新');
            setCreateOpen(false);
            setForm({ ...form, name: '' });
            await fetchRuns(true);
        } catch (error) {
            message.error(`提交失败：${(error as Error).message}`);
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
            message.warning('请选择 .onnx 或 .pt 权重文件');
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
                `已导入「${created.data?.name ?? ''}」，共 ${labels.length} 个类别，` +
                '可在任务页「操作 → 自动标注」里选用',
            );
            setImportOpen(false);
            setImportFile(null);
            setImportCover(null);
            setImportName('');
        } catch (error) {
            message.error(`导入失败：${(error as Error).message}`);
        } finally {
            setImporting(false);
        }
    }, [importFile, importCover, importName]);

    const openLog = useCallback(async (run: Run) => {
        setLogRun(run);
        setLogText('加载中…');
        try {
            const res = await core.server.request(`/api/trainings/${run.id}/log`, {
                responseType: 'text',
            }) as { data?: string };
            setLogText(res.data || '（空日志）');
        } catch (error) {
            setLogText(`读取日志失败：${(error as Error).message}`);
        }
    }, []);

    const columns = [
        {
            title: '训练',
            key: 'name',
            render: (_: unknown, run: Run) => (
                <Space direction='vertical' size={2}>
                    <Text strong>{run.name}</Text>
                    <Text type='secondary'>{run.project_name || `项目 #${run.project_id}`}</Text>
                </Space>
            ),
        },
        {
            title: '状态',
            dataIndex: 'status',
            width: 100,
            render: (value: Run['status'], run: Run) => {
                // 取消后状态落成 failed（表里只有 4 种状态），展示上区分开
                const cancelled = value === 'failed' && run.message === '已取消';
                const meta = cancelled ? { text: '已取消', color: 'default' } : STATUS_META[value];
                return <Tag color={meta?.color || 'default'}>{meta?.text || value}</Tag>;
            },
        },
        {
            title: '进度',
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
                            {`${epoch || 0} / ${epochs || '?'} 轮 · ${Math.round((run.progress || 0) * 100)}%`}
                        </Text>
                    </Space>
                );
            },
        },
        {
            title: '指标',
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
            title: '数据 / 参数',
            key: 'config',
            width: 170,
            render: (_: unknown, run: Run) => (
                <Space direction='vertical' size={0}>
                    <Text type='secondary'>{`${run.config?.frames ?? '?'} 帧 · ${run.config?.classes?.length ?? '?'} 类`}</Text>
                    <Text type='secondary'>
                        {`${run.config?.epochs ?? '?'} 轮 · ${run.config?.imgsz ?? '?'}px · batch ${run.config?.batch ?? '?'}`}
                    </Text>
                </Space>
            ),
        },
        {
            title: '耗时',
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
            title: '操作',
            key: 'actions',
            width: 260,
            render: (_: unknown, run: Run) => (
                <Space size={2} wrap>
                    <Button type='link' size='small' onClick={() => openLog(run)}>日志</Button>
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
                            下载权重
                        </Button>
                    )}
                    {ACTIVE.has(run.status) && (
                        <Button
                            type='link'
                            size='small'
                            danger
                            onClick={() => act(`/api/trainings/${run.id}/cancel`, '已取消训练')}
                        >
                            取消
                        </Button>
                    )}
                    {!ACTIVE.has(run.status) && (
                        <Button
                            type='link'
                            size='small'
                            danger
                            onClick={() => {
                                Modal.confirm({
                                    title: `删除训练「${run.name}」？`,
                                    content: '只删记录，磁盘上的权重和日志会保留。',
                                    okText: '删除',
                                    okButtonProps: { danger: true },
                                    cancelText: '取消',
                                    onOk: async () => {
                                        await core.server.request(`/api/trainings/${run.id}`, { method: 'DELETE' });
                                        await fetchRuns(true);
                                    },
                                });
                            }}
                        >
                            删除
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
                    <Title level={3}>训练</Title>
                    <Text type={gpu.cuda ? 'secondary' : 'danger'}>
                        {gpu.cuda
                            ? `GPU：${gpu.device_name}`
                            : '未检测到可用 CUDA，训练不可用（本平台不提供 CPU 训练）'}
                    </Text>
                </Space>
                <Space>
                    <Button onClick={() => fetchRuns()} loading={loading}>刷新</Button>
                    <Button onClick={() => setImportOpen(true)}>导入模型</Button>
                    <Button
                        type='primary'
                        disabled={!gpu.cuda}
                        onClick={() => setCreateOpen(true)}
                    >
                        新建训练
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
                locale={{ emptyText: '还没有训练任务，点右上角「新建训练」' }}
            />

            <Modal
                title='新建 YOLO 训练'
                open={createOpen}
                okText='开始训练'
                cancelText='取消'
                onOk={submit}
                onCancel={() => setCreateOpen(false)}
                destroyOnClose
            >
                <Space direction='vertical' size={12} style={{ width: '100%' }}>
                    <div>
                        <Text strong>项目</Text>
                        <Select
                            style={{ width: '100%', marginTop: 4 }}
                            placeholder='选择要训练的项目'
                            value={form.projectId}
                            onChange={(value: number) => setForm({ ...form, projectId: value })}
                            options={projects.map((p) => ({ value: p.id, label: `${p.name}（#${p.id}）` }))}
                        />
                        <Text type='secondary'>训练会自动导出该项目的全部图片与标注。</Text>
                    </div>
                    <div>
                        <Text strong>训练名称</Text>
                        <Input
                            style={{ marginTop: 4 }}
                            placeholder='留空则用「项目名-train」'
                            value={form.name}
                            onChange={(event) => setForm({ ...form, name: event.target.value })}
                        />
                    </div>
                    <div>
                        <Text strong>基础模型</Text>
                        <Select
                            style={{ width: '100%', marginTop: 4 }}
                            value={form.baseModel}
                            onChange={(value: string) => setForm({ ...form, baseModel: value })}
                            options={presets.map((p) => ({ value: p.name, label: p.label }))}
                        />
                    </div>
                    <Space size={12} wrap>
                        <div>
                            <Text strong>轮数</Text>
                            <InputNumber
                                min={1}
                                max={1000}
                                style={{ width: 110, marginTop: 4 }}
                                value={form.epochs}
                                onChange={(value) => setForm({ ...form, epochs: value || 1 })}
                            />
                        </div>
                        <div>
                            <Text strong>分辨率</Text>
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
                title='导入模型'
                open={importOpen}
                okText={importing ? '导入中…' : '导入'}
                cancelText='取消'
                confirmLoading={importing}
                onOk={importModel}
                onCancel={() => setImportOpen(false)}
                destroyOnClose
            >
                <Space direction='vertical' size={12} style={{ width: '100%' }}>
                    <div>
                        <Text strong>权重文件</Text>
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
                            支持 Ultralytics 导出的 .onnx 与 .pt；类别名会从权重元数据里读出来。
                        </Text>
                    </div>
                    <div>
                        <Text strong>名称</Text>
                        <Input
                            style={{ marginTop: 4 }}
                            placeholder='留空则用文件名'
                            value={importName}
                            onChange={(event) => setImportName(event.target.value)}
                        />
                    </div>
                    <div>
                        <Text strong>封面（可选）</Text>
                        <div style={{ marginTop: 4 }}>
                            <input
                                type='file'
                                accept='.png,.jpg,.jpeg,.webp'
                                onChange={(event) => setImportCover(event.target.files?.[0] ?? null)}
                            />
                        </div>
                        <Text type='secondary'>
                            模型页卡片的封面图，建议 3:2、宽 720px 以上；不传则显示灰底空占位。
                        </Text>
                    </div>
                </Space>
            </Modal>

            <Modal
                title={logRun ? `训练日志 · ${logRun.name}` : '训练日志'}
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
