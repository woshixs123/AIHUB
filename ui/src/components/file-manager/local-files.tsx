// Copyright (C) 2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { useTranslation } from 'react-i18next';

import Text from 'antd/lib/typography/Text';
import Upload, { RcFile } from 'antd/lib/upload';
import { InboxOutlined } from '@ant-design/icons';

interface Props {
    files: File[];
    many: boolean;
    onUpload: (_: RcFile, uploadedFiles: RcFile[]) => boolean;
}

export default function LocalFiles(props: Props): JSX.Element {
    const { files, onUpload, many } = props;
    const { t } = useTranslation();
    const hintText = many ? t('Select images or ZIP archives. Each file creates a separate task.') :
        t('Select one or more images or a single ZIP archive of images.');

    return (
        <>
            <Upload.Dragger
                multiple
                accept={many ? '.jpg,.jpeg,.bmp,.png,.webp,.tif,.tiff,.zip' :
                    '.jpg,.jpeg,.bmp,.png,.webp,.tif,.tiff,.zip,.jsonl'}
                listType='text'
                fileList={files as any[]}
                showUploadList={
                    files.length < 5 && {
                        showRemoveIcon: false,
                    }
                }
                beforeUpload={onUpload}
            >
                <p className='ant-upload-drag-icon'>
                    <InboxOutlined />
                </p>
                <p className='ant-upload-text'>{t('Click or drag files to this area')}</p>
                <p className='ant-upload-hint'>{ hintText }</p>
                <p className='ant-upload-hint'>{t('Folders in ZIP archives are scanned. Nested archives are skipped.')}</p>
                {!many && <p className='ant-upload-hint'>{t('Predefined order uses an optional JSONL manifest or ZIP entry order.')}</p>}
            </Upload.Dragger>
            {files.length >= 5 && (
                <>
                    <br />
                    <Text className='cvat-text-color'>{t('{{count}} files selected', { count: files.length })}</Text>
                </>
            )}
        </>
    );
}
