// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import i18n from 'i18n';
import React, { useState, useEffect, useCallback } from 'react';
import {
    connect, useDispatch, useSelector,
} from 'react-redux';
import { useHistory } from 'react-router';
import Modal from 'antd/lib/modal';
import Notification from 'antd/lib/notification';
import { DownloadOutlined, QuestionCircleOutlined } from '@ant-design/icons';
import Text from 'antd/lib/typography/Text';
import Select from 'antd/lib/select';
import Input from 'antd/lib/input';
import Form from 'antd/lib/form';
import Switch from 'antd/lib/switch';
import Space from 'antd/lib/space';
import Tooltip from 'antd/lib/tooltip';
import TargetStorageField from 'components/storage/target-storage-field';
import CVATMarkdown from 'components/common/cvat-markdown';
import NameTemplateTooltip from 'components/common/cvat-name-template-tooltip';
import { shallowEqual } from 'utils/redux';
import { CombinedState } from 'reducers';
import { exportActions, exportDatasetAsync } from 'actions/export-actions';
import { makeBulkOperationAsync } from 'actions/bulk-actions';
import {
    Dumper, ProjectOrTaskOrJob, Job, Project,
    Storage, StorageData, StorageLocation, Task,
} from 'cvat-core-wrapper';

type FormValues = {
    selectedFormat: string | undefined;
    saveImages: boolean;
    customName: string | undefined;
    targetStorage: StorageData;
    useProjectTargetStorage: boolean;
};

const initialValues: FormValues = {
    selectedFormat: undefined,
    // AIHUB 导出数据集是为了拿去训练，默认必须带图片；
    // 只导标注的场景用户可以手动关掉。
    saveImages: true,
    customName: undefined,
    targetStorage: {
        location: StorageLocation.LOCAL,
        cloudStorageId: undefined,
    },
    useProjectTargetStorage: true,
};

function ExportDatasetModal(props: Readonly<StateToProps>): JSX.Element {
    const { dumpers, instance } = props;

    const [instanceType, setInstanceType] = useState('');
    const [useDefaultTargetStorage, setUseDefaultTargetStorage] = useState(true);
    const [form] = Form.useForm();
    const [targetStorage, setTargetStorage] = useState<StorageData>({
        location: StorageLocation.LOCAL,
    });
    const [defaultStorageLocation, setDefaultStorageLocation] = useState(StorageLocation.LOCAL);
    const [defaultStorageCloudId, setDefaultStorageCloudId] = useState<number>();
    const [helpMessage, setHelpMessage] = useState('');
    const dispatch = useDispatch();
    const history = useHistory();

    const {
        selectedIds,
        allTasks,
        allProjects,
        allJobs,
    } = useSelector((state: CombinedState) => {
        const getSelectedIds = (): number[] => {
            if (instanceType === 'project') {
                return state.projects.selected;
            }

            if (instanceType === 'task') {
                return state.tasks.selected;
            }

            if (instanceType === 'job') {
                return state.jobs.selected;
            }

            return [];
        };

        return {
            selectedIds: getSelectedIds(),
            allTasks: state.tasks.current,
            allProjects: state.projects.current,
            allJobs: state.jobs.current,
        };
    }, shallowEqual);

    const isBulkMode = selectedIds.length > 1;
    const [selectedInstances, setSelectedInstances] = useState<ProjectOrTaskOrJob[]>([]);
    useEffect(() => {
        if (isBulkMode) {
            let filtered: ProjectOrTaskOrJob[] = [];
            if (instanceType === 'task') {
                filtered = allTasks.filter((t) => selectedIds.includes(t.id));
            } else if (instanceType === 'project') {
                filtered = allProjects.filter((p) => selectedIds.includes(p.id));
            } else if (instanceType === 'job') {
                filtered = allJobs.filter((j) => selectedIds.includes(j.id));
            }
            setSelectedInstances(filtered);
        } else if (instance && (instance instanceof Task || instance instanceof Project || instance instanceof Job)) {
            setSelectedInstances([instance]);
        } else {
            setSelectedInstances([]);
        }
    }, [isBulkMode, instanceType, allTasks, allProjects, allJobs, instance]);

    const [nameTemplate, setNameTemplate] = useState('dataset_task_{{id}}');

    useEffect(() => {
        let newInstanceType = '';
        if (instance instanceof Project) {
            newInstanceType = 'project';
        } else if (instance instanceof Task || instance instanceof Job) {
            if (instance instanceof Task) {
                newInstanceType = 'task';
            } else {
                newInstanceType = 'job';
            }
            // 默认选「Ultralytics YOLO Detection 1.0」：格式清单现在有三项
            // （检测 / 分割 / 旋转框，见 server/app/services/yolo.py::FORMATS），
            // 老名字 "YOLO 1.1" 服务端仍接受但已不列在清单里。
            if (instance.mode === 'interpolation' && instance.dimension === '2d') {
                form.setFieldsValue({ selectedFormat: 'Ultralytics YOLO Detection 1.0' });
            } else if (instance.mode === 'annotation' && instance.dimension === '2d') {
                form.setFieldsValue({ selectedFormat: 'Ultralytics YOLO Detection 1.0' });
            }
        }
        setNameTemplate(`dataset_${newInstanceType}_{{id}}`);
        setInstanceType(newInstanceType);
    }, [instance]);

    useEffect(() => {
        if (instance) {
            setDefaultStorageLocation(instance.targetStorage.location);
            setDefaultStorageCloudId(instance.targetStorage.cloudStorageId);
        }
    }, [instance]);

    useEffect(() => {
        const loc = defaultStorageLocation ? defaultStorageLocation.split('_')[0] : 'local';
        const locLabel = loc === 'local' ? i18n.t('local') : loc;
        const cloudId = defaultStorageCloudId !== undefined && defaultStorageCloudId !== null ? `№${defaultStorageCloudId}` : '';
        setHelpMessage(i18n.t('Export to {{location}} storage {{cloudId}}', { location: locLabel, cloudId }));
    }, [defaultStorageLocation, defaultStorageCloudId]);

    const closeModal = (): void => {
        setUseDefaultTargetStorage(true);
        setTargetStorage({ location: StorageLocation.LOCAL });
        form.resetFields();
        if (instance) {
            dispatch(exportActions.closeExportDatasetModal(instance));
        }
    };

    const handleExport = useCallback(
        (values: FormValues): void => {
            if (isBulkMode) {
                dispatch(makeBulkOperationAsync<ProjectOrTaskOrJob>(
                    selectedInstances,
                    async (inst: ProjectOrTaskOrJob, idx: number) => {
                        let exportName = nameTemplate
                            .replaceAll('{{id}}', String(inst.id))
                            .replaceAll('{{name}}', ('name' in inst ? inst.name : '') ?? '')
                            .replaceAll('{{index}}', String(idx + 1));
                        if (!exportName.endsWith('.zip')) exportName += '.zip';
                        dispatch(
                            exportDatasetAsync(
                                inst,
                                values.selectedFormat as string,
                                values.saveImages,
                                false, // always custom storage in bulk
                                new Storage({
                                    location: values.targetStorage?.location,
                                    cloudStorageId: values.targetStorage?.cloudStorageId,
                                }),
                                exportName,
                            ),
                        );
                    },
                    (inst: ProjectOrTaskOrJob, idx: number, total: number) => (
                        i18n.t('Exporting dataset for {{type}}#{{id}} [{{current}}/{{total}}]', {
                            type: instanceType === 'project' ? i18n.t('project') : instanceType === 'task' ? i18n.t('task') : i18n.t('job'),
                            id: inst.id, current: idx + 1, total,
                        })
                    ),
                ));
                closeModal();
                const resource = values.saveImages ? 'Dataset' : 'Annotations';
                const description = i18n.t('Bulk {{resource}} export was started. You can check progress and download the output [here](/requests).', {
                    resource: resource === 'Dataset' ? i18n.t('dataset') : i18n.t('annotations'),
                });
                Notification.info({
                    message: i18n.t('Bulk {{resource}} export started', { resource: resource.toLowerCase() }),
                    description: (
                        <CVATMarkdown history={history}>{description}</CVATMarkdown>
                    ),
                    className: `cvat-notification-notice-export-${instanceType.split(' ')[0]}-start`,
                });
                return;
            }
            // have to validate format before so it would not be undefined
            dispatch(
                exportDatasetAsync(
                    instance as ProjectOrTaskOrJob,
                    values.selectedFormat as string,
                    values.saveImages,
                    useDefaultTargetStorage,
                    useDefaultTargetStorage ? new Storage({
                        location: defaultStorageLocation,
                        cloudStorageId: defaultStorageCloudId,
                    }) : new Storage(targetStorage),
                    values.customName ? `${values.customName}.zip` : undefined,
                ),
            );
            closeModal();
            const resource = values.saveImages ? 'Dataset' : 'Annotations';
            const description = i18n.t('{{resource}} export was started for the {{type}}. You can check progress and download the output [here](/requests).', {
                resource: resource === 'Dataset' ? i18n.t('Dataset') : i18n.t('Annotations'),
                type: instanceType === 'project' ? i18n.t('project') : instanceType === 'task' ? i18n.t('task') : i18n.t('job'),
            });
            Notification.info({
                message: i18n.t('{{resource}} export started', { resource }),
                description: (
                    <CVATMarkdown history={history}>{description}</CVATMarkdown>
                ),
                className: `cvat-notification-notice-export-${instanceType.split(' ')[0]}-start`,
            });
        },
        [
            instance,
            instanceType,
            useDefaultTargetStorage,
            defaultStorageLocation,
            defaultStorageCloudId,
            targetStorage,
            isBulkMode,
            selectedInstances,
            nameTemplate,
        ],
    );

    let exampleName = `dataset_${instanceType}_1.zip`;
    if (isBulkMode && selectedInstances.length > 0 && selectedInstances[0]) {
        const first = selectedInstances[0];
        const firstName = 'name' in first ? first.name : '';
        exampleName = nameTemplate
            .replaceAll('{{id}}', String(first.id))
            .replaceAll('{{name}}', firstName ?? '')
            .replaceAll('{{index}}', '1');
    }

    const sortedDumpers = dumpers.slice();
    sortedDumpers.sort((a: Dumper, b: Dumper) => a.name.localeCompare(b.name));

    return (
        <Modal
            title={
                isBulkMode ? (
                    <Text strong>
                        {`Export ${selectedInstances.length} ${instanceType}s as datasets`}
                    </Text>
                ) : (
                    <Text strong>{i18n.t('Export {{type}} as a dataset', {
                        type: instanceType === 'task' ? i18n.t('task') : instanceType === 'project' ? i18n.t('project') : instanceType === 'job' ? i18n.t('job') : instanceType,
                    })}</Text>
                )
            }
            open={!!instance}
            onCancel={closeModal}
            onOk={() => form.submit()}
            className={`cvat-modal-export-${instanceType.split(' ')[0]}`}
            destroyOnClose
        >
            <Form
                name={i18n.t('Export dataset')}
                form={form}
                layout='vertical'
                initialValues={initialValues}
                onFinish={handleExport}
            >
                <Form.Item
                    name='selectedFormat'
                    label={<Text strong>{i18n.t('Export format')}</Text>}
                    rules={[{ required: true, message: i18n.t('Please, select a format') }]}
                >
                    <Select virtual={false} placeholder={i18n.t('Select dataset format')} className='cvat-modal-export-select'>
                        {sortedDumpers
                            .filter(
                                (dumper: Dumper): boolean => dumper.dimension === instance?.dimension ||
                                    (instance instanceof Project && instance.dimension === null),
                            )
                            .map(
                                (dumper: Dumper): JSX.Element => (
                                    <Select.Option
                                        value={dumper.name}
                                        key={dumper.name}
                                        className='cvat-modal-export-option-item'
                                    >
                                        <DownloadOutlined />
                                        <Text>{dumper.name}</Text>
                                    </Select.Option>
                                ),
                            )}
                    </Select>
                </Form.Item>
                <Space>
                    <Form.Item
                        className='cvat-modal-export-switch-use-default-storage'
                        name='saveImages'
                        valuePropName='checked'
                    >
                        <Switch className='cvat-modal-export-save-images' />
                    </Form.Item>
                    <Text strong>{i18n.t('Save images')}</Text>
                </Space>
                {isBulkMode ? (
                    <Form.Item label={<Text strong>{i18n.t('Name template')}</Text>} required>
                        <Input
                            value={nameTemplate}
                            onChange={(e) => setNameTemplate(e.target.value)}
                            placeholder='dataset_{{id}}'
                            suffix='.zip'
                            className='cvat-modal-export-filename-input'
                        />
                        <Text type='secondary'>
                            <Tooltip
                                title={(
                                    <NameTemplateTooltip
                                        example={exampleName}
                                    />
                                )}
                            >
                                When forming the dataset name, a template is used.
                                {' '}
                                <QuestionCircleOutlined />
                            </Tooltip>
                        </Text>
                    </Form.Item>
                ) : (
                    <Form.Item label={<Text strong>{i18n.t('Custom name')}</Text>} name='customName'>
                        <Input
                            placeholder={i18n.t('Custom name for a dataset')}
                            suffix='.zip'
                            className='cvat-modal-export-filename-input'
                        />
                    </Form.Item>
                )}
                <TargetStorageField
                    instanceId={instance ? instance.id : null}
                    switchDescription={i18n.t('Use default settings')}
                    switchHelpMessage={helpMessage}
                    useDefaultStorage={isBulkMode ? false : useDefaultTargetStorage}
                    storageDescription={i18n.t('Specify target storage for export dataset')}
                    locationValue={targetStorage.location}
                    onChangeUseDefaultStorage={isBulkMode ? undefined : (value: boolean) => {
                        setUseDefaultTargetStorage(value);
                    }}
                    onChangeStorage={(value: StorageData) => setTargetStorage(value)}
                    onChangeLocationValue={(value: StorageLocation) => { setTargetStorage({ location: value }); }}
                    disableSwitch={isBulkMode}
                />
            </Form>
        </Modal>
    );
}

interface StateToProps {
    dumpers: Dumper[];
    instance: Project | Task | Job | null;
}

function mapStateToProps(state: CombinedState): StateToProps {
    const { instanceType } = state.export;
    const instance = !instanceType ? null : (
        state.export[`${instanceType}s`]
    ).dataset.modalInstance;

    return {
        instance,
        dumpers: state.formats.annotationFormats?.dumpers ?? [],
    };
}

export default connect(mapStateToProps)(ExportDatasetModal);
