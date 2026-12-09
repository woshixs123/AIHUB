// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import Spin from 'antd/lib/spin';
import React, { useEffect } from 'react';
import { useDispatch } from 'react-redux';
import { useHistory } from 'react-router';

import { saveLogsAsync } from 'actions/annotation-actions';
import { logoutAsync } from 'actions/auth-actions';

function LogoutComponent(): JSX.Element {
    const dispatch = useDispatch();
    const history = useHistory();

    useEffect(() => {
        (async () => {
            try {
                await dispatch(saveLogsAsync());
            } catch {
                // 保存操作日志失败不能阻断登出：否则用户点了「退出登录」会停在原地，
                // 而且 redux 里还是登录态（token 已删、界面却没变）。
            }
            await dispatch(logoutAsync());
            // 用 replace 而不是上游的 goBack()：登出后历史里的上一页已经没有权限，
            // 退回去只会被路由守卫再踢一次，还会把 /auth/logout 留在历史栈里。
            history.replace('/auth/login');
        })();
    }, []);

    return (
        <div className='cvat-logout-page cvat-spinner-container'>
            <Spin className='cvat-spinner' />
        </div>
    );
}

export default React.memo(LogoutComponent);
