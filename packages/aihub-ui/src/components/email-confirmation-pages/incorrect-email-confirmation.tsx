// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// 移植自 cvat-ui/src/components/email-confirmation-pages/incorrect-email-confirmation.tsx
// 仅汉化文案。

import React from 'react';
import { Col, Row } from 'antd/lib/grid';
import Layout from 'antd/lib/layout';
import Button from 'antd/lib/button';
import './styles.scss';

const { Content } = Layout;

/**
 * Component for displaying message that email confirmation URL is incorrect
 */

export default function IncorrectEmailConfirmationPage(): JSX.Element {
    return (
        <Layout>
            <Content>
                <Row justify='center' align='middle' id='incorrect-email-confirmation-page-container'>
                    <Col>
                        <h1>
                            该邮箱验证链接已失效或无效。
                        </h1>
                        <p>
                            请重新发起一次邮箱验证请求。
                        </p>
                        <Button className='cvat-go-to-login-button' type='link' href='/auth/login'>
                            返回登录页
                        </Button>
                    </Col>
                </Row>
            </Content>
        </Layout>
    );
}
