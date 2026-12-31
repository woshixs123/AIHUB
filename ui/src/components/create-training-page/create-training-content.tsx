// 创建训练表单。结构逐段对齐 CVAT 的「创建任务」页（create-task-page/
// create-task-content.tsx）：
//
//   Text.cvat-title  Basic configuration
//   Name（Form.Item hasFeedback，必填）
//   Text  Project  + 训练项目选择器（按名称搜索，显示占用状态）
//   Text  Project labels will be used（选了项目才出现）
//   Text  Base model + 分组下拉（左名字 / 右绿勾或蓝下载）
//   轮数 / 分辨率 / 批大小
//   Collapse  Advanced configuration（一个折叠面板，里面分三节）
//   底部两个主按钮：Submit & Open / Submit & Continue
//
// 与上游唯一的差别是顶部那条 GPU 警告——本项目不支持 CPU 训练（见 services/gpu.py），
// 与其让用户提交后吃一个 400，不如先告诉他没有卡。

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import { useTranslation } from 'react-i18next';
import { useLocation, useHistory } from 'react-router';
import { Col, Row } from 'antd/lib/grid';
import Form from 'antd/lib/form';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Button from 'antd/lib/button';
import Alert from 'antd/lib/alert';
import Checkbox from 'antd/lib/checkbox';
import Text from 'antd/lib/typography/Text';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import Select from 'antd/lib/select';
import AdvancedConfigurationForm, { ADVANCED_GROUPS, applicable } from './advanced-configuration-form';
import ModelSelect from './model-select';

const core = getCore();

interface GpuState {
    cuda: boolean;
    device_name: string;
}

type InputRef = React.ComponentRef<typeof Input>;

// 「档位」= 权重名里的比例尺字母（yolo11n / yolo11m-seg / yolov8x / yolov9c …）。
// 只用来决定「要不要提示 batch」，不参与任何校验：真正的判断在后端和 ultralytics。
const BATCH_HINT_BY_SCALE: Record<string, string> = {
    m: '8–12',
    l: '4–6',
    x: '2–4',
};

export function scaleOfBaseModel(name: string | null | undefined): string {
    if (!name) return '';
    const stem = name.trim().replace(/\.pt$/i, '').replace(/-(seg|pose|obb|cls)$/i, '');
    return stem.slice(-1).toLowerCase();
}

function projectIdFromSearch(search: string): number | undefined {
    const raw = new URLSearchParams(search).get('project_id');
    if (!raw || !/^\d+$/.test(raw)) return undefined;
    const id = Number(raw);
    return Number.isSafeInteger(id) && id > 0 ? id : undefined;
}

export default function CreateTrainingContent(): JSX.Element {
    const { t } = useTranslation();
    const location = useLocation();
    const history = useHistory();
    const requestedProjectId = projectIdFromSearch(location.search);
    const [form] = Form.useForm();
    const inputRef = useRef<InputRef>(null);
    // 创建训练仅管理员；页面外壳已拦过一次，这里只用于决定要不要请求预填接口
    const user = useSelector((state: CombinedState) => state.auth.user);
    const isAdmin = !!user?.isStaff;
    // null = 还在探测。加载期间不显示任何 GPU 文案（有卡时也什么都不显示）
    const [gpu, setGpu] = useState<GpuState | null>(null);
    const [submitting, setSubmitting] = useState(false);
    const [busyProject, setBusyProject] = useState<number | null>(null);
    const [revision, setRevision] = useState(0);
    const inflight = useRef(false);
    const retry = useRef<{ body: string; key: string } | null>(null);
    const projectId = Form.useWatch<number | null | undefined>('project_id', form);
    const baseModel = Form.useWatch<string | undefined>('base_model', form);
    const task = baseModel?.endsWith('-cls.pt') ? 'classify' : baseModel?.endsWith('-pose.pt') ? 'pose' :
        baseModel?.endsWith('-obb.pt') ? 'obb' : baseModel?.endsWith('-seg.pt') ? 'segment' : 'detect';
    const [summary, setSummary] = useState<{ images: number; annotations: number; skipped: number;
        distribution: Record<string, number>; keypoints: number; flip: boolean; error?: string } | null>(null);
    useEffect(() => {
        let alive = true;
        setSummary(null);
        if (projectId && baseModel) {
            core.server.request('/api/trainings/preview?project_id=' + projectId + '&task=' + task, {})
                .then((data) => { if (alive) setSummary(data as typeof summary); })
                .catch((e) => { if (alive) message.error(e.message); });
        }
        return () => { alive = false; };
    }, [projectId, task, baseModel]);
    const blocked = Boolean(summary?.error) || submitting || (projectId != null && busyProject === projectId);
    const scale = scaleOfBaseModel(baseModel);
    const batchHint = BATCH_HINT_BY_SCALE[scale];

    useEffect(() => {
        if (requestedProjectId) {
            form.setFieldsValue({ project_id: requestedProjectId });
        }
    }, [requestedProjectId, form]);

    useEffect(() => {
        let alive = true;
        (async () => {
            try {
                const res = await core.server.request('/api/trainings/presets', {}) as {
                    data?: { gpu?: GpuState };
                };
                if (alive) setGpu(res.data?.gpu ?? { cuda: false, device_name: '' });
            } catch (error) {
                // 探测失败按「无卡」处理：按钮禁用 + 红告警，比让用户填完再吃 400 好
                if (alive) setGpu({ cuda: false, device_name: '' });
                message.error(t('Failed to load the training settings: {{error}}', {
                    error: (error as Error).message,
                }));
            }
        })();
        inputRef.current?.focus();
        return () => { alive = false; };
    }, [t]);

    // 预填「上次创建训练时的参数」（仅管理员，接口也要求管理员）。
    // 静默：请求失败就保持下边 initialValues 里写死的默认值，页面上不加任何提示文字。
    // 接口返回的已经是「已存值 + 内置默认值」合并后的完整参数，这里不做缺字段回退。
    useEffect(() => {
        if (!isAdmin) return undefined;
        let alive = true;
        (async () => {
            try {
                const res = await core.server.request('/api/trainings/defaults', {}) as {
                    data?: { params?: Record<string, any> };
                };
                const params = res.data?.params;
                if (!alive || !params) return;
                // 项目加载后会自动触发 onSelect。只保护用户已经编辑过的参数。
                const next = Object.fromEntries(Object.entries(params).filter(
                    ([key]) => !form.isFieldTouched(key),
                ));
                // 接口里 val_split 是 0~0.9 的小数，这一栏在界面上是 0~90 的百分数
                if (typeof next.val_split === 'number') {
                    next.val_split = Number((next.val_split * 100).toFixed(4));
                }
                form.setFieldsValue(next);
            } catch {
                // 静默回退：initialValues 就是前端写死的默认值（50 / 640 / 8 / 20%）
            }
        })();
        return () => { alive = false; };
    }, [form, isAdmin]);

    const submit = useCallback(async (andOpen: boolean) => {
        if (blocked) return;
        let values: Record<string, any>;
        try {
            values = await form.validateFields();
        } catch {
            return;
        }
        // 只把用户真的填过的字段发上去：后端 extra=forbid，多一个键就是 422；
        // 少一个键则交给 ultralytics 的默认值。
        const payload: Record<string, any> = {
            project_id: values.project_id,
            name: (values.name ?? '').trim(),
            base_model: values.base_model,
            epochs: values.epochs ?? 50,
            imgsz: values.imgsz ?? 640,
            batch: values.batch ?? 8,
            // 表单里是百分数（0~90），接口要 0~0.9
            val_split: (values.val_split ?? 20) / 100,
            include_empty: task !== 'classify' && (values.include_empty ?? true),
            device: '0',
        };
        ADVANCED_GROUPS.forEach((group) => {
            group.fields.forEach((field) => {
                // 折叠面板首次展开前字段尚未注册，validateFields 不会返回其预填值。
                if (!applicable(field.key, task)) return;
                const value = form.getFieldValue(field.key);
                if (value !== undefined && value !== null && value !== '') {
                    payload[field.key] = value;
                }
            });
        });

        if (inflight.current) return;
        inflight.current = true;
        setSubmitting(true);
        try {
            const body = JSON.stringify(payload);
            if (retry.current?.body !== body) {
                // crypto.randomUUID is unavailable on plain HTTP LAN deployments.
                const bytes = crypto.getRandomValues(new Uint8Array(16));
                retry.current = { body, key: Array.from(bytes, (v) => v.toString(16).padStart(2, '0')).join('') };
            }
            const response = await core.server.request('/api/trainings', {
                method: 'POST', data: payload, headers: { 'Idempotency-Key': retry.current.key },
            }) as { data?: { id?: number } };
            retry.current = null;
            message.success(t('The training has been submitted, the progress will be refreshed automatically'));
            if (andOpen) {
                if (response.data?.id) history.push(`/trainings/${response.data.id}`);
                else history.push('/trainings');
            } else {
                form.resetFields(['name']);
                form.setFieldValue('project_id', undefined);
                inputRef.current?.focus();
            }
        } catch (error) {
            setRevision((previous) => previous + 1);
            message.error(t('Failed to submit: {{error}}', { error: (error as Error).message }));
        } finally {
            inflight.current = false;
            setSubmitting(false);
        }
    }, [blocked, form, history, t, task]);

    return (
        <Row justify='start' align='middle' className='cvat-create-training-content'>
            <Col span={24}>
                <Text className='cvat-title'>{t('Basic configuration')}</Text>
            </Col>

            {gpu && !gpu.cuda && (
                <Col span={24}>
                    <Alert
                        type='error'
                        showIcon
                        className='cvat-create-training-gpu-warning'
                        message={t('GPU unavailable. Submitted jobs will wait in the queue.')}
                    />
                </Col>
            )}

            <Form
                form={form}
                layout='vertical'
                className='cvat-create-training-form'
                initialValues={{
                    epochs: 50,
                    imgsz: 640,
                    batch: 8,
                    val_split: 20,
                    include_empty: true,
                    ...(requestedProjectId ? { project_id: requestedProjectId } : {}),
                }}
            >
                <Col span={24}>
                    <Form.Item
                        hasFeedback
                        name='name'
                        label={<span>{t('Name')}</span>}
                        rules={[{ required: true, message: t('Training name cannot be empty') }]}
                    >
                        <Input ref={inputRef} />
                    </Form.Item>
                </Col>

                <Col span={24}>
                    <Text className='cvat-text-color'>{t('Project')}</Text>
                </Col>
                <Col span={24}>
                    <Form.Item
                        name='project_id'
                        noStyle
                        rules={[{ required: true, message: t('Please select a project') }]}
                    >
                        <ProjectField revision={revision} onBusy={setBusyProject} />
                    </Form.Item>
                </Col>

                {projectId ? (
                    <Col span={24} className='cvat-create-training-hints'>
                        <Text type='secondary'>{t('Project labels will be used')}</Text>
                    </Col>
                ) : null}

                <Col span={24}>
                    <Text className='cvat-text-color'>{t('Base model')}</Text>
                </Col>
                <Col span={24}>
                    <Form.Item
                        name='base_model'
                        noStyle
                        rules={[{ required: true, message: t('Please select a base model') }]}
                    >
                        <ModelSelect onChange={(name) => {
                            if (name.endsWith('-cls.pt') !== (task === 'classify')) {
                                form.setFieldValue('imgsz', name.endsWith('-cls.pt') ? 224 : 640);
                            }
                        }} />
                    </Form.Item>
                </Col>

                <Col span={24}>
                    <Row gutter={16}>
                        <Col span={6}>
                            <Form.Item name='epochs' label={t('Epochs')}>
                                <InputNumber min={1} max={1000} style={{ width: '100%' }} />
                            </Form.Item>
                        </Col>
                        <Col span={6}>
                            <Form.Item name='imgsz' label={t('Image size')}>
                                <InputNumber min={64} max={2048} step={32} style={{ width: '100%' }} />
                            </Form.Item>
                        </Col>
                        <Col span={6}>
                            <Form.Item name='batch' label={t('Batch size')}>
                                <InputNumber min={1} max={512} style={{ width: '100%' }} />
                            </Form.Item>
                        </Col>
                        <Col span={6}>
                            <Form.Item name='val_split' label={t('Validation split')}>
                                <InputNumber
                                    min={0}
                                    max={90}
                                    step={5}
                                    addonAfter='%'
                                    style={{ width: '100%' }}
                                />
                            </Form.Item>
                        </Col>
                    </Row>
                </Col>

                <Col span={24}>
                    {summary && <Alert type={summary.error ? 'warning' : 'info'}
                        message={summary.error || t('{{images}} images · {{annotations}} annotations · {{classes}} classes · {{skipped}} skipped',
                            { ...summary, classes: Object.keys(summary.distribution).length })}
                        description={task === 'classify' ? Object.entries(summary.distribution)
                            .map(([name, count]) => name + ' × ' + count).join(', ') :
                            task === 'pose' ? t('{{count}} keypoints · flipping {{enabled}}', {
                                count: summary.keypoints, enabled: summary.flip ? t('Yes') : t('No'),
                            }) : undefined} />}
                    <Form.Item hidden={task === 'classify'} name='include_empty' valuePropName='checked'>
                        <Checkbox>{t('Keep images without labels')}</Checkbox>
                    </Form.Item>
                </Col>

                {batchHint && (
                    // 提示，不是校验：不动用户填的 batch，也不阻止提交。
                    // 数值按 imgsz=1024 估算（m/l/x 在 8G 卡上会直接 OOM），
                    // 文案里明确写「估算」，避免被当成实测结论。
                    <Col span={24} className='cvat-create-training-batch-hint'>
                        <Text type='warning'>
                            {t('Suggested batch for the {{scale}} variant at 1024 resolution: {{batch}} '
                                + '(an estimate, not measured on every GPU; the value above is left unchanged)',
                            { scale: scale.toUpperCase(), batch: batchHint })}
                        </Text>
                    </Col>
                )}

                <Col span={24}>
                    <AdvancedConfigurationForm task={task} />
                </Col>
            </Form>

            <Col span={24} className='cvat-create-training-content-footer'>
                <Row justify='end' gutter={8}>
                    <Col>
                        <Button
                            className='cvat-submit-open-training-button'
                            type='primary'
                            onClick={() => submit(true)}
                            loading={submitting}
                            disabled={blocked}
                        >
                            {t('Submit & Open')}
                        </Button>
                    </Col>
                    <Col>
                        <Button
                            className='cvat-submit-continue-training-button'
                            type='primary'
                            onClick={() => submit(false)}
                            loading={submitting}
                            disabled={blocked}
                        >
                            {t('Submit & Continue')}
                        </Button>
                    </Col>
                </Row>
            </Col>
        </Row>
    );
}

interface ProjectOption {
    id: number;
    name: string;
    status: 'queued' | 'running' | null;
    phase: string | null;
}

async function projectOptions(query: string): Promise<ProjectOption[]> {
    const response = await core.server.request('/api/trainings/projects?' + query, {}) as {
        data: { results: ProjectOption[] };
    };
    return response.data.results;
}

function ProjectField(props: {
    value?: number;
    onChange?: (value?: number) => void;
    onBusy: (id: number | null) => void;
    revision: number;
}): JSX.Element {
    const { value, onChange, onBusy, revision } = props;
    const { t } = useTranslation();
    const [options, setOptions] = useState<ProjectOption[]>([]);
    const [selected, setSelected] = useState<ProjectOption>();
    const [search, setSearch] = useState('');
    const [open, setOpen] = useState(false);
    const [loading, setLoading] = useState(false);

    useEffect(() => {
        if (!open) return undefined;
        let alive = true;
        setLoading(true);
        setOptions([]);
        const timer = window.setTimeout(() => {
            projectOptions('search=' + encodeURIComponent(search)).then((rows) => {
                if (alive) setOptions(rows);
            }).catch((error) => {
                if (alive) message.error(error.message);
            }).finally(() => {
                if (alive) setLoading(false);
            });
        }, search ? 300 : 0);
        return () => {
            alive = false;
            window.clearTimeout(timer);
        };
    }, [open, search, revision]);

    // Also check deep links and refresh a stale selection after a submission conflict.
    useEffect(() => {
        let alive = true;
        if (!value) {
            setSelected(undefined);
            onBusy(null);
            return undefined;
        }
        projectOptions('project_id=' + value).then(([row]) => {
            if (!alive) return;
            setSelected(row);
            onBusy(row?.status ? value : null);
            if (!row) onChange?.(undefined);
        }).catch((error) => {
            if (alive) message.error(error.message);
        });
        return () => { alive = false; };
    }, [value, revision, open, onBusy]);

    const label = (project: ProjectOption): string => {
        const name = project.name + ' (#' + project.id + ')';
        if (!project.status) return name;
        if (project.status === 'queued') return name + ' · ' + t('Queued');
        const phase = {
            preparing: t('Preparing dataset'),
            starting: t('Starting training'),
            stopping: t('Cancelling training'),
            finalizing: t('Finalizing training'),
        }[project.phase || ''] || t('Training in progress');
        return name + ' · ' + phase;
    };

    return (
        <Select
            showSearch
            allowClear
            filterOption={false}
            value={value}
            className='cvat-project-search-field'
            placeholder={t('Select project')}
            onSearch={setSearch}
            onDropdownVisibleChange={(visible) => {
                setOpen(visible);
                if (!visible) setSearch('');
            }}
            onChange={onChange}
            loading={loading && open}
            labelRender={({ label: fallback }) => (
                selected && selected.id === value ? label(selected) : fallback
            )}
            options={options.map((project) => ({
                value: project.id, label: label(project), disabled: Boolean(project.status),
            }))}
        />
    );
}
