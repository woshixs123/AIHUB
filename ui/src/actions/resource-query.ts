import { CombinedState } from 'reducers';

const pending = new Map<string, Promise<unknown>>();
let sequence = 0;

export function requestID(): number {
    sequence = Math.max(Date.now(), sequence + 1);
    return sequence;
}

// Limit sharing to concurrent requests in the same signed-in session.
export function readResource<T>(state: CombinedState, resource: string, query: object, load: () => Promise<T>): Promise<T> {
    const key = JSON.stringify([state.auth.user?.id, resource,
        Object.entries(query).sort(([a], [b]) => a.localeCompare(b))]);
    const request = pending.get(key);
    if (request) return request as Promise<T>;
    const next = load().finally(() => pending.delete(key));
    pending.set(key, next);
    return next;
}
