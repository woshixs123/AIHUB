import React from 'react';
import { useHistory } from 'react-router';

export function useResourceCard(url: string, select: (event: React.MouseEvent) => boolean, disabled = false) {
    const history = useHistory();
    const activate = (event: React.MouseEvent): void => {
        const target = event.target as Element;
        if (disabled || event.defaultPrevented || !event.currentTarget.contains(target) ||
            target.closest('button,a,input,textarea,select,label,[role="button"],.ant-select,.cvat-job-item-issues-summary-icon,.cvat-actions-menu-button') ||
            window.getSelection()?.toString()) return;
        if (event.button === 1) {
            event.preventDefault();
            window.open(url, '_blank', 'noopener,noreferrer');
        } else if (event.button === 0 && !select(event)) {
            history.push(url, { returnTo: history.location.pathname + history.location.search });
        }
    };
    return { onClick: activate, onAuxClick: activate };
}
