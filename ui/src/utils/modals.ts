// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import Modal from 'antd/lib/modal';

import { Organization, Project, Task } from 'cvat-core-wrapper';
import { t, markKey } from 'i18n';

export function confirmTransferModal(
    instances: Project[] | Task[],
    activeWorkspace: Organization | null,
    dstWorkspace: Organization | null,
    onOk: () => void,
): void {
    const first = instances[0];
    if (!first) {
        return;
    }

    // t(typeKey) 的实参非字面量，markKey 让门禁校验得到这两个 key
    const typeKey = first instanceof Task ? markKey('task') : markKey('project');
    const movingItems = instances.length > 1 ?
        t('{{count}} {{type}}s', { count: instances.length, type: t(typeKey) }) :
        t('the {{type}} #{{id}}', { type: t(typeKey), id: first.id });
    const destination = dstWorkspace ? t('organization {{slug}}', { slug: dstWorkspace.slug }) : t('personal workspace');
    let details = t('You are going to move {{items}} to the {{destination}}.', { items: movingItems, destination });
    if (activeWorkspace) {
        details += ` ${t('Organization members will lose access to {{resources}}.', {
            resources: instances.length > 1 ? t('these resources') : t('this resource'),
        })}`;
    }

    Modal.confirm({
        title: t('Data transfer between workspaces'),
        content: `${details} ${t('Would you like to proceed?')}`,
        className: 'cvat-modal-confirm-project-transfer-between-workspaces',
        onOk,
        okButtonProps: {
            type: 'primary',
            danger: true,
        },
        okText: t('Continue'),
    });
}
