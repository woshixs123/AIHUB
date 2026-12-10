// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React from 'react';
import { useTranslation } from 'react-i18next';
import Text from 'antd/lib/typography/Text';
import { Row, Col } from 'antd/lib/grid';
import Empty from 'antd/lib/empty';

interface Props {
    notFound?: boolean;
}

export default function EmptyListComponent(props: Readonly<Props>): JSX.Element {
    const { notFound = false } = props;
    const { t } = useTranslation();

    return (
        <div className='cvat-empty-models-list'>
            <Empty
                image={notFound ? Empty.PRESENTED_IMAGE_SIMPLE : Empty.PRESENTED_IMAGE_DEFAULT}
                description={(
                    notFound ? <Text strong>{t('No models found')}</Text> : (
                    <div>
                        <Row justify='center' align='middle'>
                            <Col>
                                <Text strong>{t('No models available yet')}</Text>
                            </Col>
                        </Row>
                        <Row justify='center' align='middle'>
                            <Col>
                                <Text type='secondary'>
                                    {t('Annotate first, then export a YOLO dataset and train')}
                                </Text>
                            </Col>
                        </Row>
                        <Row justify='center' align='middle'>
                            <Col>
                                <Text type='secondary'>
                                    {t('Trained models appear here and can be used for automatic annotation')}
                                </Text>
                            </Col>
                        </Row>
                    </div>
                    )
                )}
            />
        </div>
    );
}
