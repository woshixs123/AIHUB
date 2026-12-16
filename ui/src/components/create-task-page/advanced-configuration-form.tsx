// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { RefObject } from 'react';
import { Row, Col } from 'antd/lib/grid';
import { PercentageOutlined, QuestionCircleOutlined } from '@ant-design/icons';
import Input from 'antd/lib/input';
import Space from 'antd/lib/space';
import Switch from 'antd/lib/switch';
import Tooltip from 'antd/lib/tooltip';
import Radio from 'antd/lib/radio';
import Form, { FormInstance, RuleObject, RuleRender } from 'antd/lib/form';
import Text from 'antd/lib/typography/Text';
import i18n from 'i18n';
import patterns from 'utils/validation-patterns';
import { isInteger } from 'utils/validation';

import {
    StorageData, StorageLocation,
} from 'cvat-core-wrapper';



// Keep the form control as the direct Form.Item child so Ant Design binds its value.
const ChunkInput = React.forwardRef<React.ComponentRef<typeof Input>, React.ComponentProps<typeof Input>>(
    (props, ref) => (
        <Tooltip title={i18n.t('Frames per media chunk. Leave blank for automatic sizing. Larger chunks reduce requests but use more memory. Automatic examples: 1080p 36, 2K 20, 4K 9, 8K 2.')}>
            <Input {...props} ref={ref} />
        </Tooltip>
    ),
);

export enum SortingMethod {
    LEXICOGRAPHICAL = 'lexicographical',
    NATURAL = 'natural',
    PREDEFINED = 'predefined',
    RANDOM = 'random',
}

export interface AdvancedConfiguration {
    bugTracker?: string;
    imageQuality?: number;
    overlapSize?: number;
    segmentSize?: number;
    startFrame?: number;
    stopFrame?: number;
    frameFilter?: string;
    useZipChunks: boolean;
    dataChunkSize?: number;
    useCache: boolean;
    copyData?: boolean;
    sortingMethod: SortingMethod;
    useProjectSourceStorage: boolean;
    useProjectTargetStorage: boolean;
    sourceStorage: StorageData;
    targetStorage: StorageData;
}

const initialValues: AdvancedConfiguration = {
    imageQuality: 70,
    useZipChunks: true,
    useCache: true,
    copyData: false,
    sortingMethod: SortingMethod.LEXICOGRAPHICAL,
    useProjectSourceStorage: true,
    useProjectTargetStorage: true,

    sourceStorage: {
        location: StorageLocation.LOCAL,
        cloudStorageId: undefined,
    },
    targetStorage: {
        location: StorageLocation.LOCAL,
        cloudStorageId: undefined,
    },
};

interface Props {
    onSubmit(values: AdvancedConfiguration): Promise<void>;
    onChangeSortingMethod(value: SortingMethod): void;
    activeFileManagerTab: string;
}

function validateURL(_: RuleObject, value: string): Promise<void> {
    if (value && !patterns.validateURL.pattern.test(value)) {
        return Promise.reject(new Error(i18n.t('URL is not a valid URL')));
    }

    return Promise.resolve();
}

const validateOverlapSize: RuleRender = ({ getFieldValue }): RuleObject => ({
    validator(_: RuleObject, value?: string | number): Promise<void> {
        if (typeof value !== 'undefined' && value !== '') {
            const segmentSize = getFieldValue('segmentSize');
            if (+value > 0 && !segmentSize) return Promise.reject(new Error(i18n.t('Specify a segment size for overlap')));
            if (typeof segmentSize !== 'undefined' && segmentSize !== '') {
                if (+value > Math.floor(+segmentSize / 2)) {
                    return Promise.reject(new Error(i18n.t('Overlap cannot exceed half the segment size')));
                }
            }
        }

        return Promise.resolve();
    },
});

const validateStopFrame: RuleRender = ({ getFieldValue }): RuleObject => ({
    validator(_: RuleObject, value?: string | number): Promise<void> {
        if (typeof value !== 'undefined' && value !== '') {
            const startFrame = getFieldValue('startFrame');
            if (typeof startFrame !== 'undefined' && startFrame !== '') {
                if (+startFrame > +value) {
                    return Promise.reject(new Error(i18n.t('Start frame must not be more than stop frame')));
                }
            }
        }

        return Promise.resolve();
    },
});

class AdvancedConfigurationForm extends React.PureComponent<Props> {
    private formRef: RefObject<FormInstance>;

    public constructor(props: Props) {
        super(props);
        this.formRef = React.createRef<FormInstance>();
    }

    public async submit(): Promise<void> {
        if (!this.formRef.current) throw new Error(i18n.t('Form ref is empty'));
        const { frameStep, ...values } = await this.formRef.current.validateFields();
        const numeric = ['imageQuality', 'segmentSize', 'overlapSize', 'dataChunkSize', 'startFrame', 'stopFrame'];
        for (const key of numeric) {
            if (values[key] === '' || values[key] == null) delete values[key];
            else values[key] = Number(values[key]);
        }
        await this.props.onSubmit({
            ...initialValues, ...values,
            frameFilter: frameStep ? 'step=' + Number(frameStep) : undefined,
            copyData: this.props.activeFileManagerTab === 'share',
        });
    }

    public resetFields(): void {
        if (this.formRef.current) {
            this.formRef.current.resetFields();
        }
    }

    /* eslint-disable class-methods-use-this */
    private renderSortingMethodRadio(): JSX.Element {
        const { onChangeSortingMethod } = this.props;

        return (
            <Form.Item
                label={i18n.t('Sorting method')} tooltip={i18n.t('Sorting determines frame numbers before sampling.')}
                name='sortingMethod'
                rules={[
                    {
                        required: true,
                        message: i18n.t('The field is required.'),
                    },
                ]}
                help={i18n.t('Specify how to sort images. It is not relevant for videos.')}
            >
                <Radio.Group buttonStyle='solid' onChange={(e) => onChangeSortingMethod(e.target.value)}>
                    <Radio.Button value={SortingMethod.LEXICOGRAPHICAL} key={SortingMethod.LEXICOGRAPHICAL}>
                        {i18n.t('Lexicographical')}
                    </Radio.Button>
                    <Radio.Button value={SortingMethod.NATURAL} key={SortingMethod.NATURAL}>{i18n.t('Natural')}</Radio.Button>
                    <Radio.Button value={SortingMethod.PREDEFINED} key={SortingMethod.PREDEFINED}>
                        {i18n.t('Predefined')}
                    </Radio.Button>
                    <Radio.Button value={SortingMethod.RANDOM} key={SortingMethod.RANDOM}>{i18n.t('Random')}</Radio.Button>
                </Radio.Group>
            </Form.Item>
        );
    }

    private renderImageQuality(): JSX.Element {
        return (
            <Form.Item tooltip={i18n.t('Defines images compression level')}
                label={i18n.t('Image quality')}
                name='imageQuality'
                rules={[
                    {
                        required: true,
                        message: i18n.t('The field is required.'),
                    },
                    { validator: isInteger({ min: 5, max: 100 }) },
                ]}
            >
                <Input size='large' type='number' min={5} max={100} suffix={<PercentageOutlined />} />
            </Form.Item>
        );
    }

    private renderOverlap(): JSX.Element {
        return (
            <Form.Item tooltip={i18n.t('Defines a number of intersected frames between different segments')}
                label={i18n.t('Overlap size')}
                name='overlapSize'
                dependencies={['segmentSize']}
                rules={[{ validator: isInteger({ min: 0 }) }, validateOverlapSize]}
            >
                <Input size='large' type='number' min={0} />
            </Form.Item>
        );
    }

    private renderSegmentSize(): JSX.Element {
        return (
            <Form.Item tooltip={i18n.t('Defines a number of frames in a segment')} label={i18n.t('Segment size')} name='segmentSize' rules={[{ validator: isInteger({ min: 1 }) }]}>
                <Input size='large' type='number' min={1} />
            </Form.Item>
        );
    }

    private renderStartFrame(): JSX.Element {
        return (
            <Form.Item label={i18n.t('Start frame')} tooltip={i18n.t('First source frame, numbered from zero')} name='startFrame' rules={[{ validator: isInteger({ min: 0 }) }]}>
                <Input size='large' type='number' min={0} step={1} />
            </Form.Item>
        );
    }

    private renderStopFrame(): JSX.Element {
        return (
            <Form.Item
                label={i18n.t('Stop frame')} tooltip={i18n.t('Last included source frame. Leave blank to use the last image.')}
                name='stopFrame'
                dependencies={['startFrame']}
                rules={[{ validator: isInteger({ min: 0 }) }, validateStopFrame]}
            >
                <Input size='large' type='number' min={0} step={1} />
            </Form.Item>
        );
    }

    private renderFrameStep(): JSX.Element {
        return (
            <Form.Item label={i18n.t('Frame step')} tooltip={i18n.t('Select every Nth frame. A step of 2 selects frames 0, 2, 4 and so on.')} name='frameStep' rules={[{ validator: isInteger({ min: 1 }) }]}>
                <Input size='large' type='number' min={1} step={1} />
            </Form.Item>
        );
    }

    private renderBugTracker(): JSX.Element {
        return (
            <Form.Item
                hasFeedback
                name='bugTracker'
                label={i18n.t('Issue tracker')} tooltip={i18n.t('Link to the issue tracker for this task')}
                extra={i18n.t('Attach issue tracker where the task is described')}
                rules={[{ validator: validateURL }]}
            >
                <Input size='large' />
            </Form.Item>
        );
    }

    private renderCreateTaskMethod(): JSX.Element {
        return (
            <Space>
                <Form.Item
                    name='useCache'
                    valuePropName='checked'
                    className='cvat-settings-switch'
                >
                    <Switch />
                </Form.Item>
                <Text className='cvat-text-color'>{i18n.t('Use cache')}</Text>
                <Tooltip title={i18n.t('Using cache to store data.')}>
                    <QuestionCircleOutlined style={{ opacity: 0.5 }} />
                </Tooltip>
            </Space>
        );
    }

    private renderChunkSize(): JSX.Element {
        return (
            <Form.Item tooltip={i18n.t('Frames per media chunk. Leave blank for automatic sizing. Larger chunks reduce requests but use more memory. Automatic examples: 1080p 36, 2K 20, 4K 9, 8K 2.')} label={i18n.t('Chunk size')} name='dataChunkSize' rules={[{ validator: isInteger({ min: 1 }) }]}>
                <ChunkInput size='large' type='number' />
            </Form.Item>
        );
    }

    public render(): JSX.Element {
        const { activeFileManagerTab } = this.props;
        return (
            <Form initialValues={initialValues} ref={this.formRef} layout='vertical'>
                <Row>
                    <Col>{this.renderSortingMethodRadio()}</Col>
                </Row>
                {activeFileManagerTab === 'share' ? (
                    <Row>
                        <Col><Text>{i18n.t('Shared files are copied into AIHUB storage')}</Text></Col>
                    </Row>
                ) : null}
                <Row>
                    <Col span={12}>{this.renderCreateTaskMethod()}</Col>
                </Row>
                <Row justify='start'>
                    <Col span={7}>{this.renderImageQuality()}</Col>
                    <Col span={7} offset={1}>
                        {this.renderOverlap()}
                    </Col>
                    <Col span={7} offset={1}>
                        {this.renderSegmentSize()}
                    </Col>
                </Row>

                <Row justify='start'>
                    <Col span={7}>{this.renderStartFrame()}</Col>
                    <Col span={7} offset={1}>
                        {this.renderStopFrame()}
                    </Col>
                    <Col span={7} offset={1}>
                        {this.renderFrameStep()}
                    </Col>
                </Row>

                <Row justify='start'>
                    <Col span={7}>{this.renderChunkSize()}</Col>
                </Row>

                <Row>
                    <Col span={24}>{this.renderBugTracker()}</Col>
                </Row>
                <Text type='secondary'>{i18n.t('Imports and exports use local storage')}</Text>
            </Form>
        );
    }
}

export default AdvancedConfigurationForm;
