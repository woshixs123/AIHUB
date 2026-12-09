// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React from 'react';
import { connect } from 'react-redux';
import Result from 'antd/lib/result';
import Text from 'antd/lib/typography/Text';
import Paragraph from 'antd/lib/typography/Paragraph';
import Collapse from 'antd/lib/collapse';
import TextArea from 'antd/lib/input/TextArea';

import { ThunkDispatch } from 'utils/redux';
import { resetAfterErrorAsync } from 'actions/boundaries-actions';
import { CombinedState } from 'reducers';
import { logError } from 'cvat-logger';
import config from 'config';
// 类是 PureComponent，用不了 hooks；错误页是一次性页面，用单例 t() 即可
import i18n from 'i18n';
import { Trans } from 'react-i18next';

interface OwnProps {
    children: JSX.Element;
}

interface StateToProps {
    job: any | null;
    serverVersion: string;
    uiVersion: string;
}

interface DispatchToProps {
    restore(): void;
}

interface State {
    hasError: boolean;
    error: Error | null;
}

function mapStateToProps(state: CombinedState): StateToProps {
    const {
        annotation: {
            job: { instance: job },
        },
        about: { server, packageVersion },
    } = state;

    return {
        job,
        serverVersion: server.version as string,
        uiVersion: packageVersion.ui,
    };
}

function mapDispatchToProps(dispatch: ThunkDispatch): DispatchToProps {
    return {
        restore(): void {
            dispatch(resetAfterErrorAsync());
        },
    };
}

type Props = StateToProps & DispatchToProps & OwnProps;
class GlobalErrorBoundary extends React.PureComponent<Props, State> {
    public constructor(props: Props) {
        super(props);
        this.state = {
            hasError: false,
            error: null,
        };
    }

    static getDerivedStateFromError(error: Error): State {
        return {
            hasError: true,
            error,
        };
    }

    public componentDidCatch(error: Error, errorInfo: React.ErrorInfo): void {
        logError(error, true, {
            type: 'component',
            componentStack: errorInfo.componentStack,
        });
    }

    public render(): React.ReactNode {
        const {
            restore, job, serverVersion, uiVersion,
        } = this.props;

        const { hasError, error } = this.state;

        const restoreGlobalState = (): void => {
            this.setState({
                error: null,
                hasError: false,
            });

            restore();
        };

        if (hasError && error) {
            const message = `${error.name}\n${error.message}\n\n${error.stack}`;
            return (
                <div className='cvat-global-boundary'>
                    <Result
                        status='error'
                        title={i18n.t('Oops, something went wrong')}
                        subTitle={i18n.t('More likely there are some issues with the tool')}
                    >
                        <div>
                            <Paragraph>
                                <Paragraph strong>{i18n.t('What has happened?')}</Paragraph>
                                <Paragraph>{i18n.t('Program error has just occurred')}</Paragraph>
                                <Collapse
                                    accordion
                                    defaultActiveKey={['errorMessage']}
                                    items={[{
                                        key: 'errorMessage',
                                        label: i18n.t('Exception details'),
                                        children: (
                                            <Text type='danger'>
                                                <TextArea
                                                    className='cvat-global-boundary-error-field'
                                                    autoSize
                                                    value={message}
                                                />
                                            </Text>
                                        ),
                                    }]}
                                />
                            </Paragraph>

                            <Paragraph>
                                <Text strong>{i18n.t('What should I do?')}</Text>
                            </Paragraph>
                            <ul>
                                <li>
                                    <Trans
                                        i18nKey='Notify an administrator or submit the issue directly on <0>GitHub.</0> Please, provide also:'
                                        components={[<a key='github' href={config.GITHUB_URL}>GitHub.</a>]}
                                    />
                                    <ul>
                                        <li>{i18n.t('Full error message above')}</li>
                                        <li>{i18n.t('Steps to reproduce the issue')}</li>
                                        <li>{i18n.t('Your operating system and browser version')}</li>
                                        <li>{i18n.t('CVAT version')}</li>
                                        <ul>
                                            <li>
                                                <Text strong>{i18n.t('Server:')} </Text>
                                                {serverVersion}
                                            </li>
                                            <li>
                                                <Text strong>{i18n.t('UI:')} </Text>
                                                {uiVersion}
                                            </li>
                                        </ul>
                                    </ul>
                                </li>
                                {job ? (
                                    <li>
                                        <Trans
                                            i18nKey='Press <0>here</0> if you wish CVAT tried to restore your annotation progress or <1>update</1> the page'
                                            components={[
                                                <a key='restore' onClick={restoreGlobalState}>here</a>,
                                                <a key='reload' onClick={() => window.location.reload()}>update</a>,
                                            ]}
                                        />
                                    </li>
                                ) : (
                                    <li>
                                        <Trans
                                            i18nKey='Please, <0>update</0> the page'
                                            components={[<a key='reload' onClick={() => window.location.reload()}>update</a>]}
                                        />
                                    </li>
                                )}
                            </ul>
                        </div>
                    </Result>
                </div>
            );
        }

        const { children } = this.props;
        return children;
    }
}

export default connect(mapStateToProps, mapDispatchToProps)(GlobalErrorBoundary);
