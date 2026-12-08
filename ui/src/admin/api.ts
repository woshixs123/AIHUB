// 管理后台请求层。
//
// 与主站的关系：主站走 cvat-core 的 serverProxy；后台是独立 bundle，
// 直接用 fetch（只有超级管理员会打开它，不需要复用 cvat-core 的重试/序列化）。
// 上游 full-stack-fastapi-template 用 openapi-ts 生成的 SDK，这里等价地手写了一层，
// 接口一一对应，只是把类型写成了显式 interface。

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

    const response = await fetch(`${prefix}${path}`, { ...init, headers });
    if (response.status === 204) {
        return undefined as T;
    }

    const body = await response.json().catch(() => null);
    if (!response.ok) {
        const detail = (body && (body.detail || body.message)) || `请求失败（HTTP ${response.status}）`;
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
    runs?: number;
    last_run_at?: string | null;
    ok?: boolean;
    detail?: string;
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

export interface MailTemplate {
    key: string;
    label: string;
    description: string;
    variables: string[];
    subject: string;
    body: string;
    default_subject: string;
    default_body: string;
}

export const adminApi = {
    /** 当前登录用户（主站契约端点，不在 /api/admin 下） */
    me: () => request<CurrentUser>('/auth/me', {}, '/api'),

    overview: () => request<AdminOverview>('/overview'),

    settings: () => request<AdminSettings>('/settings'),
    saveSettings: (values: Record<string, unknown>) => request<AdminSettings>(
        '/settings',
        { method: 'PUT', body: JSON.stringify({ values }) },
    ),
    testMail: (to: string) => request<{ detail: string }>(
        '/settings/test-mail',
        { method: 'POST', body: JSON.stringify({ to }) },
    ),

    mailTemplates: () => request<{ templates: MailTemplate[] }>('/mail-templates'),
    saveMailTemplate: (key: string, payload: { subject: string; body: string }) => request<{ detail: string }>(
        `/mail-templates/${key}`,
        { method: 'PUT', body: JSON.stringify(payload) },
    ),
    resetMailTemplate: (key: string) => request<{ detail: string }>(
        `/mail-templates/${key}`,
        { method: 'DELETE' },
    ),
    previewMailTemplate: (key: string, payload?: { subject?: string; body?: string }) => request<{ subject: string; html: string }>(
        `/mail-templates/${key}/preview`,
        { method: 'POST', body: JSON.stringify(payload || {}) },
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
            throw new AdminApiError(body?.detail || `上传失败（HTTP ${response.status}）`, response.status);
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
            throw new AdminApiError(`恢复失败（HTTP ${response.status}）`, response.status);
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
