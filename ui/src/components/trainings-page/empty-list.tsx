// 训练列表空态。照 models-page/empty-list.tsx。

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
        <div className='cvat-empty-trainings-list'>
            <Empty
                image={notFound ? Empty.PRESENTED_IMAGE_SIMPLE : Empty.PRESENTED_IMAGE_DEFAULT}
                description={(
                    notFound ? <Text strong>{t('No trainings found')}</Text> : (
                        <div>
                            <Row justify='center' align='middle'>
                                <Col>
                                    <Text strong>{t('No trainings yet')}</Text>
                                </Col>
                            </Row>
                            <Row justify='center' align='middle'>
                                <Col>
                                    <Text type='secondary'>
                                        {t('Annotate a project first, then train a YOLO model on it')}
                                    </Text>
                                </Col>
                            </Row>
                            <Row justify='center' align='middle'>
                                <Col>
                                    <Text type='secondary'>
                                        {t('Click "Create a new training" in the top right corner')}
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
