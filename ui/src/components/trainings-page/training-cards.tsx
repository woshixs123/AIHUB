// 训练卡片网格 + 分页。结构照 models-page/deployed-models-list.tsx。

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
    exportingId: number | null;
}

export default function TrainingListComponent(props: Readonly<Props>): JSX.Element {
    const {
        query, runs, totalCount, onChangePage, exportingId, ...handlers
    } = props;
    const { page, pageSize } = query;

    const groups = runs.reduce<TrainingRun[][]>((acc, run, index) => {
        if (index && index % 4) {
            acc[acc.length - 1].push(run);
        } else {
            acc.push([run]);
        }
        return acc;
    }, []);

    return (
        <>
            <Row justify='center' align='top' className='cvat-resource-list-wrapper'>
                <Col {...dimensions} className='cvat-trainings-list'>
                    {groups.map((group) => (
                        <Row key={group[0].id} className='cvat-trainings-list-row'>
                            {group.map((run) => (
                                <Col span={6} key={run.id}>
                                    <TrainingItem
                                        run={run}
                                        exporting={exportingId === run.id}
                                        {...handlers}
                                    />
                                </Col>
                            ))}
                        </Row>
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
                    pageSizeOptions={[12, 24, 48, 96]}
                    showQuickJumper
                    showSizeChanger
                />
            </Row>
        </>
    );
}
