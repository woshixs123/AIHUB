// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import React, { useCallback, useEffect, useState } from 'react';
import { useHistory } from 'react-router';
import { useDispatch, useSelector } from 'react-redux';
import { shallowEqual } from 'utils/redux';
import { getModelsAsync } from 'actions/models-actions';
import { updateHistoryFromQuery } from 'components/resource-sorting-filtering';
import Spin from 'antd/lib/spin';

import { CombinedState, ModelsQuery, SelectedResourceType } from 'reducers';
import { useResourceQuery } from 'utils/hooks';
import { selectionActions } from 'actions/selection-actions';
import { MLModel } from 'cvat-core-wrapper';
import DeployedModelsList from './deployed-models-list';
import ImportModelModal from './import-model-modal';
import EmptyListComponent from './empty-list';
import TopBar from './top-bar';
import { filterModels } from './model-list';

function ModelsPageComponent(): JSX.Element {
    const history = useHistory();
    const dispatch = useDispatch();
    const {
        fetching,
        query,
        bulkFetching,
        interactors,
        detectors,
        trackers,
        reid,
        selectedCount,
    } = useSelector((state: CombinedState) => ({
        fetching: state.models.fetching,
        query: state.models.query,
        bulkFetching: state.bulkActions.fetching,
        interactors: state.models.interactors,
        detectors: state.models.detectors,
        trackers: state.models.trackers,
        reid: state.models.reid,
        selectedCount: state.models.selected.length,
    }), shallowEqual);

    const updatedQuery = useResourceQuery<ModelsQuery>(query, { pageSize: 12 });
    // 「导入模型」弹窗的开关（上传 .onnx / .pt，见 import-model-modal.tsx）
    const [isMounted, setIsMounted] = useState(false);
    const [importOpen, setImportOpen] = useState(false);

    // 与上游一致：数据一次取全，搜索/筛选/排序都在浏览器端算（见 model-list.ts）。
    // 原来的 setUpModelsList 只把内置模型排到前面、完全不看 query，所以禁用了整排控件。
    const allModels = [...interactors, ...detectors, ...trackers, ...reid];
    const filteredModels = filterModels(allModels, updatedQuery);
    const models = filteredModels.slice(
        (updatedQuery.page - 1) * updatedQuery.pageSize,
        updatedQuery.page * updatedQuery.pageSize,
    );

    const setQuery = useCallback((nextQuery: ModelsQuery): void => {
        const search = updateHistoryFromQuery(nextQuery);
        if (search !== history.location.search) {
            history.push({ ...history.location, search });
        }
    }, [history]);

    useEffect(() => {
        dispatch(getModelsAsync());
        setIsMounted(true);
    }, []);

    useEffect(() => {
        const pages = Math.ceil(filteredModels.length / updatedQuery.pageSize);
        if (isMounted && !fetching && pages && updatedQuery.page > pages) {
            setQuery({ ...updatedQuery, page: 1 });
        }
    }, [isMounted, fetching, filteredModels.length, updatedQuery.page, updatedQuery.pageSize]);

    const onSelectAll = useCallback(() => {
        dispatch(selectionActions.selectResources(
            models.filter((model: MLModel) => model.isSelectable).map((model: MLModel) => model.id),
            SelectedResourceType.MODELS,
        ));
    }, [models]);

    const content = filteredModels.length ? (
        <DeployedModelsList
            query={updatedQuery}
            models={models}
            totalCount={filteredModels.length}
            onChangePage={(page: number, pageSize: number) => setQuery({
                ...updatedQuery,
                page,
                pageSize,
            })}
        />
    ) : <EmptyListComponent notFound={allModels.length > 0} />;

    return (
        <div className='cvat-models-page'>
            <TopBar
                query={updatedQuery}
                selectedCount={selectedCount}
                onSelectAll={onSelectAll}
                onApplySearch={(search: string | null) => {
                    setQuery({
                        ...updatedQuery,
                        search: search?.trim() || null,
                        page: 1,
                    });
                }}
                onApplyFilter={(filter: string | null) => {
                    setQuery({
                        ...updatedQuery,
                        filter,
                        page: 1,
                    });
                }}
                onApplySorting={(sorting: string | null) => {
                    setQuery({
                        ...updatedQuery,
                        sort: sorting,
                        page: 1,
                    });
                }}
                onImportModel={() => setImportOpen(true)}
            />
            { !isMounted || (fetching && !bulkFetching) ? (
                <div className='cvat-empty-models-list'>
                    <Spin delay={150} size='large' className='cvat-spinner' />
                </div>
            ) : content }

            {/* 弹窗必须挂在这里：上一版只 import 了组件、没渲染，点「导入模型」时
                state 变了但页面上什么都没有，看起来就是「点了没反应」。 */}
            <ImportModelModal
                open={importOpen}
                onClose={(result) => {
                    setImportOpen(false);
                    if (result === 'imported') {
                        dispatch(getModelsAsync());
                    }
                }}
            />
        </div>
    );
}

export default React.memo(ModelsPageComponent);
