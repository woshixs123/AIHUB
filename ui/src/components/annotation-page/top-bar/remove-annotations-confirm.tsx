// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { useState } from 'react';
import Checkbox from 'antd/lib/checkbox';
import Collapse from 'antd/lib/collapse';
import InputNumber from 'antd/lib/input-number';
import Modal from 'antd/lib/modal';
import Space from 'antd/lib/space';
import Text from 'antd/lib/typography/Text';
import { useTranslation } from 'react-i18next';
import CVATTooltip from 'components/common/cvat-tooltip';

interface Props {
    startFrame: number;
    stopFrame: number;
    onClose(): void;
    onRemove(from: number | undefined, to: number | undefined, onlyKeyframes: boolean): void;
}

export default function RemoveAnnotationsConfirm({
    startFrame, stopFrame, onClose, onRemove,
}: Props): JSX.Element {
    const { t } = useTranslation();
    const [from, setFrom] = useState<number>();
    const [to, setTo] = useState<number>();
    const [onlyKeyframes, setOnlyKeyframes] = useState(false);
    const invalid = (from ?? startFrame) > (to ?? stopFrame);
    const inputProps = { min: startFrame, max: stopFrame, precision: 0 };
    return (
        <Modal
            open
            className='cvat-modal-confirm-remove-annotation'
            title={t('Remove Annotations')}
            okText={t('Remove')}
            cancelText={t('Cancel')}
            okButtonProps={{ danger: true, disabled: invalid }}
            onCancel={onClose}
            onOk={() => {
                if (invalid) return;
                onRemove(from, to, onlyKeyframes);
                onClose();
            }}
        >
            <p>
                {t('You are about to remove all annotations from every frame. ')}
                {t('If you want to remove them from certain frames only, select a range below. ')}
                {t('Changes take effect only when you save the job.')}
            </p>
            <Collapse
                bordered={false}
                items={[{
                    key: 'range',
                    label: t('Select Range'),
                    children: (
                        <Space direction='vertical'>
                            <Space wrap>
                                <label>
                                    {t('From: ')}
                                    <InputNumber<number>
                                        {...inputProps}
                                        value={from ?? null}
                                        placeholder={String(startFrame)}
                                        onChange={(v) => setFrom(v ?? undefined)}
                                    />
                                </label>
                                <label>
                                    {t('  To: ')}
                                    <InputNumber<number>
                                        {...inputProps}
                                        value={to ?? null}
                                        placeholder={String(stopFrame)}
                                        onChange={(v) => setTo(v ?? undefined)}
                                    />
                                </label>
                            </Space>
                            {invalid && <Text type='danger'>{t('The start frame cannot exceed the end frame.')}</Text>}
                            <CVATTooltip title={t('Applicable only for annotations in range')}>
                                <Checkbox
                                    checked={onlyKeyframes}
                                    onChange={(event) => setOnlyKeyframes(event.target.checked)}
                                >
                                    {t('Delete only keyframes for tracks')}
                                </Checkbox>
                            </CVATTooltip>
                        </Space>
                    ),
                }]}
            />
        </Modal>
    );
}
