// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// 全局类型声明（对应 cvat-ui 根 index.d.ts）
// 增强 redux Dispatch 以接受 thunk action（等价 import 'redux-thunk/extend-redux'，但显式声明更可控）

import { Action, AnyAction } from 'redux';
import { ThunkAction } from 'redux-thunk';

declare module 'redux' {
    export interface Dispatch<A extends Action = AnyAction> {
        <ReturnType = any, State = any, ExtraThunkArg = any>(
            thunkAction: ThunkAction<ReturnType, State, ExtraThunkArg, A>,
        ): ReturnType;
    }
}

declare module '*.scss';
declare module '*.css';
