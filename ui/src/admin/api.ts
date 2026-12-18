// 管理后台请求层。
//
// 与主站的关系：主站走 cvat-core 的 serverProxy；后台是独立 bundle，
// 直接用 fetch（只有超级管理员会打开它，不需要复用 cvat-core 的重试/序列化）。
// 上游 full-stack-fastapi-template 用 openapi-ts 生成的 SDK，这里等价地手写了一层，
// 接口一一对应，只是把类型写成了显式 interface。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰；这里是模块级代码，
// 用 i18n.t 而不是 useTranslation，保证切换语言后再报错能取到新文案。

import i18n from 'i18n';

const TOKEN_STORAGE_KEY = 'aihub_token';

export class AdminApiError extends Error {
    status: number;

    constructor(message: string, status: number) {
        super(message);
        this.status = status;
    }
}

async function request<T>(path: string, init: RequestInit = {}, prefix = '/api/admin'): Promise<T> {
    const token = localStorage.getItem(TOKEN_STORAGE_KEY);
    const headers: Record<string, string> = { ...(init.headers as Record<string, string> || {}) };
    if (token) {
        headers.Authorization = `Bearer ${token}`;
    }
    if (init.body && typeof init.body === 'string') {
        headers['Content-Type'] = 'application/json';
    }
    // 后端按 X-Locale 选译文（见 server/app/core/i18n.py）；主站的 axios 拦截器做同一件事
    headers['X-Locale'] = i18n.language === 'en' ? 'en' : 'zh';

    const response = await fetch(`${prefix}${path}`, { ...init, headers });
    if (response.status === 204) {
        return undefined as T;
    }

    const body = await response.json().catch(() => null);
    if (!response.ok) {
        const detail = (body && (body.detail || body.message))
            || i18n.t('Request failed (HTTP {{status}})', { status: response.status });
        throw new AdminApiError(typeof detail === 'string' ? detail : JSON.stringify(detail), response.status);
    }
    return body as T;
}

export interface CurrentUser {
    id: number;
    username: string;
    email: string | null;
    is_active: boolean;
    is_email_verified: boolean;
    date_joined: string;
}

export interface AdminUser {
    id: number;
    username: string;
    email: string | null;
    role: 'user' | 'superuser';
    is_active: boolean;
    is_email_verified: boolean;
    created_at: string;
    project_count: number;
    task_count: number;
}

export interface AdminPage<T> {
    count: number;
    results: T[];
}

export interface AdminTaskState {
    duration_ms?: number;
    count?: number;
    next_run_at?: string | null;
    freed_bytes?: number;
    runs?: number;
    last_run_at?: string | null;
    ok?: boolean;
    /** 已成文的字符串（多为异常信息），原样显示，兼容旧版本后端 */
    detail?: string;
    /** 结构化文案：前端用 t(detail_key, detail_params) 渲染（如「清理 12 条」） */
    detail_key?: string;
    detail_params?: Record<string, unknown>;
    schedule?: string;
}

export interface AdminMailState {
    configured: boolean;
    /** 新增：邮箱+授权码模式下只暴露邮箱地址与推断出的服务器 */
    address: string;
    host: string;
    port: number;
    security: 'none' | 'starttls' | 'ssl';
    username: string;
    from_email: string;
    from_name: string;
    password_set: boolean;
    email_verification: 'none' | 'optional' | 'mandatory';
}

export interface SystemMetrics {
    at: string | null;
    current: {
        gpu_name?: string;
        driver?: string;
        ram_total?: number;
        vram_total?: number;
        disk_total?: number;
        disk_free?: number;
        disk_used?: number;
        [name: string]: number | string | undefined;
    };
    peaks: Record<string, Record<string, { value: number; at: string }>>;
    diagnostics: { loop_lag_ms: number | null; log_read_bytes: number; task_ms: Record<string, number> };
}

export interface AdminOverview {
    version: string;
    app_name: string;
    python: string;
    platform: string;
    database: string;
    disk: { total: number; used: number; free: number; data_root: string };
    gpu: Array<{ name: string; memory: string; driver: string }>;
    counts: Record<string, number>;
    tasks: Record<string, AdminTaskState>;
    mail: AdminMailState;
    account: {
        allow_registration: boolean;
        email_verification: 'none' | 'optional' | 'mandatory';
        password_min_length: number;
    };
}

export interface AdminSettingsSchemaEntry {
    key: string;
    group: string;
    label: string;
    type: 'str' | 'int' | 'bool' | 'secret';
    choices: string[] | null;
    min: number | null;
    max: number | null;
}

export interface AdminSettings {
    values: Record<string, string | number | boolean>;
    secret_set: Record<string, boolean>;
    schema: AdminSettingsSchemaEntry[];
    /** 邮箱域名推断出的实际服务器（只读展示） */
    mail_resolved: {
        host: string;
        port: number;
        security: string;
        username: string;
    };
}

export interface AdminBranding {
    logo_url: string;
    favicon_url: string;
    logo_custom: boolean;
    favicon_custom: boolean;
}

export interface AdminAuditEntry {
    id: number;
    actor_username: string;
    action: string;
    target_type: string;
    target_id: string;
    summary: string;
    ip: string;
    created_at: string;
}

/** 一个语言档（zh / en）的模板内容。字段与后端 mail_template.resolve 的返回值一一对应。 */
export interface MailTemplateLocale {
    subject: string;
    body: string;
    default_subject: string;
    default_body: string;
}

export interface MailTemplate {
    key: string;
    /** 模板名，按语言档给出（后台直接取当前语言那份） */
    label: Record<string, string>;
    description: Record<string, string>;
    variables: string[];
    /** 键是语言档：zh / en */
    locales: Record<string, MailTemplateLocale>;
}

export const adminApi = {
    /** 当前登录用户（主站契约端点，不在 /api/admin 下） */
    me: () => request<CurrentUser>('/auth/me', {}, '/api'),

    systemMetrics: (signal: AbortSignal) => request<SystemMetrics>('/system-metrics', { signal }),
    overview: () => request<AdminOverview>('/overview'),

    /**
     * 后台任务心跳快照（概览页轮询用）。
     * 刻意不复用 /overview：那个每次都要查 8 张表的 count 和磁盘用量，
     * 5 秒一次会把数据库和 nvidia-smi 拖成持续负载。
     */
    tasks: () => request<{ tasks: Record<string, AdminTaskState> }>('/tasks'),

    settings: () => request<AdminSettings>('/settings'),
    saveSettings: (values: Record<string, unknown>) => request<AdminSettings>(
        '/settings',
        { method: 'PUT', body: JSON.stringify({ values }) },
    ),
    testMail: (to: string, locale?: string) => request<{ detail: string }>(
        '/settings/test-mail',
        { method: 'POST', body: JSON.stringify({ to, locale }) },
    ),

    mailTemplates: () => request<{ templates: MailTemplate[] }>('/mail-templates'),
    saveMailTemplate: (
        key: string,
        locale: string,
        payload: { subject: string; body: string },
    ) => request<{ detail: string }>(
        `/mail-templates/${key}`,
        { method: 'PUT', body: JSON.stringify({ locale, ...payload }) },
    ),
    /** 只重置指定语言档；不传 locale 时后端会把中英两份都恢复默认 */
    resetMailTemplate: (key: string, locale?: string) => request<{ detail: string }>(
        `/mail-templates/${key}${locale ? `?locale=${encodeURIComponent(locale)}` : ''}`,
        { method: 'DELETE' },
    ),
    previewMailTemplate: (
        key: string,
        locale: string,
        payload?: { subject?: string; body?: string },
    ) => request<{ subject: string; html: string }>(
        `/mail-templates/${key}/preview`,
        { method: 'POST', body: JSON.stringify({ locale, ...(payload || {}) }) },
    ),

    branding: () => request<AdminBranding>('/branding'),
    uploadBranding: async (kind: 'logo' | 'favicon', file: File): Promise<unknown> => {
        const token = localStorage.getItem(TOKEN_STORAGE_KEY);
        const form = new FormData();
        form.append('file', file);
        // 品牌资源走 CVAT 契约端点（/api/server/logo|favicon），不在 /api/admin 下
        const response = await fetch(`/api/server/${kind}`, {
            method: 'PUT',
            body: form,
            headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        if (!response.ok) {
            const body = await response.json().catch(() => null);
            throw new AdminApiError(
                body?.detail || i18n.t('Upload failed (HTTP {{status}})', { status: response.status }),
                response.status,
            );
        }
        return response.json();
    },
    resetBranding: async (kind: 'logo' | 'favicon'): Promise<void> => {
        const token = localStorage.getItem(TOKEN_STORAGE_KEY);
        const response = await fetch(`/api/server/${kind}`, {
            method: 'DELETE',
            headers: token ? { Authorization: `Bearer ${token}` } : {},
        });
        if (!response.ok && response.status !== 204) {
            throw new AdminApiError(
                i18n.t('Restore failed (HTTP {{status}})', { status: response.status }),
                response.status,
            );
        }
    },

    users: (params: {
        search?: string; role?: string; active?: string; page?: number; page_size?: number;
    }) => {
        const query = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => {
            if (value !== undefined && value !== '') query.set(key, String(value));
        });
        return request<AdminPage<AdminUser>>(`/users?${query.toString()}`);
    },
    createUser: (payload: { username: string; email?: string; password: string; role: string }) => request<AdminUser>(
        '/users',
        { method: 'POST', body: JSON.stringify(payload) },
    ),
    updateUser: (id: number, payload: Record<string, unknown>) => request<AdminUser>(
        `/users/${id}`,
        { method: 'PATCH', body: JSON.stringify(payload) },
    ),
    resetPassword: (id: number, password: string) => request<void>(
        `/users/${id}/password`,
        { method: 'POST', body: JSON.stringify({ password }) },
    ),
    batchStatus: (ids: number[], isActive: boolean) => request<{ updated: number; skipped: string[] }>(
        '/users/batch-status',
        { method: 'POST', body: JSON.stringify({ ids, is_active: isActive }) },
    ),
    deleteUser: (id: number) => request<void>(`/users/${id}`, { method: 'DELETE' }),

    audit: (params: { search?: string; page?: number; page_size?: number }) => {
        const query = new URLSearchParams();
        Object.entries(params).forEach(([key, value]) => {
            if (value !== undefined && value !== '') query.set(key, String(value));
        });
        return request<AdminPage<AdminAuditEntry>>(`/audit?${query.toString()}`);
    },
};
