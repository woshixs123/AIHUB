// 创建训练页的外壳。结构照 create-project-page/create-project-page.tsx：
// 居中一列 + cvat-title，不弹窗。
//
// 权限：创建训练仅管理员（后端 POST /api/trainings 也返回 403）。入口按钮在
// 训练页顶栏对所有可见，但非管理员点进来（或直接敲 URL）时这里兜一道：
// 提示「需要管理员权限」并退回列表，不渲染表单。

import './styles.scss';
import React, { useEffect } from 'react';
import { useSelector } from 'react-redux';
import { useHistory } from 'react-router';
import i18n from 'i18n';
import { Row, Col } from 'antd/lib/grid';
import Text from 'antd/lib/typography/Text';
import message from 'antd/lib/message';
import { CombinedState } from 'reducers';

import CreateTrainingContent from './create-training-content';

function CreateTrainingPageComponent(): JSX.Element | null {
    const history = useHistory();
    const user = useSelector((state: CombinedState) => state.auth.user);
    const isAdmin = !!user?.isStaff;

    useEffect(() => {
        if (isAdmin) return;
        // 用 replace 而不是 push：退回去时不该再回到这一页
        message.error(i18n.t('Administrator permission is required.'));
        history.replace('/trainings');
    }, [isAdmin, history]);

    if (!isAdmin) return null;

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