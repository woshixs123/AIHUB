import React from 'react';
import notification from 'antd/lib/notification';
import { useTranslation } from 'react-i18next';
import { subscribe } from '../../live';
import { getCore } from 'cvat-core-wrapper';
import type { TrainingRun } from './types';

type Active = { id: number; copy_warning?: boolean };
type Snapshot = { active?: Active };
const seen = new Set<string>();

export default function CopyWarning({ uid }: { uid: number }): null {
    const { t } = useTranslation();
    React.useEffect(() => {
        let disposed = false;
        function warn(run?: Active): void {
            if (disposed || !run?.copy_warning) return;
            const key = 'aihub:copy-warning:' + uid + ':' + run.id;
            if (seen.has(key)) return;
            seen.add(key);
            try {
                if (localStorage.getItem(key)) return;
                localStorage.setItem(key, '1');
            } catch { /* Private browsing still keeps in-memory deduplication. */ }
            notification.warning({
                key, placement: 'topRight',
                message: t('Copying training images'),
                description: t('Hard links are unavailable. Copying may use additional disk space. Temporary files will be removed after training.'),
            });
        }
        const reconcile = (): void => {
            getCore().server.request('/api/trainings/active', {}).then((value: Snapshot) => warn(value.active))
                .catch(() => {});
        };
        const stop = subscribe<{kind: string; snapshot?: Snapshot; run?: TrainingRun}>(
            '/api/stream/trainings', uid, ({ snapshot, run, kind }) => {
                if (kind === 'resync') reconcile();
                warn(snapshot?.active);
                if (run) warn({ id: run.id, copy_warning: run.config?.copy_warning });
            }, reconcile, 5000,
        );
        return () => { disposed = true; stop(); };
    }, [uid, t]);
    return null;
}
