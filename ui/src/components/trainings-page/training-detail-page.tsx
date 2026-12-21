import './styles.scss';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useHistory, useParams } from 'react-router';
import { useSelector } from 'react-redux';
import { useTranslation } from 'react-i18next';
import Spin from 'antd/lib/spin';
import Result from 'antd/lib/result';
import Button from 'antd/lib/button';
import Modal from 'antd/lib/modal';
import message from 'antd/lib/message';
import notification from 'antd/lib/notification';
import { getCore } from 'cvat-core-wrapper';
import { CombinedState } from 'reducers';
import { subscribe } from '../../live';
import { TrainingRun } from './types';
import TrainingDetailPanel from './training-detail-panel';
import { downloadTrainingOnnx } from './download-onnx';

const core = getCore();

export default function TrainingDetailPage(): JSX.Element {
    const { t } = useTranslation();
    const history = useHistory();
    const id = Number(useParams<{ id: string }>().id);
    const user = useSelector((state: CombinedState) => state.auth.user);
    const [run, setRun] = useState<TrainingRun | null>(null);
    const [loading, setLoading] = useState(true);
    const [notFound, setNotFound] = useState(false);
    const requestVersion = useRef(0);

    const loadRun = useCallback(async (silent = false): Promise<void> => {
        const version = ++requestVersion.current;
        if (!Number.isSafeInteger(id) || id <= 0) {
            setNotFound(true);
            setLoading(false);
            return;
        }
        try {
            const response = await core.server.request(`/api/trainings/${id}`, {}) as {
                data?: TrainingRun;
            };
            if (version !== requestVersion.current) return;
            if (response.data) {
                setRun(response.data);
                setNotFound(false);
            } else {
                setNotFound(true);
            }
        } catch (error) {
            if (version !== requestVersion.current) return;
            if (!silent) {
                notification.error({
                    message: t('Could not receive the requested training from the server'),
                    description: (error as Error).message,
                });
            }
            setNotFound(true);
        } finally {
            if (version === requestVersion.current) setLoading(false);
        }
    }, [id, t]);

    useEffect(() => {
        setLoading(true);
        setNotFound(false);
        void loadRun();
    }, [loadRun]);

    useEffect(() => {
        const unsubscribe = subscribe<{
            kind: string;
            id?: number;
            run?: TrainingRun;
        }>('/api/stream/trainings', user?.id ?? 0, (event) => {
            if (document.hidden) return;
            if (event.kind === 'snapshot' || event.kind === 'resync') {
                void loadRun(true);
            } else if (event.kind === 'deleted' && event.id === id) {
                requestVersion.current += 1;
                setRun(null);
                setNotFound(true);
            } else if (event.run?.id === id) {
                setRun(event.run);
            }
        }, () => { if (!document.hidden) void loadRun(true); });
        const onVisibilityChange = (): void => {
            if (!document.hidden) void loadRun(true);
        };
        document.addEventListener('visibilitychange', onVisibilityChange);
        return () => {
            unsubscribe();
            document.removeEventListener('visibilitychange', onVisibilityChange);
        };
    }, [id, loadRun, user?.id]);

    const cancelRun = useCallback(async (current: TrainingRun) => {
        try {
            const response = await core.server.request(`/api/trainings/${current.id}/cancel`, {
                method: 'POST',
            }) as { data?: TrainingRun };
            if (response.data) setRun(response.data);
            message.success(t('The training has been cancelled'));
        } catch (error) {
            message.error((error as Error).message);
        }
    }, [t]);

    const deleteRun = useCallback((current: TrainingRun) => {
        Modal.confirm({
            title: t('Delete the training "{{name}}"?', { name: current.name }),
            content: t('The record, the weights and the logs of this training will be deleted as well. This cannot be undone.'),
            okText: t('Delete'),
            okButtonProps: { danger: true },
            cancelText: t('Cancel'),
            onOk: async () => {
                await core.server.request(`/api/trainings/${current.id}`, { method: 'DELETE' });
                history.replace('/trainings');
            },
        });
    }, [history, t]);

    const downloadWeights = useCallback((current: TrainingRun) => {
        const anchor = document.createElement('a');
        anchor.href = `/api/trainings/${current.id}/weights`;
        anchor.download = '';
        anchor.click();
    }, []);

    if (loading) return <Spin size='large' className='cvat-spinner' />;
    if (notFound || !run) {
        return (
            <Result
                className='cvat-not-found'
                status='404'
                title={t('There was something wrong during getting the training')}
                subTitle={t('Please, be sure information you tried to get exist and you have access')}
                extra={<Button type='primary' onClick={() => history.push('/trainings')}>{t('Return to Previous Page')}</Button>}
            />
        );
    }

    const canManage = !!user?.isStaff || (run.owner_id != null && run.owner_id === user?.id);
    return (
        <TrainingDetailPanel
            userId={user?.id ?? 0}
            run={run}
            onCancel={cancelRun}
            onDelete={deleteRun}
            onDownloadWeights={downloadWeights}
            onDownloadOnnx={(current) => downloadTrainingOnnx(current.id, current.name)}
            canManage={canManage}
        />
    );
}
