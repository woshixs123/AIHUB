// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import thunk from 'redux-thunk';
import {
    createStore, applyMiddleware, Store, Reducer,
} from 'redux';
import { createLogger } from 'redux-logger';
import { composeWithDevTools } from 'redux-devtools-extension';
import { isDev } from 'utils/environment';
import createRootReducer from 'reducers/root-reducer';
import { CombinedState } from 'reducers';

const logger = createLogger({
    predicate: isDev,
    collapsed: true,
});

const middlewares = [thunk, logger];

let store: Store | null = null;

export default function createCVATStore(rootReducerCreator: () => Reducer): void {
    let appliedMiddlewares = applyMiddleware(...middlewares);

    if (!store) {
        if (isDev()) {
            // 原生 ESM 下没有 require，改为静态导入（redux-devtools-extension 由 Vite 预构建）
            appliedMiddlewares = composeWithDevTools(appliedMiddlewares);
        }

        store = createStore(rootReducerCreator(), appliedMiddlewares);
        store.subscribe(() => {
            const state = (store as Store).getState() as CombinedState;
            for (const plugin of Object.values(state.plugins.current)) {
                const { globalStateDidUpdate } = plugin;
                if (globalStateDidUpdate) {
                    globalStateDidUpdate(state);
                }
            }
        });
    }
}

export function getCVATStore(): Store<CombinedState> {
    if (!store) {
        createCVATStore(createRootReducer);
    }
    return store as Store<CombinedState>;
}
