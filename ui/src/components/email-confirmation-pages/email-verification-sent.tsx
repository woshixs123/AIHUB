// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// 移植自 cvat-ui/src/components/email-confirmation-pages/email-verification-sent.tsx
// 仅汉化文案，结构与类名保持上游原样（styles.scss 里的 id 选择器依赖它们）。

import React from 'react';
import { Col, Row } from 'antd/lib/grid';
import Layout from 'antd/lib/layout';
import Button from 'antd/lib/button';
import './styles.scss';

const { Content } = Layout;

/**
 * Component for displaying message that email should be verified
 */

export default function EmailVerificationSentPage(): JSX.Element {
    return (
        <Layout>
            <Content>
                <Row justify='center' align='middle' id='email-verification-sent-page-container'>
                    <Col>
                        <h1>请确认您的邮箱</h1>
                        <Button className='cvat-go-to-login-button' type='link' href='/auth/login'>
                            返回登录页
                        </Button>
                    </Col>
                </Row>
            </Content>
        </Layout>
    );
}
