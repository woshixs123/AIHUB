// 创建训练表单。结构逐段对齐 CVAT 的「创建任务」页（create-task-page/
// create-task-content.tsx）：
//
//   Text.cvat-title  Basic configuration
//   Name（Form.Item hasFeedback，必填）
//   Text  Project  + ProjectSearchField（Autocomplete，边输边搜）
//   Text  Project labels will be used（选了项目才出现）
//   Text  Base model + 分组下拉（左名字 / 右绿勾或蓝下载）
//   轮数 / 分辨率 / 批大小
//   Collapse  Advanced configuration（一个折叠面板，里面分三节）
//   底部两个主按钮：Submit & Open / Submit & Continue
//
// 与上游唯一的差别是顶部那条 GPU 警告——本项目不支持 CPU 训练（见 services/gpu.py），
// 与其让用户提交后吃一个 400，不如先告诉他没有卡。

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useHistory } from 'react-router';
import { Col, Row } from 'antd/lib/grid';
import Form from 'antd/lib/form';
import Input from 'antd/lib/input';
import InputNumber from 'antd/lib/input-number';
import Button from 'antd/lib/button';
import Alert from 'antd/lib/alert';
import Text from 'antd/lib/typography/Text';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';
import ProjectSearchField from 'components/create-task-page/project-search-field';
import AdvancedConfigurationForm, { ADVANCED_GROUPS } from './advanced-configuration-form';
import ModelSelect from './model-select';

const core = getCore();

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
    const [gpu, setGpu] = useState<GpuState>({ cuda: false, device_name: '' });
    const [submitting, setSubmitting] = useState(false);
    const projectId = Form.useWatch<number | null | undefined>('project_id', form);

    useEffect(() => {
        let alive = true;
        (async () => {
            try {
                const res = await core.server.request('/api/trainings/presets', {}) as {
                    data?: { gpu?: GpuState };
                };
                if (alive) setGpu(res.data?.gpu ?? { cuda: false, device_name: '' });
            } catch (error) {
                message.error(t('Failed to load the training settings: {{error}}', {
                    error: (error as Error).message,
                }));
            }
        })();
        inputRef.current?.focus();
        return () => { alive = false; };
    }, [t]);

    const submit = useCallback(async (andOpen: boolean) => {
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
            if (andOpen) {
                history.push('/trainings');
            } else {
                form.resetFields();
                inputRef.current?.focus();
            }
        } catch (error) {
            message.error(t('Failed to submit: {{error}}', { error: (error as Error).message }));
        } finally {
            setSubmitting(false);
        }
    }, [form, history, t]);

    return (
        <Row justify='start' align='middle' className='cvat-create-training-content'>
            <Col span={24}>
                <Text className='cvat-title'>{t('Basic configuration')}</Text>
            </Col>

            {!gpu.cuda && (
                <Col span={24}>
                    <Alert
                        type='warning'
                        showIcon
                        className='cvat-create-training-gpu-warning'
                        message={t('No available CUDA detected, training is unavailable '
                            + '(this platform does not provide CPU training)')}
                    />
                </Col>
            )}

            <Form
                form={form}
                layout='vertical'
                className='cvat-create-training-form'
                initialValues={{ epochs: 50, imgsz: 640, batch: 8, val_split: 20 }}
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
                        <ProjectField />
                    </Form.Item>
                </Col>

                {projectId ? (
                    <Col span={24} className='cvat-create-training-hints'>
                        <Text type='secondary'>{t('Project labels will be used')}</Text>
                        <Text type='secondary'>
                            {t('All images and annotations of the project will be exported automatically.')}
                        </Text>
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
                        <ModelSelect />
                    </Form.Item>
                </Col>

                <Col span={24}>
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
                </Col>

                <Col span={24}>
                    <Row gutter={16} align='bottom'>
                        <Col span={8}>
                            <Form.Item
                                name='val_split'
                                label={t('Validation split')}
                                tooltip={t('How much of the annotated images is used for validation.')}
                            >
                                <InputNumber
                                    min={0}
                                    max={90}
                                    step={5}
                                    addonAfter='%'
                                    style={{ width: '100%' }}
                                />
                            </Form.Item>
                        </Col>
                        <Col span={16} className='cvat-create-training-hints'>
                            <Text type='secondary'>
                                {t('The validation set is picked by class distribution '
                                    + '(multilabel stratified sampling), not by frame order.')}
                            </Text>
                            <Text type='secondary'>
                                {t('0% means no validation set: data.yaml points val to the train split.')}
                            </Text>
                        </Col>
                    </Row>
                </Col>

                <Col span={24}>
                    <AdvancedConfigurationForm />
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
                            disabled={!gpu.cuda}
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
                            disabled={!gpu.cuda}
                        >
                            {t('Submit & Continue')}
                        </Button>
                    </Col>
                </Row>
            </Col>
        </Row>
    );
}

// Form.Item 注入的是 value/onChange，ProjectSearchField 用的是 value/onSelect，
// 这里做一层薄适配（不改那个组件：move-task-modal 也在用它）。
function ProjectField(
    props: { value?: number | null; onChange?: (value: number | null) => void },
): JSX.Element {
    const { value, onChange } = props;
    return (
        <ProjectSearchField
            value={typeof value === 'number' ? value : null}
            onSelect={(id) => onChange?.(id)}
        />
    );
}
