// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React from 'react';
import { useTranslation } from 'react-i18next';
import Select from 'antd/lib/select';
import Form from 'antd/lib/form';

import { StorageData, StorageLocation } from 'cvat-core-wrapper';

const { Option } = Select;

export interface Props {
    locationName: string[];
    selectCloudStorageName: string[];
    locationValue: StorageLocation;
    onChangeLocationValue?: (value: StorageLocation) => void;
    onChangeStorage?: (value: StorageData) => void;
}

/**
 * 存储位置选择。上游在这里提供 local / cloud_storage 两项，本项目已裁剪云存储
 * （见阶段 1 决策），只剩 local；保留表单字段名与 StorageData 结构，避免影响
 * 导出 / 导入 / 备份的请求体。
 */
export default function StorageField(props: Props): JSX.Element {
    const {
        locationName,
        locationValue,
        onChangeStorage,
        onChangeLocationValue,
    } = props;
    const { t } = useTranslation();

    React.useEffect(() => {
        if (onChangeStorage) {
            onChangeStorage({
                location: locationValue,
                cloudStorageId: undefined,
            });
        }
    }, [locationValue]);

    return (
        <Form.Item name={locationName}>
            <Select
                virtual={false}
                onChange={(location: StorageLocation) => {
                    if (onChangeLocationValue) onChangeLocationValue(location);
                }}
                className={`cvat-select-${locationName[0]}`}
            >
                <Option value={StorageLocation.LOCAL} key={StorageLocation.LOCAL}>
                    {t('Local')}
                </Option>
            </Select>
        </Form.Item>
    );
}
