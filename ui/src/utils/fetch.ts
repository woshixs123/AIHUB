// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { getCore, Task } from 'cvat-core-wrapper';
import i18n from 'i18n';

const core = getCore();

export async function fetchTask(id: number): Promise<Task> {
    let taskInstance = null;
    try {
        [taskInstance] = await core.tasks.get({ id });
    } catch (error: unknown) {
        throw new Error(i18n.t('The task was not found on the server'));
    }
    return taskInstance;
}
