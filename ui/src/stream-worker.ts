// One shared worker per URL and signed-in account. The final port closes the socket.
const ports = new Map<MessagePort, number>();
let source: EventSource | null = null;
let initial: MessageEvent['data'];

function remove(port: MessagePort): void {
    ports.delete(port);
    port.close();
    if (!ports.size) {
        source?.close();
        source = null;
        initial = undefined;
    }
}

function broadcast(packet: unknown): void {
    ports.forEach((_, port) => port.postMessage(packet));
}

(self as unknown as { onconnect: (event: MessageEvent) => void }).onconnect = ({ ports: [port] }) => {
    port.onmessage = ({ data }) => {
        if (data === 'close') {
            remove(port);
            return;
        }
        ports.set(port, Date.now());
        if (data === 'ping') return;
        if (source) {
            if (initial) port.postMessage({ ...initial, joined: true });
            return;
        }
        const socket = new EventSource(data);
        source = socket;
        const finish = (): void => {
            socket.close();
            source = null;
            initial = undefined;
        };
        socket.onmessage = (message) => {
            if (socket !== source) return;
            const packet = { value: JSON.parse(message.data), id: message.lastEventId };
            if (packet.value.kind === 'snapshot') initial = packet;
            broadcast(packet);
            const { kind } = packet.value;
            if (['end', 'retry', 'revoked'].includes(kind) ||
                (kind === 'deleted' && data.endsWith('/logs/stream'))) finish();
        };
        socket.onerror = () => {
            if (socket !== source) return;
            finish();
            broadcast({ error: true });
        };
    };
};

setInterval(() => {
    const deadline = Date.now() - 45000;
    ports.forEach((at, port) => { if (at < deadline) remove(port); });
}, 15000);

export {};
