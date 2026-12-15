// 训练列表：竖排横条卡片 + 分页。结构照 requests-page/requests-list.tsx。
//
// 从四列网格改成单列横条的原因见 training-item.tsx 顶部注释：训练这条数据
// 天生是「一行任务 + 一条进度」，横条比竖卡清楚，动作也能收进「...」里。

import React from 'react';
import { Row, Col } from 'antd/lib/grid';
import Pagination from 'antd/lib/pagination';
import dimensions from 'utils/dimensions';
import { TrainingsQuery } from 'reducers';
import TrainingItem from './training-item';
import { TrainingRun } from './types';

interface Props {
    query: TrainingsQuery;
    runs: TrainingRun[];
    totalCount: number;
    onChangePage: (page: number, pageSize: number) => void;
    onOpen: (run: TrainingRun) => void;
    onLog: (run: TrainingRun) => void;
    onCancel: (run: TrainingRun) => void;
    onExportOnnx: (run: TrainingRun) => void;
    onDownloadWeights: (run: TrainingRun) => void;
    onDelete: (run: TrainingRun) => void;
    // 能否停止 / 删除这一条：发起人本人或管理员（见 trainings-page.tsx 的 canManageRun）
    canManageRun: (run: TrainingRun) => boolean;
    exportingId: number | null;
}

export default function TrainingListComponent(props: Readonly<Props>): JSX.Element {
    const {
        query, runs, totalCount, onChangePage, exportingId, canManageRun, ...handlers
    } = props;
    const { page, pageSize } = query;

    return (
        <>
            <Row justify='center' align='top' className='cvat-resource-list-wrapper'>
                <Col {...dimensions} className='cvat-trainings-list'>
                    {runs.map((run) => (
                        <TrainingItem
                            key={run.id}
                            run={run}
                            exporting={exportingId === run.id}
                            canManage={canManageRun(run)}
                            {...handlers}
                        />
                    ))}
                </Col>
            </Row>
            <Row justify='center' align='middle' className='cvat-resource-pagination-wrapper'>
                <Pagination
                    className='cvat-trainings-pagination'
                    onChange={onChangePage}
                    total={totalCount}
                    current={page}
                    pageSize={pageSize}
                    pageSizeOptions={[10, 20, 50, 100]}
                    showQuickJumper
                    showSizeChanger
                />
            </Row>
        </>
    );
}

