// Run with node --test ui/tests/yolo-regression.test.cjs. No server or network needed.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
process.env.NODE_ENV = 'test';
const React = require('react');
const { JSDOM } = require('jsdom');
const { createElement: h } = React;
const act = React.act || require('react-dom/test-utils').act;
global.window = new JSDOM('<body></body>').window;
global.document = window.document;
global.IS_REACT_ACT_ENVIRONMENT = true;
const { createRoot } = require('react-dom/client');

// Transpile actual components and inject only the surrounding app and network services.
function load(file, mocks) {
    const fileName = path.resolve(__dirname, '..', file);
    const { outputText } = ts.transpileModule(readFileSync(fileName, 'utf8'), {
        fileName, compilerOptions: {
            target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
            jsx: ts.JsxEmit.React, esModuleInterop: true,
        },
    });
    const exports = {};
    new Function('require', 'exports', outputText)((name) => (
        Object.hasOwn(mocks, name) ? mocks[name] : require(name)
    ), exports);
    return exports.default;
}

function mount(t) {
    const root = createRoot(document.createElement('div'));
    t.after(async () => { await act(async () => root.unmount()); });
    return (component, props) => act(async () => root.render(h(component, props)));
}

function timers(t) {
    const timersByID = new Map();
    let id = 0;
    t.mock.method(window, 'setTimeout', (fn, ms = 0) => {
        timersByID.set(++id, { fn, ms });
        return id;
    });
    t.mock.method(window, 'clearTimeout', (key) => timersByID.delete(key));
    return {
        pending: () => Array.from(timersByID.values(), (job) => job.ms),
        async next() {
            const [key, job] = timersByID.entries().next().value;
            timersByID.delete(key);
            await act(async () => job.fn());
        },
    };
}

for (const late of [false, true]) {
    test(late ? 'ignore a late A response after opening B' : 'hide A while B loads', async (t) => {
        const requests = {};
        const submitted = [];
        let runner;
        const Dialog = load('src/components/model-runner-modal/model-runner-dialog.tsx', {
            './styles.scss': {}, 'react-i18next': { useTranslation: () => ({ t: String }) },
            'react-redux': { connect: () => (component) => component },
            'antd/lib/modal': ({ open, children }) => (open ? children : null),
            'antd/lib/notification': {}, 'actions/models-actions': {},
            'components/common/loading-spinner': () => null,
            'cvat-core-wrapper': { getCore: () => ({ tasks: {
                get: ({ id }) => new Promise((resolve) => { requests[id] = resolve; }),
            } }) },
            './detector-runner': (props) => {
                React.useEffect(() => {
                    runner = props;
                    return () => { runner = null; };
                }, [props]);
                return null;
            },
        });
        const render = mount(t);
        const open = (id) => render(Dialog, {
            visible: Boolean(id), task: id ? { id } : null, detectors: [], reid: [],
            closeDialog() {}, runInference: (task) => submitted.push(task),
        });
        const resolve = (id) => act(async () => requests[id]([{ id, labels: [id] }]));
        await open(1);
        if (!late) await resolve(1);
        await open(null);
        await open(2);
        if (!late) assert.ok(!runner, 'old task must not be actionable');
        await resolve(2);
        if (late) await resolve(1);
        runner.runInference({}, { cleanup: true });
        assert.deepEqual(submitted, [2]);
    });
}

test('availability retries a failed GET while SSE remains connected', async (t) => {
    const clock = timers(t);
    let ready;
    let send;
    let calls = 0;
    t.mock.method(global, 'fetch', async () => {
        if (!calls++) throw new Error('offline');
        return { ok: true, json: async () => ({ available: true }) };
    });
    const useAvailability = load('src/use-yolo-availability.ts', {
        'react-redux': { useSelector: () => 1 },
        './live': { subscribe: (url, uid, receive) => { send = receive; return () => {}; } },
    });
    await mount(t)(function Probe() {
        ready = useAvailability();
        return null;
    });
    assert.deepEqual(clock.pending(), [5000]);
    await clock.next();
    assert.equal(ready, true);
    await act(async () => send({ kind: 'yolo', availability: { available: false } }));
    assert.equal(ready, false);
    assert.deepEqual(clock.pending(), []);
});

test('mask and polygon targets must match the selected output', async (t) => {
    const LabelType = { MASK: 'mask', POLYGON: 'polygon', ANY: 'any' };
    let mapping;
    const Mapper = load('src/components/model-runner-modal/labels-mapper.tsx', {
        'react-i18next': { useTranslation: () => ({ t: String }) },
        'cvat-core-wrapper': { LabelType },
        './object-mapper': ({ defaultMapping }) => { mapping = defaultMapping; return null; },
    });
    const render = mount(t);
    const label = (type) => ({ name: 'car', type });
    for (const type of ['polygon', 'mask']) {
        await render(Mapper, { modelLabels: [label(type)], taskLabels: [label('polygon'), label('mask')] });
        assert.deepEqual(mapping, [[label(type), label(type)]]);
    }
});

for (const code of [403, 404, 503]) {
    test('polling handles HTTP ' + code, async (t) => {
        const clock = timers(t);
        const updates = [];
        let calls = 0;
        const manager = load('packages/aihub-core/src/lambda-manager.ts', {
            './server-proxy': { lambda: { status: async () => {
                if (!calls++) throw Object.assign(new Error('unavailable'), { code });
                return { status: 'finished' };
            } } },
            './enums': { RQStatus: { UNKNOWN: 'unknown', FINISHED: 'finished', UNAVAILABLE: 'unavailable' } },
            './exceptions': {}, './ml-model': {}, './rle-utils': {}, './i18n': { t: String },
        });
        await manager.listen('11', (status) => updates.push(status));
        await clock.next();
        if (code === 503) {
            assert.deepEqual(clock.pending(), [5000]);
            await clock.next();
            assert.equal(updates.at(-1), 'finished');
        } else {
            assert.deepEqual(clock.pending(), []);
            assert.equal(updates.length, 1);
            assert.equal(updates[0], 'unavailable');
        }
    });
}

for (const status of ['canceled', 'finished', 'started', 'failed', 'unknown']) {
    test('old ' + status + ' cannot replace a newer request', () => {
        const type = status === 'failed' ? 'GET_INFERENCE_STATUS_FAILED' : 'GET_INFERENCE_STATUS_SUCCESS';
        const reducer = load('src/reducers/models-reducer.ts', {
            'actions/models-actions': { ModelsActionTypes: { [type]: type } },
            'actions/auth-actions': {}, 'actions/boundaries-actions': {}, 'actions/selection-actions': {},
            'cvat-core-wrapper': {}, '.': {},
        });
        const state = { inferences: { 8: { id: '10', status: 'started' } },
            requestedInferenceIDs: status === 'unknown' ? { 10: true } : { 9: true, 10: true } };
        const updated = reducer(state, { type, payload: {
            taskID: 8, activeInference: { id: '9', status },
        } });
        assert.deepEqual(updated.inferences, state.inferences);
        assert.equal(updated.requestedInferenceIDs[10], true);
    });
}

test('mask switch keeps custom compatible mappings and omitted classes', async (t) => {
    let matcher;
    const Mapper = load('src/components/model-runner-modal/labels-mapper.tsx', {
        'react-i18next': { useTranslation: () => ({ t: String }) },
        'cvat-core-wrapper': { LabelType: { MASK: 'mask', ANY: 'any', POLYGON: 'polygon' } },
        './object-mapper': (props) => { matcher = props; return null; },
    });
    const render = mount(t);
    const tasks = [{ name: 'custom', type: 'any' }, { name: 'dog', type: 'any' }, { name: 'tree', type: 'mask' }];
    const labels = (type) => ['car', 'dog', 'tree'].map((name) => ({ name, type }));
    const original = labels('mask');
    const next = labels('polygon');
    await render(Mapper, { taskLabels: tasks, modelLabels: original, onUpdateMapping() {} });
    matcher.onUpdateMapping([[original[0], tasks[0]], [original[2], tasks[2]]]);
    await render(Mapper, { taskLabels: tasks, modelLabels: next, onUpdateMapping() {} });
    assert.deepEqual(matcher.defaultMapping, [[next[0], tasks[0]]]);
});
