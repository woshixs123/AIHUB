// EventSource authenticates using the same-origin HttpOnly cookie.
interface EventData { kind: string; user_id?: number }
interface Packet<T> { value: T; id: string; joined?: boolean; error?: boolean }

export function subscribe<T extends EventData>(
    url: string, uid: number, handle: (event: T) => void, reconcile: () => void, fallbackMs = 30000,
): () => void {
    let failures = 0;
    let retry: number;
    let fallback: number | undefined;
    let close = (): void => {};
    let disposed = false;
    let ended = false;
    let shared = typeof SharedWorker !== 'undefined';
    let generation = 0;
    let connected = false;

    function stop(): void {
        generation += 1;
        close();
        window.clearTimeout(retry);
        window.clearInterval(fallback);
        fallback = undefined;
    }

    function connect(): void {
        if (disposed || ended || document.hidden) return;
        const ticket = ++generation;
        let previous = '';
        let ready = false;
        function fail(): void {
            if (ticket !== generation) return;
            generation += 1;
            close();
            failures += 1;
            if (failures >= (fallbackMs === 30000 ? 3 : 1) && fallback === undefined) {
                reconcile();
                fallback = window.setInterval(reconcile, fallbackMs);
            }
            retry = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** Math.min(5, failures - 1)) + Math.random() * 500);
        }
        function receive({ value, id, joined, error }: Packet<T>): void {
            if (ticket !== generation) return;
            if (error || value.kind === 'retry') { fail(); return; }
            if (value.kind === 'snapshot') {
                if (uid && value.user_id !== uid) {
                    ended = true;
                    stop();
                    handle({ kind: 'revoked' } as T);
                    return;
                }
                failures = 0;
                window.clearInterval(fallback);
                fallback = undefined;
                ready = true;
                // The training page reconciles its paginated list on every snapshot.
                if ((connected || joined) && url.endsWith('/logs/stream')) reconcile();
                connected = true;
                previous = joined ? '' : id;
                handle(value);
                return;
            }
            if (!ready) { fail(); return; }
            const [prefix, seq] = previous.split('-');
            if (value.kind === 'resync' || (previous && id !== prefix + '-' + (Number(seq) + 1))) {
                reconcile();
            }
            previous = id;
            handle(value);
            if (value.kind === 'end' || value.kind === 'revoked' ||
                (value.kind === 'deleted' && url.endsWith('/logs/stream'))) {
                ended = true;
                stop();
            }
        }
        if (shared) {
            try {
                const worker = new SharedWorker(new URL('./stream-worker.ts', import.meta.url), /* @vite-ignore */ 'aihub:' + uid + ':' + url);
                const { port } = worker;
                port.onmessage = (message) => receive(message.data);
                worker.onerror = () => { shared = false; fail(); };
                port.postMessage(url);
                const ping = window.setInterval(() => port.postMessage('ping'), 15000);
                close = () => {
                    window.clearInterval(ping);
                    port.postMessage('close');
                    port.close();
                };
                return;
            } catch {
                shared = false;
            }
        }
        const source = new EventSource(url);
        source.onmessage = (message) => receive({ value: JSON.parse(message.data), id: message.lastEventId });
        source.onerror = fail;
        close = () => source.close();
    }

    function visibility(): void {
        stop();
        if (!document.hidden) connect();
    }
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('pagehide', stop);
    window.addEventListener('pageshow', visibility);
    connect();
    return () => {
        disposed = true;
        document.removeEventListener('visibilitychange', visibility);
        window.removeEventListener('pagehide', stop);
        window.removeEventListener('pageshow', visibility);
        stop();
    };
}
