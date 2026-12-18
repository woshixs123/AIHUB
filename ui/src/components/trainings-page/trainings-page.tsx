// AIHUB 训练页：顶栏（搜索/排序/筛选/添加）+ 卡片网格 + 详情弹窗。
// 改造前是一个 Table + 三个 Modal，见 .workbuddy/tmp/plan-trainings-ui.md。

import './styles.scss';
import { subscribe } from '../../live';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import { useTranslation } from 'react-i18next';
import { useHistory } from 'react-router';
import { Row, Col } from 'antd/lib/grid';
import Spin from 'antd/lib/spin';
import Modal from 'antd/lib/modal';
import Alert from 'antd/lib/alert';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';
import { useResourceQuery } from 'utils/hooks';
import { updateHistoryFromQuery } from 'components/resource-sorting-filtering';
import { CombinedState, TrainingsQuery } from 'reducers';

import EmptyListComponent from './empty-list';
import TopBar from './top-bar';
import TrainingDetailModal from './training-detail-modal';
import TrainingCards from './training-cards';
import { TrainingRun } from './types';

const core = getCore();

interface QueueInfo {
    waiting: number;
    running: { id: number; name: string; project: string; owner: string; created_at: string } | null;
}

interface GpuState {
    cuda: boolean;
    device_name: string;
}

function TrainingsPage(): JSX.Element {
    const { t } = useTranslation();
    const history = useHistory();
    // 训练页对所有人可见（列表/详情/下载都按项目可见性走，规则没变）；
    // 只有「创建」和「停止/删除别人的训练」需要管理员或本人，见下面的 canManageRun。
    const user = useSelector((state: CombinedState) => state.auth.user);
    const isAdmin = !!user?.isStaff;
    const [runs, setRuns] = useState<TrainingRun[]>([]);
    const [queue, setQueue] = useState<QueueInfo>({ waiting: 0, running: null });
    const [count, setCount] = useState(0);
    const [fetching, setFetching] = useState(true);
    const [query, setQuery] = useState<TrainingsQuery>({
        page: 1,
        pageSize: 10,
        id: null,
        search: null,
        filter: null,
        sort: null,
    });
    // null = 还没探测完。加载中不渲染任何 GPU 文案，避免首屏闪一下红告警。
    const [gpu, setGpu] = useState<GpuState | null>(null);
    const [detail, setDetail] = useState<{ id: number; tab: 'overview' | 'curves' | 'log' } | null>(null);
    const [exportingId, setExportingId] = useState<number | null>(null);

    // 分页/搜索/过滤/排序都交给服务端（GET /api/trainings 走 list_query 契约），
    // 前端只保留当前页与总数，不再全量拉取后在内存里 filter/slice。
    const updatedQuery = useResourceQuery<TrainingsQuery>(query, { pageSize: 10 });
    const queryKey = JSON.stringify(updatedQuery);
    const queryRef = useRef<TrainingsQuery>(updatedQuery);
    queryRef.current = updatedQuery;

    const setQueryAndHistory = useCallback((next: TrainingsQuery): void => {
        setQuery(next);
        const search = updateHistoryFromQuery(next);
        if (search !== history.location.search) {
            history.push({ ...history.location, search });
        }
    }, [history]);

    const requestVersion = useRef(0);
    // A list request may finish after a newer progress or terminal event.
    const duringFetch = useRef(new Map<number, TrainingRun>());
    const fetchRuns = useCallback(async (params: TrainingsQuery, silent = false) => {
        const version = ++requestVersion.current;
        duringFetch.current.clear();
        if (!silent) setFetching(true);
        const searchParams = new URLSearchParams();
        searchParams.set('page', String(params.page));
        searchParams.set('page_size', String(params.pageSize));
        if (params.search) searchParams.set('search', params.search);
        if (params.filter) searchParams.set('filter', params.filter);
        if (params.sort) searchParams.set('sort', params.sort);
        try {
            const res = await core.server.request(
                `/api/trainings?${searchParams.toString()}`,
                {},
            ) as {
                data?: { results?: TrainingRun[]; count?: number; queue?: QueueInfo };
            };
            if (version !== requestVersion.current) return;
            setRuns((res.data?.results ?? []).map((row) => {
                const update = duringFetch.current.get(row.id);
                return update ? { ...row, ...update, owner: row.owner, project_name: row.project_name } : row;
            }));
            setCount(res.data?.count ?? 0);
            if (res.data?.queue) setQueue(res.data.queue);
        } catch (error) {
            if (!silent) {
                message.error(t('Failed to load the training list: {{error}}', {
                    error: (error as Error).message,
                }));
            }
        } finally {
            if (version === requestVersion.current) setFetching(false);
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
        loadGpu();
    }, [loadGpu]);

    // Subscribe first so the initial page covers all commits before the snapshot.
    // A slow or unavailable stream must not block the first render.
    const started = useRef(false);
    useEffect(() => {
        if (started.current) fetchRuns(queryRef.current);
    }, [queryKey, fetchRuns]);

    // 判定口径与后端 _require_run_owner 一致：发起人本人或管理员。
    // 看不到「干预」的人仍然能看详情、看日志、下权重（那是可见性管的）。
    const canManageRun = useCallback((run: TrainingRun): boolean => (
        isAdmin || (run.owner_id != null && run.owner_id === user?.id)
    ), [isAdmin, user?.id]);

    const onCreateTraining = useCallback((): void => {
        if (!isAdmin) {
            // 后端 POST /api/trainings 同样会 403（auth.admin_required），
            // 这里先拦一道，省得用户填完一整页再被打回。
            message.error(t('Administrator permission is required.'));
            return;
        }
        history.push('/trainings/create');
    }, [isAdmin, history, t]);

    useEffect(() => {
        let timer: number | undefined;
        const start = (): void => {
            if (!started.current && !document.hidden) {
                started.current = true;
                fetchRuns(queryRef.current);
            }
        };
        const deadline = window.setTimeout(start, 1000);
        const versions = new Map<number, string>();
        const refresh = (): void => {
            if (timer !== undefined) return;
            timer = window.setTimeout(() => {
                timer = undefined;
                if (!started.current) start();
                else if (!document.hidden) fetchRuns(queryRef.current, true);
            }, 150);
        };
        const unsubscribe = subscribe<{
            kind: string; run?: TrainingRun; version: string;
        }>('/api/stream/trainings', user?.id, ({ kind, run, version }) => {
            if (kind === 'snapshot') {
                versions.clear();
                window.clearTimeout(deadline);
                if (started.current) refresh();
                else start();
                return;
            }
            if (kind === 'revoked') {
                window.clearTimeout(deadline);
                requestVersion.current += 1;
                window.clearTimeout(timer);
                setFetching(false);
                setDetail(null);
                setQueue({ waiting: 0, running: null });
                setRuns([]);
                setCount(0);
                return;
            }
            if (kind === 'deleted' || kind === 'created') {
                refresh();
                return;
            }
            if (!run || (versions.get(run.id) || '') > version) return;
            versions.set(run.id, version);
            duringFetch.current.set(run.id, run);
            setRuns((current) => current.map((r) => (r.id === run.id ?
                { ...r, ...run, owner: r.owner, project_name: r.project_name } : r)));
            if (kind !== 'progress' || run.phase === 'preparing') refresh();
        }, refresh);
        return () => {
            unsubscribe();
            window.clearTimeout(deadline);
            window.clearTimeout(timer);
        };
    }, [fetchRuns, user?.id]);

    // 页码越界（删掉最后一页的最后一条）自动回第 1 页
    useEffect(() => {
        const pages = Math.ceil(count / updatedQuery.pageSize);
        if (!fetching && pages && updatedQuery.page > pages) {
            setQueryAndHistory({ ...updatedQuery, page: 1 });
        }
    }, [fetching, count, updatedQuery.page, updatedQuery.pageSize]);

    const detailRun = detail ? runs.find((run) => run.id === detail.id) ?? null : null;

    const cancelRun = useCallback(async (run: TrainingRun) => {
        try {
            await core.server.request(`/api/trainings/${run.id}/cancel`, { method: 'POST' });
            message.success(t('The training has been cancelled'));
            await fetchRuns(queryRef.current, true);
        } catch (error) {
            message.error((error as Error).message);
        }
    }, [fetchRuns, t]);

    const deleteRun = useCallback((run: TrainingRun) => {
        Modal.confirm({
            title: t('Delete the training "{{name}}"?', { name: run.name }),
            // 与后端实际行为一致：trainings.py 的 delete_training 先删行再 rm -rf run_<id>/，
            // 权重（best.pt）、日志、曲线 csv 都在那个目录里，一起没了。
            content: t('The record, the weights and the logs of this training will be deleted as well. This cannot be undone.'),
            okText: t('Delete'),
            okButtonProps: { danger: true },
            cancelText: t('Cancel'),
            onOk: async () => {
                await core.server.request(`/api/trainings/${run.id}`, { method: 'DELETE' });
                setDetail(null);
                await fetchRuns(queryRef.current, true);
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

    const content = count ? (
        <TrainingCards
            query={updatedQuery}
            runs={runs}
            totalCount={count}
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
            canManageRun={canManageRun}
        />
    ) : (
        <EmptyListComponent
            notFound={Boolean(updatedQuery.search || updatedQuery.filter || updatedQuery.id)}
        />
    );

    return (
        <div className='cvat-trainings-page'>
            <TopBar
                query={updatedQuery}
                disabled={false}
                onCreateTraining={onCreateTraining}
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
            {(queue.running || queue.waiting > 0) && (
                <Row justify='center' style={{ marginBottom: 12 }}>
                    <Col {...{ md: 22, lg: 19, xl: 16, xxl: 14 }}>
                        <Alert type='info' showIcon message={[
                            queue.running && t('Running #{{id}} · {{name}} · {{project}} · {{owner}}', queue.running),
                            t('Waiting in queue: {{count}}', { count: queue.waiting }),
                        ].filter(Boolean).join('  |  ')}
                        />
                    </Col>
                </Row>
            )}
            {gpu && !gpu.cuda && (
                <Row justify='center' align='middle' className='cvat-trainings-gpu-hint'>
                    <Col {...{ md: 22, lg: 19, xl: 16, xxl: 14 }}>
                        <Alert
                            type='error'
                            showIcon
                            message={t('GPU unavailable. Submitted jobs will wait in the queue.')}
                        />
                    </Col>
                </Row>
            )}
            { fetching && !runs.length ? (
                <div className='cvat-empty-trainings-list'>
                    <Spin delay={150} size='large' className='cvat-spinner' />
                </div>
            ) : content }

            <TrainingDetailModal
                userId={user?.id}
                run={detailRun}
                initialTab={detail?.tab}
                exporting={!!detail && exportingId === detail.id}
                onClose={() => setDetail(null)}
                onCancel={cancelRun}
                onDelete={deleteRun}
                onExportOnnx={exportOnnx}
                onDownloadWeights={(run) => downloadWeights(run.id)}
                canManage={detailRun ? canManageRun(detailRun) : false}
            />
        </div>
    );
}

export default TrainingsPage;
