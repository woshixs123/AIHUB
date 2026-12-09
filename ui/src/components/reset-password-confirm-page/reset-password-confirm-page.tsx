// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// 移植自 cvat-ui/src/components/reset-password-confirm-page/reset-password-confirm-page.tsx
// 与上游的差异只有一处写法：上游用 connect(mapStateToProps, mapDispatchToProps)，
// 本项目统一用 hooks（useDispatch / useSelector），行为完全一致；文案汉化。

import React from 'react';
import { useDispatch, useSelector } from 'react-redux';
import Title from 'antd/lib/typography/Title';
import { Row, Col } from 'antd/lib/grid';
import Layout from 'antd/lib/layout';
import { useTranslation } from 'react-i18next';

import { CombinedState } from 'reducers';
import { resetPasswordAsync } from 'actions/auth-actions';
import ResetPasswordConfirmForm, { ResetPasswordConfirmData } from './reset-password-confirm-form';

function ResetPasswordConfirmPageComponent(): JSX.Element {
    const { t } = useTranslation();
    const dispatch = useDispatch();
    const fetching = useSelector((state: CombinedState) => state.auth.fetching);

    const sizes = {
        xs: { span: 14 },
        sm: { span: 14 },
        md: { span: 10 },
        lg: { span: 4 },
        xl: { span: 4 },
    };

    const { Content } = Layout;

    return (
        <Layout>
            <Content>
                <Row justify='center' align='middle' style={{ height: '100%' }}>
                    <Col {...sizes}>
                        <Title level={2}> {t('Change password')} </Title>
                        <ResetPasswordConfirmForm
                            fetching={fetching}
                            onSubmit={(data: ResetPasswordConfirmData): void => {
                                dispatch(resetPasswordAsync(
                                    data.newPassword1,
                                    data.newPassword2,
                                    data.uid,
                                    data.token,
                                ));
                            }}
                        />
                    </Col>
                </Row>
            </Content>
        </Layout>
    );
}

export default React.memo(ResetPasswordConfirmPageComponent);
