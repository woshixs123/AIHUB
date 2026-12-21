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

    const mergeUpdate = useCallback((update: TrainingRun) => {
        setRun((previous) => previous?.id === update.id ? {
            ...update, owner: previous.owner, project_name: previous.project_name,
        } : previous);
    }, []);

    useEffect(() => {
        setLoading(true);
        setNotFound(false);
        setRun(null);
        // Read once after the stream is subscribed, with a fallback if SSE is unavailable.
        let started = false;
        const refresh = (): void => {
            if (document.hidden) return;
            void loadRun(started);
            started = true;
        };
        const deadline = window.setTimeout(refresh, 500);
        const unsubscribe = subscribe<{
            kind: string;
            id?: number;
            run?: TrainingRun;
        }>('/api/stream/trainings', user?.id ?? 0, (event) => {
            if (document.hidden) return;
            if (event.kind === 'snapshot') {
                window.clearTimeout(deadline);
                refresh();
            } else if (event.kind === 'revoked' || (event.kind === 'deleted' && event.id === id)) {
                window.clearTimeout(deadline);
                requestVersion.current += 1;
                setLoading(false);
                setRun(null);
                setNotFound(true);
            } else if (event.run?.id === id) {
                mergeUpdate(event.run);
            }
        }, refresh);
        return () => {
            window.clearTimeout(deadline);
            requestVersion.current += 1;
            unsubscribe();
        };
    }, [id, loadRun, mergeUpdate, user?.id]);

    const cancelRun = useCallback(async (current: TrainingRun) => {
        try {
            const response = await core.server.request(`/api/trainings/${current.id}/cancel`, {
                method: 'POST',
            }) as { data?: TrainingRun };
            if (response.data) mergeUpdate(response.data);
            message.success(t('The training has been cancelled'));
        } catch (error) {
            message.error((error as Error).message);
        }
    }, [mergeUpdate, t]);

    const renameRun = useCallback(async (value: string) => {
        const name = value.trim();
        if (!run || name === run.name) return;
        if (!name) {
            notification.error({ message: t('Training name cannot be empty') });
            return;
        }
        try {
            const response = await core.server.request(`/api/trainings/${run.id}`, {
                method: 'PATCH', data: { name },
            }) as { data: { name: string } };
            setRun((current) => current?.id === run.id ? { ...current, name: response.data.name } : current);
        } catch (error) {
            notification.error({ message: t('Could not rename the training'), description: (error as Error).message });
        }
    }, [run, t]);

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
            key={run.id}
            userId={user?.id ?? 0}
            onRename={renameRun}
            run={run}
            onAssigned={(runId, assignee) => setRun((current) => (
                current?.id === runId ? { ...current, assignee } : current
            ))}
            onCancel={cancelRun}
            onDelete={deleteRun}
            onDownloadWeights={downloadWeights}
            onDownloadOnnx={(current) => downloadTrainingOnnx(current.id, current.name)}
            canManage={canManage}
        />
    );
}
