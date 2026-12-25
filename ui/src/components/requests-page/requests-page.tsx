// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import './styles.scss';
import { useSelector, useDispatch } from 'react-redux';
import React, { useEffect } from 'react';
import { CombinedState, RequestsQuery } from 'reducers';
import { useHistory } from 'react-router';

import { RQStatus } from 'cvat-core-wrapper';
import { getRequestsAsync } from 'actions/requests-async-actions';
import Spin from 'antd/lib/spin';

import { updateHistoryFromQuery } from 'components/resource-sorting-filtering';
import { useResourceQuery } from 'utils/hooks';
import EmptyListComponent from './empty-list';
import RequestsList from './requests-list';

export default function RequestsPageComponent(): JSX.Element {
    const history = useHistory();
    const { fetching, query, total: count } = useSelector((state: CombinedState) => state.requests);

    const dispatch = useDispatch();
    const running = useSelector((state: CombinedState) => Object.values(state.requests.requests)
        .some((item) => item.operation.type === 'autoannotate' &&
            [RQStatus.QUEUED, RQStatus.STARTED].includes(item.status)));
    useEffect(() => {
        if (!running) return undefined;
        const timer = window.setInterval(() => dispatch(getRequestsAsync({}, true)), 1500);
        return () => window.clearInterval(timer);
    }, [running]);
    const updatedQuery = useResourceQuery<RequestsQuery>(query);

    useEffect(() => {
        dispatch(getRequestsAsync(updatedQuery));
    }, [updatedQuery.page, updatedQuery.pageSize]);

    useEffect(() => {
        history.replace({
            search: updateHistoryFromQuery(query),
        });
    }, [query]);

    const pageOutOfBounds = updatedQuery.page ? updatedQuery.page > Math.ceil(count / query.pageSize) : false;
    const content = (count && !pageOutOfBounds) ? (
        <RequestsList query={updatedQuery} count={count} />
    ) : <EmptyListComponent />;

    return (
        <div className='cvat-requests-page'>
            { fetching ? (
                <div>
                    <Spin delay={150} size='large' className='cvat-spinner' />
                </div>
            ) : content }
        </div>
    );
}
