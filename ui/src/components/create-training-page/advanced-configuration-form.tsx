// 创建训练页的高级参数（折叠面板）。字段与后端 TrainRequest 的白名单一一对应，
// 默认值写在占位符里（来自 ultralytics 的默认配置），不改动就不发送 →
// 后端用 ultralytics 自己的默认，避免版本升级后默认值漂移。

import React from 'react';
import { useTranslation } from 'react-i18next';
import { Col, Row } from 'antd/lib/grid';
import Form from 'antd/lib/form';
import InputNumber from 'antd/lib/input-number';
import Switch from 'antd/lib/switch';
import Select from 'antd/lib/select';
import Collapse from 'antd/lib/collapse';
import Text from 'antd/lib/typography/Text';
import { markKey } from 'i18n/mark-key';

export interface AdvancedFieldDef {
    key: string;
    label: string;
    type: 'number' | 'switch' | 'select';
    min?: number;
    max?: number;
    step?: number;
    options?: Array<{ value: string; label: string }>;
}

export interface AdvancedGroup {
    key: string;
    title: string;
    fields: AdvancedFieldDef[];
}

export const OPTIMIZERS = ['auto', 'SGD', 'Adam', 'AdamW', 'NAdam', 'RAdam', 'RMSProp'];

// ultralytics 的默认值，只用于占位符提示，不参与提交
const DEFAULTS: Record<string, string> = {
    optimizer: 'auto',
    lr0: '0.01',
    lrf: '0.01',
    momentum: '0.937',
    weight_decay: '0.0005',
    warmup_epochs: '3',
    patience: '100',
    close_mosaic: '10',
    dropout: '0',
    seed: '0',
    hsv_h: '0.015',
    hsv_s: '0.7',
    hsv_v: '0.4',
    degrees: '0',
    translate: '0.1',
    scale: '0.5',
    shear: '0',
    perspective: '0',
    flipud: '0',
    fliplr: '0.5',
    mosaic: '1',
    mixup: '0',
    copy_paste: '0',
};

export const ADVANCED_GROUPS: AdvancedGroup[] = [
    {
        key: 'optimizer',
        title: markKey('Optimizer'),
        fields: [
            { key: 'optimizer', label: markKey('Optimizer'), type: 'select' },
            { key: 'lr0', label: markKey('Initial learning rate'), type: 'number', min: 0.000001, max: 1, step: 0.0001 },
            { key: 'lrf', label: markKey('Final learning rate ratio'), type: 'number', min: 0.000001, max: 1, step: 0.001 },
            { key: 'momentum', label: markKey('Momentum'), type: 'number', min: 0, max: 1, step: 0.001 },
            { key: 'weight_decay', label: markKey('Weight decay'), type: 'number', min: 0, max: 1, step: 0.0001 },
            { key: 'warmup_epochs', label: markKey('Warmup epochs'), type: 'number', min: 0, max: 50, step: 0.1 },
        ],
    },
    {
        key: 'control',
        title: markKey('Training control'),
        fields: [
            { key: 'patience', label: markKey('Early stop patience'), type: 'number', min: 0, max: 1000, step: 1 },
            { key: 'close_mosaic', label: markKey('Close mosaic (last epochs)'), type: 'number', min: 0, max: 100, step: 1 },
            { key: 'dropout', label: markKey('Dropout'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'seed', label: markKey('Seed'), type: 'number', min: 0, max: 100000, step: 1 },
            { key: 'cos_lr', label: markKey('Cosine LR schedule'), type: 'switch' },
            { key: 'amp', label: markKey('Mixed precision (AMP)'), type: 'switch' },
            { key: 'deterministic', label: markKey('Deterministic'), type: 'switch' },
            { key: 'single_cls', label: markKey('Single class'), type: 'switch' },
            { key: 'rect', label: markKey('Rectangular training'), type: 'switch' },
            { key: 'cache', label: markKey('Cache images'), type: 'switch' },
        ],
    },
    {
        key: 'augmentation',
        title: markKey('Augmentation'),
        fields: [
            { key: 'hsv_h', label: markKey('HSV hue'), type: 'number', min: 0, max: 1, step: 0.001 },
            { key: 'hsv_s', label: markKey('HSV saturation'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'hsv_v', label: markKey('HSV value'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'degrees', label: markKey('Rotation degrees'), type: 'number', min: 0, max: 180, step: 0.1 },
            { key: 'translate', label: markKey('Translate'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'scale', label: markKey('Scale'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'shear', label: markKey('Shear'), type: 'number', min: 0, max: 90, step: 0.1 },
            { key: 'perspective', label: markKey('Perspective'), type: 'number', min: 0, max: 1, step: 0.0001 },
            { key: 'flipud', label: markKey('Flip up-down'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'fliplr', label: markKey('Flip left-right'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'mosaic', label: markKey('Mosaic'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'mixup', label: markKey('Mixup'), type: 'number', min: 0, max: 1, step: 0.01 },
            { key: 'pose', label: markKey('Pose loss'), type: 'number', min: 0, max: 100, step: 0.1 },
            { key: 'kobj', label: markKey('Keypoint objectness loss'), type: 'number', min: 0, max: 100, step: 0.1 },
            { key: 'copy_paste', label: markKey('Copy paste'), type: 'number', min: 0, max: 1, step: 0.01 },
        ],
    },
];

export function applicable(key: string, task: string): boolean {
    if (['pose', 'kobj'].includes(key)) return task === 'pose';
    if (task !== 'classify') return true;
    return !['mosaic', 'mixup', 'copy_paste', 'close_mosaic', 'rect', 'single_cls', 'perspective',
        'degrees', 'translate', 'shear'].includes(key);
}

export default function AdvancedConfigurationForm({ task }: { task: string }): JSX.Element {
    const { t } = useTranslation();

    // 与创建任务页同一个口径：**一个** Collapse 项，标题就是 Advanced configuration。
    // 里面按「优化器 / 训练控制 / 数据增强」分三节，字段排成两列，避免一屏塞不下。
    // 注意这里**不能**再套一层 <Form>：antd 的字段注册跟的是最近的 FormStore，
    // 内层 Form 会把所有字段都收走，外层 form.validateFields() 拿不到值，
    // 于是「填了高级参数却没生效」。（旧实现就有这个问题。）
    return (
        <Collapse
            className='cvat-advanced-configuration-wrapper'
            items={[{
                key: 'advanced',
                label: <Text className='cvat-title'>{t('Advanced configuration')}</Text>,
                children: (
                    <div className='cvat-training-advanced-form'>
                        {ADVANCED_GROUPS.map((group) => (
                            <div key={group.key} className='cvat-training-advanced-section'>
                                <Text strong className='cvat-training-advanced-section-title'>
                                    {t(group.title)}
                                </Text>
                                <Row gutter={16}>
                                    {group.fields.filter((field) => applicable(field.key, task)).map((field) => (
                                        <Col span={12} key={field.key}>
                                            <Form.Item
                                                name={field.key}
                                                label={t(field.label)}
                                                valuePropName={field.type === 'switch' ? 'checked' : 'value'}
                                            >
                                                {field.type === 'number' && (
                                                    <InputNumber
                                                        style={{ width: '100%' }}
                                                        min={field.min}
                                                        max={field.max}
                                                        step={field.step}
                                                        placeholder={DEFAULTS[field.key]}
                                                    />
                                                )}
                                                {field.type === 'switch' && <Switch />}
                                                {field.type === 'select' && (
                                                    <Select
                                                        options={(field.options ?? OPTIMIZERS.map((name) => ({
                                                            value: name, label: name,
                                                        })))}
                                                        placeholder={DEFAULTS[field.key]}
                                                    />
                                                )}
                                            </Form.Item>
                                        </Col>
                                    ))}
                                </Row>
                            </div>
                        ))}
                    </div>
                ),
            }]}
        />
    );
}

