// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { useTranslation } from 'react-i18next';
import Divider from 'antd/lib/divider';
import { ExportOutlined, PlusOutlined } from '@ant-design/icons';

import './styles.scss';

export default function ModelSelectorDropdownContent({ children }: { children?: React.ReactNode }): JSX.Element {
    const { t } = useTranslation();
    return (
        <>
            {children}
            {children && <Divider style={{ margin: '4px 0' }} />}
            <a
                href='/models'
                target='_blank'
                rel='noopener noreferrer'
                className='cvat-model-selector-add-model'
            >
                <PlusOutlined />
                <span>{t('Add your own model')}</span>
                <ExportOutlined className='cvat-model-selector-external-link' />
            </a>
        </>
    );
}
