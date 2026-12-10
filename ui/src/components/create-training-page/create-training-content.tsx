// 创建训练表单：名称 / 项目 / 基座模型 / 轮数·尺寸·批大小 + 高级参数折叠面板。
// 提交后回列表页（与「创建项目」不同，训练没有独立详情页，详情是弹窗）。

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useHistory } from 'react-router';
import { Col, Row } from 'antd/lib/grid';
import Form from 'antd/lib/form';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Select from 'antd/lib/select';
import Button from 'antd/lib/button';
import Alert from 'antd/lib/alert';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';
import AdvancedConfigurationForm, { ADVANCED_GROUPS } from './advanced-configuration-form';
import ModelSelect from './model-select';

const core = getCore();

interface ProjectOption {
    id: number;
    name: string;
}

interface GpuState {
    cuda: boolean;
    device_name: string;
}

type InputRef = React.ComponentRef<typeof Input>;

export default function CreateTrainingContent(): JSX.Element {
    const { t } = useTranslation();
    const history = useHistory();
    const [form] = Form.useForm();
    const inputRef = useRef<InputRef>(null);
    const [projects, setProjects] = useState<ProjectOption[]>([]);
    const [gpu, setGpu] = useState<GpuState>({ cuda: false, device_name: '' });
    const [submitting, setSubmitting] = useState(false);

    const loadMeta = useCallback(async () => {
        try {
            const [projectRes, presetRes] = await Promise.all([
                core.server.request('/api/projects?page_size=200', {}),
                core.server.request('/api/trainings/presets', {}),
            ]) as Array<{ data?: any }>;
            setProjects((projectRes.data?.results ?? []).map((project: ProjectOption) => ({
                id: project.id,
                name: project.name,
            })));
            setGpu(presetRes.data?.gpu ?? { cuda: false, device_name: '' });
        } catch (error) {
            message.error(t('Failed to load the training settings: {{error}}', {
                error: (error as Error).message,
            }));
        }
    }, [t]);

    useEffect(() => {
        loadMeta();
        inputRef.current?.focus();
    }, [loadMeta]);

    const projectOptions = useMemo(() => projects.map((project) => ({
        value: project.id,
        label: `${project.name} (#${project.id})`,
    })), [projects]);

    const submit = useCallback(async () => {
        let values: Record<string, any>;
        try {
            values = await form.validateFields();
        } catch {
            return;
        }
        // 只把用户真的改过的字段发上去：后端 extra=forbid，多一个键就是 422；
        // 少一个键则交给 ultralytics 的默认值。
        const payload: Record<string, any> = {
            project_id: values.project_id,
            name: (values.name ?? '').trim(),
            base_model: values.base_model,
            epochs: values.epochs ?? 50,
            imgsz: values.imgsz ?? 640,
            batch: values.batch ?? 8,
            device: '0',
        };
        ADVANCED_GROUPS.forEach((group) => {
            group.fields.forEach((field) => {
                const value = values[field.key];
                if (value !== undefined && value !== null && value !== '') {
                    payload[field.key] = value;
                }
            });
        });

        setSubmitting(true);
        try {
            await core.server.request('/api/trainings', { method: 'POST', data: payload });
            message.success(t('The training has been submitted, the progress will be refreshed automatically'));
            history.push('/trainings');
        } catch (error) {
            message.error(t('Failed to submit: {{error}}', { error: (error as Error).message }));
        } finally {
            setSubmitting(false);
        }
    }, [form, history, t]);

    return (
        <Row justify='start' align='middle' className='cvat-create-training-content'>
            <Col span={24}>
                {!gpu.cuda && (
                    <Alert
                        type='warning'
                        showIcon
                        className='cvat-create-training-gpu-warning'
                        message={t('No available CUDA detected, training is unavailable '
                            + '(this platform does not provide CPU training)')}
                    />
                )}
                <Form
                    form={form}
                    layout='vertical'
                    initialValues={{ epochs: 50, imgsz: 640, batch: 8, base_model: 'yolo11n.pt' }}
                >
                    <Form.Item
                        name='name'
                        label={t('Training name')}
                        extra={t('Leave empty to use "project-name-train"')}
                    >
                        <Input ref={inputRef} />
                    </Form.Item>
                    <Form.Item
                        name='project_id'
                        label={t('Project')}
                        rules={[{ required: true, message: t('Please select a project') }]}
                        extra={t('Training automatically exports all images and annotations of the project.')}
                    >
                        <Select showSearch optionFilterProp='label' options={projectOptions} />
                    </Form.Item>
                    <Form.Item
                        name='base_model'
                        label={t('Base model')}
                        rules={[{ required: true, message: t('Please select a base model') }]}
                        extra={t('Detection weights write boxes, -seg weights write polygons. '
                            + 'A green check means the weights are already on this machine.')}
                    >
                        <ModelSelectField />
                    </Form.Item>
                    <Row gutter={16}>
                        <Col span={8}>
                            <Form.Item name='epochs' label={t('Epochs')}>
                                <InputNumber min={1} max={1000} style={{ width: '100%' }} />
                            </Form.Item>
                        </Col>
                        <Col span={8}>
                            <Form.Item name='imgsz' label={t('Image size')}>
                                <InputNumber min={64} max={2048} step={32} style={{ width: '100%' }} />
                            </Form.Item>
                        </Col>
                        <Col span={8}>
                            <Form.Item name='batch' label={t('Batch size')}>
                                <InputNumber min={1} max={512} style={{ width: '100%' }} />
                            </Form.Item>
                        </Col>
                    </Row>
                    <AdvancedConfigurationForm />
                </Form>
            </Col>
            <Col span={24}>
                <Row justify='end' gutter={8} className='cvat-create-training-actions'>
                    <Col>
                        <Button onClick={() => history.push('/trainings')}>{t('Cancel')}</Button>
                    </Col>
                    <Col>
                        <Button
                            className='cvat-submit-training-button'
                            type='primary'
                            loading={submitting}
                            disabled={!gpu.cuda}
                            onClick={submit}
                        >
                            {t('Start training')}
                        </Button>
                    </Col>
                </Row>
            </Col>
        </Row>
    );
}

// Form.Item 会注入 value/onChange，ModelSelect 的 props 正好同名，直接透传
function ModelSelectField(
    props: { value?: string; onChange?: (value: string) => void },
): JSX.Element {
    return <ModelSelect value={props.value} onChange={props.onChange} />;
}
