import { useEffect, useState } from 'react';
import { useSelector } from 'react-redux';
import { CombinedState } from 'reducers';
import { subscribe } from './live';

// Share one training stream across the task cards and detector dialog.
export type YoloAvailability = boolean | 'loading' | 'error';
const listeners = new Set<(value: YoloAvailability) => void>();
let available: YoloAvailability = 'loading';
let stop: (() => void) | undefined;
let owner: number | undefined;

function watch(uid: number): () => void {
    let sequence = 0;
    let disposed = false;
    let retry: number | undefined;
    function publish(next: YoloAvailability): void {
        window.clearTimeout(retry);
        available = next;
        listeners.forEach((listener) => listener(next));
    }
    async function refresh(): Promise<void> {
        if (disposed) return;
        window.clearTimeout(retry);
        const ticket = ++sequence;
        try {
            const response = await fetch('/api/lambda/availability');
            if (!response.ok) throw new Error(response.statusText);
            const state = await response.json();
            if (typeof state.available !== 'boolean') throw new Error('Invalid availability');
            if (!disposed && ticket === sequence) publish(state.available);
        } catch {
            if (!disposed && ticket === sequence) {
                publish('error');
                retry = window.setTimeout(refresh, 5000);
            }
        }
    }
    const close = subscribe<{ kind: string; availability?: { available: boolean } }>(
        '/api/stream/trainings', uid, ({ kind, availability }) => {
            if (kind === 'snapshot') refresh();
            if (kind === 'yolo' && typeof availability?.available === 'boolean') {
                sequence++;
                publish(availability.available);
            }
            if (kind === 'revoked') {
                disposed = true;
                sequence++;
                publish('error');
            }
        }, refresh, 5000,
    );
    refresh();
    window.addEventListener('focus', refresh);
    return () => {
        disposed = true;
        window.clearTimeout(retry);
        close();
        window.removeEventListener('focus', refresh);
    };
}

export default function useYoloAvailability(): YoloAvailability {
    const uid = useSelector((state: CombinedState) => state.auth.user?.id);
    const [ready, setReady] = useState<YoloAvailability>(uid === owner && stop ? available : 'loading');
    useEffect(() => {
        if (!uid) return undefined;
        if (!stop || uid !== owner) {
            stop?.();
            owner = uid;
            available = 'loading';
            stop = watch(uid);
        }
        setReady(available);
        listeners.add(setReady);
        return () => {
            listeners.delete(setReady);
            if (!listeners.size) {
                stop?.();
                stop = undefined;
            }
        };
    }, [uid]);
    return ready;
}
