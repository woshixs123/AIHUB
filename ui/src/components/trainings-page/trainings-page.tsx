// AIHUB 训练页：顶栏（搜索/排序/筛选/添加）+ 卡片网格 + 详情弹窗。
// 改造前是一个 Table + 三个 Modal，见 .workbuddy/tmp/plan-trainings-ui.md。

import './styles.scss';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useHistory } from 'react-router';
import { Row, Col } from 'antd/lib/grid';
import Spin from 'antd/lib/spin';
import Modal from 'antd/lib/modal';
import Text from 'antd/lib/typography/Text';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';
import { useResourceQuery } from 'utils/hooks';
import { updateHistoryFromQuery } from 'components/resource-sorting-filtering';
import { TrainingsQuery } from 'reducers';

import EmptyListComponent from './empty-list';
import ImportModelModal from './import-model-modal';
import TopBar from './top-bar';
import TrainingDetailModal from './training-detail-modal';
import TrainingCards from './training-cards';
import { filterTrainings } from './training-list';
import { TrainingRun, isActive } from './types';

const core = getCore();

interface GpuState {
    cuda: boolean;
    device_name: string;
}

function TrainingsPage(): JSX.Element {
    const { t } = useTranslation();
    const history = useHistory();
    const [runs, setRuns] = useState<TrainingRun[]>([]);
    const [fetching, setFetching] = useState(false);
    const [query, setQuery] = useState<TrainingsQuery>({
        page: 1,
        pageSize: 12,
        id: null,
        search: null,
        filter: null,
        sort: null,
    });
    const [gpu, setGpu] = useState<GpuState>({ cuda: false, device_name: '' });
    const [detail, setDetail] = useState<{ id: number; tab: 'overview' | 'curves' | 'log' } | null>(null);
    const [importOpen, setImportOpen] = useState(false);
    const [exportingId, setExportingId] = useState<number | null>(null);

    const updatedQuery = useResourceQuery<TrainingsQuery>(query, { pageSize: 12 });
    const filtered = filterTrainings(runs, updatedQuery);
    const pageRuns = filtered.slice(
        (updatedQuery.page - 1) * updatedQuery.pageSize,
        updatedQuery.page * updatedQuery.pageSize,
    );

    const setQueryAndHistory = useCallback((next: TrainingsQuery): void => {
        setQuery(next);
        const search = updateHistoryFromQuery(next);
        if (search !== history.location.search) {
            history.push({ ...history.location, search });
        }
    }, [history]);

    const fetchRuns = useCallback(async (silent = false) => {
        if (!silent) setFetching(true);
        try {
            const res = await core.server.request('/api/trainings', {}) as {
                data?: { results?: TrainingRun[] };
            };
            setRuns(res.data?.results ?? []);
        } catch (error) {
            if (!silent) {
                message.error(t('Failed to load the training list: {{error}}', {
                    error: (error as Error).message,
                }));
            }
        } finally {
            if (!silent) setFetching(false);
        }
    }, [t]);

    const loadGpu = useCallback(async () => {
        try {
            const res = await core.server.request('/api/trainings/presets', {}) as {
                data?: { gpu?: GpuState };
            };
            setGpu(res.data?.gpu ?? { cuda: false, device_name: '' });
        } catch (error) {
            setGpu({ cuda: false, device_name: '' });
        }
    }, []);

    useEffect(() => {
        fetchRuns();
        loadGpu();
    }, [fetchRuns, loadGpu]);

    const hasActive = useMemo(() => runs.some(isActive), [runs]);

    useEffect(() => {
        if (!hasActive) return undefined;
        const timer = setInterval(() => fetchRuns(true), 3000);
        return () => clearInterval(timer);
    }, [hasActive, fetchRuns]);

    // 页码越界（删掉最后一页的最后一条）自动回第 1 页
    useEffect(() => {
        const pages = Math.ceil(filtered.length / updatedQuery.pageSize);
        if (!fetching && pages && updatedQuery.page > pages) {
            setQueryAndHistory({ ...updatedQuery, page: 1 });
        }
    }, [fetching, filtered.length, updatedQuery.page, updatedQuery.pageSize]);

    const detailRun = detail ? runs.find((run) => run.id === detail.id) ?? null : null;

    const cancelRun = useCallback(async (run: TrainingRun) => {
        try {
            await core.server.request(`/api/trainings/${run.id}/cancel`, { method: 'POST' });
            message.success(t('The training has been cancelled'));
            await fetchRuns(true);
        } catch (error) {
            message.error((error as Error).message);
        }
    }, [fetchRuns, t]);

    const deleteRun = useCallback((run: TrainingRun) => {
        Modal.confirm({
            title: t('Delete the training "{{name}}"?', { name: run.name }),
            content: t('Only the record is deleted, weights and logs on the disk are kept.'),
            okText: t('Delete'),
            okButtonProps: { danger: true },
            cancelText: t('Cancel'),
            onOk: async () => {
                await core.server.request(`/api/trainings/${run.id}`, { method: 'DELETE' });
                setDetail(null);
                await fetchRuns(true);
            },
        });
    }, [fetchRuns, t]);

    // 认证走 httpOnly cookie，直接用 <a> 触发浏览器下载即可（改造前也是这么做的）。
    // 两种产物分开写成两个字面路径：api:check 是按路径集合比对的，
    // `/weight${kind}` 这种拼出来的 URL 它解析不到，会误报「后端有前端没调用」。
    const downloadWeights = useCallback((runId: number) => {
        const anchor = document.createElement('a');
        anchor.href = `/api/trainings/${runId}/weights`;
        anchor.download = '';
        anchor.click();
    }, []);

    const downloadOnnx = useCallback((runId: number) => {
        const anchor = document.createElement('a');
        anchor.href = `/api/trainings/${runId}/onnx`;
        anchor.download = '';
        anchor.click();
    }, []);

    const exportOnnx = useCallback(async (run: TrainingRun) => {
        setExportingId(run.id);
        try {
            await core.server.request(`/api/trainings/${run.id}/export?format=onnx`, {
                method: 'POST',
            });
            message.success(t('The model has been exported to onnx'));
            downloadOnnx(run.id);
        } catch (error) {
            message.error((error as Error).message);
        } finally {
            setExportingId(null);
        }
    }, [downloadOnnx, t]);

    const openDetail = useCallback((run: TrainingRun, tab: 'overview' | 'log' = 'overview') => {
        setDetail({ id: run.id, tab });
    }, []);

    const content = filtered.length ? (
        <TrainingCards
            query={updatedQuery}
            runs={pageRuns}
            totalCount={filtered.length}
            exportingId={exportingId}
            onChangePage={(page: number, pageSize: number) => setQueryAndHistory({
                ...updatedQuery,
                page,
                pageSize,
            })}
            onOpen={(run) => openDetail(run)}
            onLog={(run) => openDetail(run, 'log')}
            onCancel={cancelRun}
            onExportOnnx={exportOnnx}
            onDownloadWeights={(run) => downloadWeights(run.id)}
            onDelete={deleteRun}
        />
    ) : <EmptyListComponent notFound={runs.length > 0} />;

    return (
        <div className='cvat-trainings-page'>
            <TopBar
                query={updatedQuery}
                onCreateTraining={() => history.push('/trainings/create')}
                onImportModel={() => setImportOpen(true)}
                onApplySearch={(search: string | null) => setQueryAndHistory({
                    ...updatedQuery,
                    search: search?.trim() || null,
                    page: 1,
                })}
                onApplyFilter={(filter: string | null) => setQueryAndHistory({
                    ...updatedQuery,
                    filter,
                    page: 1,
                })}
                onApplySorting={(sorting: string | null) => setQueryAndHistory({
                    ...updatedQuery,
                    sort: sorting,
                    page: 1,
                })}
            />
            <Row justify='center' align='middle' className='cvat-trainings-gpu-hint'>
                <Col {...{ md: 22, lg: 19, xl: 16, xxl: 14 }}>
                    <Text type={gpu.cuda ? 'secondary' : 'danger'}>
                        {gpu.cuda
                            ? t('GPU: {{name}}', { name: gpu.device_name })
                            : t('No available CUDA detected, training is unavailable '
                                + '(this platform does not provide CPU training)')}
                    </Text>
                </Col>
            </Row>
            { fetching && !runs.length ? (
                <div className='cvat-empty-trainings-list'>
                    <Spin size='large' className='cvat-spinner' />
                </div>
            ) : content }

            <TrainingDetailModal
                run={detailRun}
                initialTab={detail?.tab}
                exporting={!!detail && exportingId === detail.id}
                onClose={() => setDetail(null)}
                onCancel={cancelRun}
                onDelete={deleteRun}
                onExportOnnx={exportOnnx}
                onDownloadWeights={(run) => downloadWeights(run.id)}
            />
            <ImportModelModal open={importOpen} onClose={() => setImportOpen(false)} />
        </div>
    );
}

export default TrainingsPage;
