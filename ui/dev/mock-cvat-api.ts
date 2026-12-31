/**
 * 开发期 CVAT 兼容 Mock API。
 *
 * 背景：aihub-ui 是从 CVAT 移植的，启动链路会请求 `/api/server/health`、`/api/server/about`、
 * `/api/auth/me` 等一整套 CVAT 契约接口。这些端点已由 FastAPI 的
 * `server/app/api/v1/server.py` 真实实现，所以默认**关闭** mock，直接走真实后端。
 *
 * 只有在后端没起来、又想单看标注工作台时，才用 `AIHUB_MOCK=1 npm run dev:ui` 打开。
 * 只影响 dev server（Vite 插件），生产构建完全不包含。
 */

import type { Plugin } from 'vite';

import {
    demoChunk, demoFrames, FRAME_HEIGHT, FRAME_WIDTH,
} from './mock-frames';

const ENABLED = process.env.AIHUB_MOCK === '1';

const USER_ID = 1;
const TASK_ID = 1;
const JOB_ID = 1;
const PROJECT_ID = 1;
const FRAME_COUNT = 12;
const CHUNK_SIZE = 36;
const NOW = '2026-12-03T06:00:00Z';

const user = {
    url: 'http://localhost/api/users/1',
    id: USER_ID,
    username: 'demo',
    first_name: '演示',
    last_name: '用户',
    email: 'demo@aihub.local',
    groups: [],
    is_staff: true,
    is_superuser: true,
    is_active: true,
    last_login: NOW,
    date_joined: '2026-01-01T00:00:00Z',
    is_verified: true,
    first_login: false,
    last_activity_date: NOW,
    has_analytics_access: false,
};

const labels = [
    {
        id: 1,
        name: '车辆',
        color: '#FF6B5B',
        type: 'any',
        svg: '',
        has_parent: false,
        parent_id: null,
        attributes: [
            {
                id: 1,
                name: '遮挡',
                mutable: true,
                input_type: 'checkbox',
                default_value: 'false',
                values: ['false', 'true'],
            },
        ],
    },
    {
        id: 2,
        name: '行人',
        color: '#45A3FF',
        type: 'any',
        svg: '',
        has_parent: false,
        parent_id: null,
        attributes: [],
    },
    {
        id: 3,
        name: '车道线',
        color: '#43D787',
        type: 'any',
        svg: '',
        has_parent: false,
        parent_id: null,
        attributes: [],
    },
];

const job = {
    url: 'http://localhost/api/jobs/1',
    id: JOB_ID,
    task_id: TASK_ID,
    task_name: '演示任务 · 道路场景标注',
    project_id: PROJECT_ID,
    project_name: '演示项目',
    assignee: user,
    assignee_username: 'demo',
    reviewer: null,
    guide_id: null,
    frame_count: FRAME_COUNT,
    start_frame: 0,
    stop_frame: FRAME_COUNT - 1,
    stage: 'annotation',
    state: 'in progress',
    type: 'annotation',
    mode: 'annotation',
    bug_tracker: '',
    dimension: '2d',
    data_chunk_size: CHUNK_SIZE,
    data_compressed_chunk_type: 'imageset',
    data_original_chunk_type: 'imageset',
    created_date: NOW,
    updated_date: NOW,
    source_storage: null,
    target_storage: null,
    parent_job_id: null,
    replicas_count: 0,
    issues: { count: 0, url: 'http://localhost/api/issues?job_id=1' },
    labels: { count: labels.length, url: 'http://localhost/api/labels?job_id=1' },
};

const task = {
    url: 'http://localhost/api/tasks/1',
    id: TASK_ID,
    name: '演示任务 · 道路场景标注',
    project_id: PROJECT_ID,
    project_name: '演示项目',
    owner: user,
    owner_username: 'demo',
    assignee: user,
    assignee_username: 'demo',
    status: 'annotation',
    state: 'in progress',
    mode: 'annotation',
    subset: '',
    bug_tracker: '',
    overlap: null,
    segment_size: CHUNK_SIZE,
    size: FRAME_COUNT,
    start_frame: 0,
    stop_frame: FRAME_COUNT - 1,
    frame_filter: '',
    image_quality: 70,
    data_chunk_size: CHUNK_SIZE,
    data_compressed_chunk_type: 'imageset',
    data_original_chunk_type: 'imageset',
    dimension: '2d',
    organization: null,
    target_storage: null,
    source_storage: null,
    guide_id: null,
    type: 'annotation',
    created_date: NOW,
    updated_date: NOW,
    labels,
    jobs: [{ id: JOB_ID, start_frame: 0, stop_frame: FRAME_COUNT - 1 }],
};

const project = {
    id: PROJECT_ID,
    name: '演示项目',
    owner: user,
    assignee: null,
    status: 'annotation',
    bug_tracker: '',
    created_date: NOW,
    updated_date: NOW,
    tasks_count: 1,
    labels,
};

// 演示标注：1 个矩形 + 1 个多边形 + 1 个 tag
const emptyCollection = {
    version: 0,
    tags: [
        {
            frame: 0,
            label_id: 3,
            group: 0,
            source: 'manual',
            attributes: [],
        },
    ],
    shapes: [
        {
            type: 'rectangle',
            frame: 0,
            label_id: 1,
            group: 0,
            source: 'manual',
            occluded: false,
            z_order: 0,
            rotation: 0,
            points: [60, 220, 232, 342],
            attributes: [{ spec_id: 1, value: 'false' }],
        },
        {
            type: 'polygon',
            frame: 0,
            label_id: 2,
            group: 0,
            source: 'manual',
            occluded: false,
            z_order: 1,
            rotation: 0,
            points: [464, 148, 482, 196, 495, 252, 462, 252, 458, 190],
            attributes: [],
        },
        {
            type: 'rectangle',
            frame: 2,
            label_id: 1,
            group: 0,
            source: 'manual',
            occluded: false,
            z_order: 0,
            rotation: 0,
            points: [216, 240, 388, 358],
            attributes: [{ spec_id: 1, value: 'true' }],
        },
    ],
    tracks: [],
};

let nextId = 1;
const seedCollection = JSON.parse(JSON.stringify(emptyCollection));
(['tags', 'shapes', 'tracks'] as const).forEach((key) => {
    (seedCollection as any)[key] = ((seedCollection as any)[key] as any[]).map((item) => {
        const assigned = { ...item, id: nextId };
        nextId += 1;
        return assigned;
    });
});
let collection = seedCollection;

function signature(item: any): string {
    return JSON.stringify([item.type || 'tag', item.frame, item.label_id, item.points || null]);
}

function withIds<T extends Record<string, any>>(items: T[]): T[] {
    return items.map((item) => {
        if (item.id === undefined || item.id === null) {
            const assigned = { ...item, id: nextId };
            nextId += 1;
            return assigned;
        }
        return item;
    });
}

function meta(startFrame: number, stopFrame: number) {
    const frames = demoFrames(FRAME_COUNT);
    return {
        chunk_size: CHUNK_SIZE,
        chapters: [],
        deleted_frames: [],
        included_frames: null,
        frame_filter: null,
        chunks_updated_date: NOW,
        frames: frames.map((_, index) => ({
            width: FRAME_WIDTH,
            height: FRAME_HEIGHT,
            name: `${String(index).padStart(6, '0')}.png`,
            related_files: 0,
        })),
        image_quality: 70,
        size: FRAME_COUNT,
        start_frame: startFrame,
        stop_frame: stopFrame,
        storage: 'local',
        cloud_storage_id: null,
    };
}

const apis: Record<string, unknown> = {
    '/api/auth/register': {},
    '/api/auth/login': {},
    '/api/auth/password/reset': {},
    '/api/auth/password/change': {},
};

const LOGO = `data:image/svg+xml,${encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 132 32" fill="none">' +
    '<g transform="translate(0 4) scale(0.375)">' +
    '<g fill="#FFFFFF" stroke="#FFFFFF" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round">' +
    '<path d="M16 32.5 C9.5 36 8.5 43 12 45.5 C14.5 47.1 17.5 44.5 18.5 40.5 Z"/>' +
    '<path d="M47.5 30 C53 24 57.5 23 58 27 C58.5 31 54 36 48 38 Z"/>' +
    '<ellipse cx="24" cy="56" rx="6.2" ry="3.2"/>' +
    '<ellipse cx="39.5" cy="56" rx="6.2" ry="3.2"/>' +
    '<path d="M31.5 9.5 C19.5 9.5 13.5 18.5 13.5 32.5 C13.5 47.2 20 54.8 31.5 54.8 C43.5 54.8 50 47.2 50 32.5 C50 18.5 43.5 9.5 31.5 9.5 Z"/>' +
    '</g>' +
    '<path d="M16 32.5 C9.5 36 8.5 43 12 45.5 C14.5 47.1 17.5 44.5 18.5 40.5 Z" fill="#18181B"/>' +
    '<path d="M47.5 30 C53 24 57.5 23 58 27 C58.5 31 54 36 48 38 Z" fill="#18181B"/>' +
    '<ellipse cx="24" cy="56" rx="6.2" ry="3.2" fill="#FF9F1C"/>' +
    '<ellipse cx="39.5" cy="56" rx="6.2" ry="3.2" fill="#FF9F1C"/>' +
    '<path d="M31.5 9.5 C19.5 9.5 13.5 18.5 13.5 32.5 C13.5 47.2 20 54.8 31.5 54.8 C43.5 54.8 50 47.2 50 32.5 C50 18.5 43.5 9.5 31.5 9.5 Z" fill="#18181B"/>' +
    '<path d="M31.8 23.5 C28.5 18 19.5 19 19 27.3 C18.8 30.7 19.8 33 19 36.5 C17.8 40 18 43.5 19.4 46.5 C21.8 51 26.5 52.3 31.8 52.3 C37.2 52.3 42 51 44.4 46.5 C45.8 43.5 46 40 44.8 36.5 C44 33 45 30.7 44.8 27.3 C44.3 19 35.1 18 31.8 23.5 Z" fill="#FFFFFF"/>' +
    '<ellipse cx="21.4" cy="33.2" rx="2.9" ry="1.6" fill="#FF9EB5"/>' +
    '<ellipse cx="42.2" cy="33.2" rx="2.9" ry="1.6" fill="#FF9EB5"/>' +
    '<circle cx="24.8" cy="28.3" r="3.2" fill="#18181B"/>' +
    '<circle cx="25.9" cy="27.1" r="1.15" fill="#FFFFFF"/>' +
    '<circle cx="38.8" cy="28.3" r="3.2" fill="#18181B"/>' +
    '<circle cx="39.9" cy="27.1" r="1.15" fill="#FFFFFF"/>' +
    '<path d="M27.8 31.1 Q31.8 29.5 35.8 31.1 Q31.8 36.4 27.8 31.1 Z" fill="#FF9F1C"/>' +
    '</g>' +
    '<text x="32" y="23" font-family="Arial, Helvetica, sans-serif" font-size="20" font-weight="700" fill="#12233A">AIHUB</text>' +
    '</svg>',
)}`;

function json(res: any, status: number, body: unknown): void {
    const payload = Buffer.from(JSON.stringify(body));
    res.statusCode = status;
    res.setHeader('Content-Type', 'application/json');
    res.setHeader('Content-Length', payload.length);
    res.end(payload);
}

function sendBuffer(res: any, status: number, body: Buffer, contentType: string): void {
    res.statusCode = status;
    res.setHeader('Content-Type', contentType);
    res.setHeader('Content-Length', body.length);
    res.end(body);
}

function readBody(req: any): Promise<any> {
    return new Promise((resolve) => {
        const chunks: Buffer[] = [];
        req.on('data', (c: Buffer) => chunks.push(c));
        req.on('end', () => {
            const raw = Buffer.concat(chunks).toString('utf8');
            if (!raw) {
                resolve({});
                return;
            }
            try {
                resolve(JSON.parse(raw));
            } catch {
                resolve({});
            }
        });
    });
}

/** 返回 undefined 表示未命中，交给后续中间件（或被兜底空响应处理） */
async function handle(req: any, res: any, pathname: string, query: URLSearchParams): Promise<boolean> {
    const method = (req.method || 'GET').toUpperCase();

    // ---- 服务信息 ----
    if (pathname === '/api/server/health/' || pathname === '/api/server/health') {
        json(res, 200, { status: 'ok' });
        return true;
    }
    if (pathname === '/api/server/about') {
        json(res, 200, {
            // 与后端一致：contract 里的 name 是全称，短名只出现在字标里
            name: 'Artificial Intelligence Hub',
            description: 'AIHUB 标注平台（演示模式）',
            version: '2.40.0',
            ui_version: '2.40.0',
            logo_url: LOGO,
            subtitle: '图片标注工作台',
        });
        return true;
    }
    if (pathname === '/api/server/annotation/formats') {
        json(res, 200, { exporters: [], importers: [] });
        return true;
    }
    if (pathname === '/api/server/plugins') {
        json(res, 200, { analytics: false });
        return true;
    }
    if (pathname === '/api/server/share') {
        json(res, 200, {});
        return true;
    }
    if (pathname === '/api/schema/' || pathname === '/api/schema') {
        json(res, 200, { paths: apis });
        return true;
    }
    if (pathname === '/api/lambda/functions') {
        if (method === 'HEAD') {
            res.statusCode = 404;
            res.end();
            return true;
        }
        json(res, 200, []);
        return true;
    }
    if (pathname === '/api/lambda/requests') {
        // 模型页会直接对返回值做 .filter()，必须是数组
        json(res, 200, []);
        return true;
    }

    // ---- 身份 ----
    if (pathname === '/api/auth/me') {
        json(res, 200, user);
        return true;
    }
    if (pathname === '/api/users' || pathname === '/api/users/1') {
        json(res, 200, pathname.endsWith('/1') ? user : { count: 1, results: [user] });
        return true;
    }
    if (pathname === '/api/user-agreements') {
        json(res, 200, []);
        return true;
    }
    if (pathname === '/api/organizations') {
        json(res, 200, { count: 0, results: [] });
        return true;
    }
    if (pathname === '/api/invitations') {
        json(res, 200, { count: 0, results: [] });
        return true;
    }
    if (pathname === '/api/requests') {
        json(res, 200, { count: 0, results: [] });
        return true;
    }
    if (pathname === '/api/memberships') {
        json(res, 200, { count: 0, results: [] });
        return true;
    }

    // ---- 项目 / 任务 ----
    if (pathname === '/api/projects') {
        json(res, 200, { count: 1, results: [project] });
        return true;
    }
    if (pathname === `/api/projects/${PROJECT_ID}`) {
        json(res, 200, project);
        return true;
    }
    if (pathname === '/api/tasks') {
        json(res, 200, { count: 1, results: [task] });
        return true;
    }
    if (pathname === `/api/tasks/${TASK_ID}`) {
        json(res, 200, task);
        return true;
    }
    if (pathname === `/api/tasks/${TASK_ID}/annotations`) {
        json(res, 200, collection);
        return true;
    }
    if (pathname === `/api/tasks/${TASK_ID}/data/meta`) {
        json(res, 200, meta(0, FRAME_COUNT - 1));
        return true;
    }

    // ---- 作业 ----
    if (pathname === '/api/jobs') {
        const type = query.get('type');
        if (type && type !== 'annotation') {
            json(res, 200, { count: 0, results: [] });
        } else {
            json(res, 200, { count: 1, results: [job] });
        }
        return true;
    }
    if (pathname === `/api/jobs/${JOB_ID}`) {
        if (method === 'PATCH' || method === 'PUT') {
            const body = await readBody(req);
            Object.assign(job, body);
        }
        json(res, 200, job);
        return true;
    }
    if (pathname === `/api/jobs/${JOB_ID}/data/meta`) {
        json(res, 200, meta(0, FRAME_COUNT - 1));
        return true;
    }
    if (pathname === `/api/jobs/${JOB_ID}/data`) {
        const type = query.get('type') || 'chunk';
        if (type === 'chunk') {
            const index = Number(query.get('index') || 0);
            const frames = demoFrames(FRAME_COUNT);
            const startFrame = index * CHUNK_SIZE;
            if (startFrame >= FRAME_COUNT) {
                json(res, 404, { detail: 'chunk 不存在' });
                return true;
            }
            const buffer = demoChunk(frames, startFrame, CHUNK_SIZE);
            sendBuffer(res, 200, buffer, 'application/zip');
            return true;
        }
        if (type === 'context_image') {
            const number = Number(query.get('number') || 0);
            const frames = demoFrames(FRAME_COUNT);
            sendBuffer(res, 200, frames[Math.min(number, frames.length - 1)], 'image/png');
            return true;
        }
        json(res, 400, { detail: '不支持的 data 类型' });
        return true;
    }
    if (pathname === `/api/jobs/${JOB_ID}/annotations`) {
        if (method === 'GET') {
            json(res, 200, collection);
            return true;
        }

        const body = await readBody(req);
        const action = (query.get('action') || 'put').toLowerCase();

        if (action === 'put' || method === 'PUT') {
            collection = {
                version: 0,
                tags: withIds(body.tags || []),
                shapes: withIds(body.shapes || []),
                tracks: withIds(body.tracks || []),
            };
            json(res, 200, collection);
            return true;
        }

        const incoming = {
            version: 0,
            tags: body.tags || [],
            shapes: body.shapes || [],
            tracks: body.tracks || [],
        };

        (['tags', 'shapes', 'tracks'] as const).forEach((key) => {
            const list = (collection as any)[key] as any[];
            if (action === 'delete') {
                const ids = new Set(incoming[key].map((item: any) => item.id));
                (collection as any)[key] = list.filter((item) => !ids.has(item.id));
            } else if (action === 'update') {
                incoming[key].forEach((item: any) => {
                    const index = list.findIndex((existing) => existing.id === item.id);
                    if (index >= 0) list[index] = item;
                });
            } else {
                // create：客户端可能把已有对象一起回传，按 frame+label+类型+顶点做一次去重，避免重复渲染
                const created: any[] = [];
                incoming[key].forEach((item: any) => {
                    if (item.id !== undefined && item.id !== null) {
                        const index = list.findIndex((existing) => existing.id === item.id);
                        if (index >= 0) list[index] = item;
                        created.push(item);
                        return;
                    }
                    const duplicate = list.find((existing) => signature(existing) === signature(item));
                    if (duplicate) {
                        created.push(duplicate);
                        return;
                    }
                    const assigned = { ...item, id: nextId };
                    nextId += 1;
                    list.push(assigned);
                    created.push(assigned);
                });
                (collection as any)[key] = list;
                incoming[key] = created;
            }
        });

        json(res, 200, action === 'create' ? { version: 0, ...incoming } : collection);
        return true;
    }
    if (pathname === `/api/jobs/${JOB_ID}/validation_layout`) {
        json(res, 200, {});
        return true;
    }

    // ---- 标签 / 问题 / 事件 ----
    if (pathname === '/api/labels') {
        json(res, 200, { count: labels.length, results: labels });
        return true;
    }
    if (pathname === '/api/issues') {
        json(res, 200, { count: 0, results: [] });
        return true;
    }
    if (pathname === '/api/comments') {
        json(res, 200, { count: 0, results: [] });
        return true;
    }
    if (pathname === '/api/events') {
        if (method === 'POST') {
            json(res, 201, {});
        } else {
            json(res, 200, { count: 0, results: [] });
        }
        return true;
    }

    return false;
}

export function mockCvatApi(): Plugin {
    return {
        name: 'aihub-mock-cvat-api',
        apply: 'serve',
        configureServer(server) {
            // 默认不拦截：只有显式 AIHUB_MOCK=1 才启用演示数据
            if (!ENABLED) {
                return;
            }

            server.middlewares.use(async (req, res, next) => {
                const url = req.url || '/';
                if (!url.startsWith('/api')) {
                    next();
                    return;
                }

                const parsed = new URL(url, 'http://localhost');
                const pathname = parsed.pathname.replace(/\/+$/, '') || '/';

                try {
                    const handled = await handle(req, res, pathname, parsed.searchParams);
                    if (!handled) {
                        // 兜底：CVAT 的列表接口统一返回分页空结果，避免未实现端点打断启动链路
                        if (/\/api\/(jobs|tasks|projects|labels|issues|comments|invitations|requests|webhooks)/.test(pathname)) {
                            json(res, 200, { count: 0, results: [] });
                        } else if ((req.method || 'GET').toUpperCase() === 'HEAD') {
                            res.statusCode = 404;
                            res.end();
                        } else {
                            json(res, 200, {});
                        }
                    }
                } catch (error) {
                    server.config.logger.error(`[mock-cvat] ${pathname} 处理失败: ${error}`);
                    json(res, 500, { detail: String(error) });
                }
            });

            server.config.logger.warn('[mock-cvat] 演示数据模式已开启，请求不会到达后端（去掉 AIHUB_MOCK=1 即关闭）');
        },
    };
}

export { ENABLED as mockEnabled };
