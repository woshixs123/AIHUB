// 创建训练页的外壳。结构照 create-project-page/create-project-page.tsx：
// 居中一列 + cvat-title，不弹窗。

import './styles.scss';
import React from 'react';
import i18n from 'i18n';
import { Row, Col } from 'antd/lib/grid';
import Text from 'antd/lib/typography/Text';

import CreateTrainingContent from './create-training-content';

function CreateTrainingPageComponent(): JSX.Element {
    return (
        <Row justify='center' align='top' className='cvat-create-work-form-wrapper'>
            <Col md={20} lg={16} xl={14} xxl={9}>
                <Text className='cvat-title'>{i18n.t('Create a new training')}</Text>
                <CreateTrainingContent />
            </Col>
        </Row>
    );
}

export default React.memo(CreateTrainingPageComponent);
