// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

// 移植自 cvat-ui/src/components/email-confirmation-pages/email-verification-sent.tsx
// 页面骨架与类名保持上游原样（styles.scss 里的 id 选择器依赖它们）。
// AIHUB 扩展：上游这个页面只有「去登录」，没有重发入口；本项目按任务书阶段 5
// 补一个「重新发送验证邮件」，带 60 秒倒计时防连点。

import React, { useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Col, Row } from 'antd/lib/grid';
import Layout from 'antd/lib/layout';
import Button from 'antd/lib/button';
import Input from 'antd/lib/input';
import notification from 'antd/lib/notification';
import Text from 'antd/lib/typography/Text';
import { useTranslation } from 'react-i18next';
import { getCore } from 'cvat-core-wrapper';
import './styles.scss';

const { Content } = Layout;
const core = getCore();

// 与后端限流（同一邮箱每分钟 1 次）对齐：前端先挡住，少打一趟 429
const RESEND_COOLDOWN_SECONDS = 60;

/**
 * Component for displaying message that email should be verified
 */

export default function EmailVerificationSentPage(): JSX.Element {
    const { t } = useTranslation();
    const location = useLocation<{ email?: string } | undefined>();

    // 登录页跳过来时会带上刚才输入的账号；只有形似邮箱时才预填
    const [email, setEmail] = useState<string>(location.state?.email || '');
    const [countdown, setCountdown] = useState(0);
    const [sending, setSending] = useState(false);

    useEffect(() => {
        if (countdown <= 0) {
            return undefined;
        }
        const timer = window.setTimeout(() => setCountdown(countdown - 1), 1000);
        return (): void => window.clearTimeout(timer);
    }, [countdown]);

    const onResend = async (): Promise<void> => {
        const value = email.trim();
        if (!value || countdown > 0 || sending) {
            return;
        }
        setSending(true);
        try {
            // 免登录接口：后端不论邮箱是否存在都回 204，这里只按 HTTP 结果提示
            await core.server.request('/api/auth/email/resend', {
                method: 'POST',
                data: { email: value },
            });
            setCountdown(RESEND_COOLDOWN_SECONDS);
            notification.success({
                message: t('The verification email has been sent. Check your inbox.'),
            });
        } catch (error) {
            notification.error({
                message: t('Could not send the verification email'),
                description: (error as Error).message,
            });
        } finally {
            setSending(false);
        }
    };

    return (
        <Layout>
            <Content>
                <Row justify='center' align='middle' id='email-verification-sent-page-container'>
                    <Col>
                        <h1>{t('Please, confirm your email')}</h1>
                        <div className='cvat-email-verification-resend'>
                            <Text type='secondary'>
                                {t('We have sent a verification link to your email. If you did not receive it, request a new one below.')}
                            </Text>
                            <Input
                                className='cvat-email-verification-resend-input'
                                type='email'
                                placeholder={t('Email')}
                                value={email}
                                onChange={(event): void => setEmail(event.target.value)}
                                onPressEnter={(): void => {
                                    onResend();
                                }}
                            />
                            <Button
                                className='cvat-email-verification-resend-button'
                                type='primary'
                                loading={sending}
                                disabled={!email.trim() || countdown > 0}
                                onClick={onResend}
                            >
                                {
                                    countdown > 0
                                        ? t('Resend in {{seconds}}s', { seconds: countdown })
                                        : t('Resend verification email')
                                }
                            </Button>
                        </div>
                        <Button className='cvat-go-to-login-button' type='link' href='/auth/login'>
                            {t('Go to login page')}
                        </Button>
                    </Col>
                </Row>
            </Content>
        </Layout>
    );
}
