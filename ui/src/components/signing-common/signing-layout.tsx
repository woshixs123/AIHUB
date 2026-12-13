// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React from 'react';
import Layout from 'antd/lib/layout';
import Button from 'antd/lib/button';
import { Col, Row } from 'antd/lib/grid';
import Title from 'antd/lib/typography/Title';
import { useTranslation } from 'react-i18next';
import CVATLogo from 'components/common/cvat-logo';
import { getLanguage, normalizeLanguage, setLanguage } from 'i18n';
import type { Language } from 'i18n';
import SVGSigningBackground from '../../assets/signing-background.svg';

interface SignInLayoutComponentProps {
    children: JSX.Element | JSX.Element[];
}

interface Sizes {
    xs?: { span: number };
    sm?: { span: number };
    md?: { span: number };
    lg?: { span: number };
    xl?: { span: number };
    xxl?: { span: number };
}

interface FormSizes {
    wrapper: Sizes;
    form: Sizes;
}

export const formSizes: FormSizes = {
    wrapper: {
        xs: { span: 24 },
        sm: { span: 24 },
        md: { span: 24 },
        lg: { span: 24 },
        xl: { span: 15 },
        xxl: { span: 12 },
    },
    form: {
        xs: { span: 14 },
        sm: { span: 14 },
        md: { span: 14 },
        lg: { span: 14 },
        xl: { span: 16 },
        xxl: { span: 16 },
    },
};

function SignInLayout(props: SignInLayoutComponentProps): JSX.Element {
    const { children } = props;
    const { Content, Header } = Layout;
    // 副标题不再走后台配置（site_subtitle 是单值，英文界面下会显示中文），
    // 改为固定文案 + i18n：切语言即时生效，中英各自通顺。
    // 上游 CVAT 同样是硬编码单值（settings.ABOUT_INFO["subtitle"]），这里只是换成翻译文件。
    const { t, i18n } = useTranslation();
    // 登录页没有 header 用户菜单，语言入口只能放在这里；
    // 用 i18n.language 而不是 getLanguage()，切换后 useTranslation 会触发重渲染
    const language: Language = normalizeLanguage(i18n.language || getLanguage());

    const titleSizes = {
        xs: { span: 0 },
        sm: { span: 0 },
        md: { span: 0 },
        lg: { span: 0 },
        xl: { span: 8 },
        xxl: { span: 10 },
    };
    const logoSizes = {
        xs: { span: 21 },
        sm: { span: 21 },
        md: { span: 21 },
        lg: { span: 21 },
        xl: { span: 21 },
        xxl: { span: 22 },
    };
    return (
        <Layout>
            <SVGSigningBackground className='cvat-signing-background' />
            <Header className='cvat-signing-header'>
                <div className='cvat-signing-language'>
                    <Button
                        type='text'
                        className={language === 'zh' ? 'cvat-signing-language-active' : ''}
                        onClick={() => setLanguage('zh')}
                    >
                        中文
                    </Button>
                    <span className='cvat-signing-language-divider'>/</span>
                    <Button
                        type='text'
                        className={language === 'en' ? 'cvat-signing-language-active' : ''}
                        onClick={() => setLanguage('en')}
                    >
                        English
                    </Button>
                </div>
                <Row className='cvat-signing-header-logo-wrapper' justify='center' align='middle'>
                    <Col {...logoSizes}>
                        <CVATLogo />
                    </Col>
                </Row>
            </Header>
            <Layout className='cvat-signing-layout'>
                <Content>
                    <Row justify='center' align='middle' style={{ height: '100%' }}>
                        <Col {...titleSizes} className='cvat-signing-title'>
                            {/* 副标题分两行：单行太长（68px 字号下会挤满整块区域），
                                第二行比第一行略长，视觉上像一句完整的标语。 */}
                            <Title>
                                {t('Annotate & Train')}
                                <br />
                                {t('One Smart Platform')}
                            </Title>
                        </Col>
                        {children}
                    </Row>
                </Content>
            </Layout>
        </Layout>
    );
}

export default SignInLayout;
