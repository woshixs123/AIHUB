// 邮件服务页。
//
// 核心变化（相对上一版）：不再让用户填 SMTP 五项，只要「邮箱地址 + 授权码」。
// 服务器/端口/加密方式由后端按域名推断（services/mailer.py 的 SMTP_PRESETS），
// 这里只把推断结果只读回显；自建服务器才需要展开「高级」手动覆盖。
//
// 页面语言与上游一致：h1 text-2xl font-bold + 副标题、Card 分组、表单用 Label + Input、
// 操作用 Button（默认 primary / variant=outline 次级）。

import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Alert, AlertDescription, AlertTitle } from '@admin/components/ui/alert';
import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
    CardDescription,
    CardHeader,
    CardTitle,
} from '@admin/components/ui/card';
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from '@admin/components/ui/dialog';
import { Input } from '@admin/components/ui/input';
import { Label } from '@admin/components/ui/label';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@admin/components/ui/select';
import { Skeleton } from '@admin/components/ui/skeleton';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@admin/components/ui/tabs';
import {
    type AdminOverview, type AdminSettings, type MailTemplate, AdminApiError, adminApi,
} from '../api';

const SECURITY_LABEL: Record<string, string> = {
    ssl: 'SSL',
    starttls: 'STARTTLS',
    none: '不加密',
    '': '自动',
};

function Field({
    label, hint, children,
}: { label: string; hint?: string; children: React.ReactNode }) {
    return (
        <div className='flex flex-col gap-2'>
            <Label>{label}</Label>
            {children}
            {hint ? <p className='text-xs text-muted-foreground'>{hint}</p> : null}
        </div>
    );
}

interface MailPageProps {
    overview: AdminOverview;
    onChanged: () => void;
}

export default function MailPage({ overview, onChanged }: MailPageProps) {
    const [settings, setSettings] = useState<AdminSettings | null>(null);
    const [values, setValues] = useState<Record<string, string>>({});
    const [templates, setTemplates] = useState<MailTemplate[]>([]);
    const [saving, setSaving] = useState(false);
    const [sending, setSending] = useState(false);
    const [testTo, setTestTo] = useState('');
    const [advancedOpen, setAdvancedOpen] = useState(false);

    const load = async () => {
        try {
            const [data, tpl] = await Promise.all([adminApi.settings(), adminApi.mailTemplates()]);
            setSettings(data);
            setValues({
                mail_address: String(data.values.mail_address || ''),
                mail_from_name: String(data.values.mail_from_name || ''),
                mail_host: String(data.values.mail_host || ''),
                mail_port: String(data.values.mail_port || 0),
                mail_security: String(data.values.mail_security || ''),
                email_verification: String(data.values.email_verification || 'none'),
            });
            setAdvancedOpen(Boolean(data.values.mail_host || Number(data.values.mail_port) > 0));
            setTemplates(tpl.templates);
        } catch (err) {
            toast.error((err as Error).message);
        }
    };

    useEffect(() => {
        load();
    }, []);

    const save = async () => {
        setSaving(true);
        try {
            // 授权码留空 = 保持不变（secret 的 null 语义在 api 层转成 undefined）
            const payload: Record<string, unknown> = {
                mail_address: values.mail_address,
                mail_from_name: values.mail_from_name,
                mail_host: values.mail_host,
                mail_port: Number(values.mail_port || 0),
                mail_security: values.mail_security,
                email_verification: values.email_verification,
            };
            const data = await adminApi.saveSettings(payload);
            setSettings(data);
            toast.success('已保存，配置即时生效');
            onChanged();
        } catch (err) {
            toast.error(err instanceof AdminApiError ? err.message : (err as Error).message);
        } finally {
            setSaving(false);
        }
    };

    const saveAuthCode = async (code: string) => {
        if (!code) return;
        setSaving(true);
        try {
            const data = await adminApi.saveSettings({ mail_auth_code: code });
            setSettings(data);
            toast.success('授权码已保存');
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setSaving(false);
        }
    };

    const sendTest = async () => {
        if (!testTo) {
            toast.error('请先填写收件地址');
            return;
        }
        setSending(true);
        try {
            const result = await adminApi.testMail(testTo);
            toast.success(result.detail);
        } catch (err) {
            toast.error(err instanceof AdminApiError ? err.message : (err as Error).message);
        } finally {
            setSending(false);
        }
    };

    if (!settings) {
        return (
            <div className='flex flex-col gap-6'>
                <Skeleton className='h-9 w-48' />
                <Skeleton className='h-64 w-full rounded-xl' />
                <Skeleton className='h-96 w-full rounded-xl' />
            </div>
        );
    }

    const resolved = settings.mail_resolved;
    const authCodeSet = settings.secret_set.mail_auth_code;

    return (
        <div className='flex flex-col gap-6'>
            <div>
                <h1 className='text-2xl font-bold tracking-tight'>邮件服务</h1>
                <p className='text-muted-foreground'>
                    填写系统邮箱地址与授权码即可发信，服务器参数按邮箱域名自动识别。
                </p>
            </div>

            {overview.mail.configured ? (
                <Alert>
                    <AlertTitle>当前可发信</AlertTitle>
                    <AlertDescription>
                        {`${overview.mail.address} → ${overview.mail.host}:${overview.mail.port}`
                            + `（${SECURITY_LABEL[overview.mail.security] || overview.mail.security}）`}
                    </AlertDescription>
                </Alert>
            ) : (
                <Alert variant='destructive'>
                    <AlertTitle>尚未配置完整</AlertTitle>
                    <AlertDescription>需要邮箱地址与授权码都填写后才能发信。</AlertDescription>
                </Alert>
            )}

            <Card>
                <CardHeader>
                    <CardTitle>系统邮箱</CardTitle>
                    <CardDescription>
                        QQ / 163 / 126 等邮箱的「授权码」在网页版邮箱设置里开启 SMTP 服务后生成，
                        不是登录密码。
                    </CardDescription>
                </CardHeader>
                <CardContent className='flex flex-col gap-5'>
                    <div className='grid gap-5 md:grid-cols-2'>
                        <Field label='邮箱地址' hint='发件人地址，也是登录 SMTP 的账号'>
                            <Input
                                type='email'
                                placeholder='notify@your-domain.com'
                                value={values.mail_address || ''}
                                onChange={(event) => setValues({ ...values, mail_address: event.target.value })}
                            />
                        </Field>
                        <Field label='发件人名称' hint='收件人看到的发件人显示名'>
                            <Input
                                placeholder='AIHUB'
                                value={values.mail_from_name || ''}
                                onChange={(event) => setValues({ ...values, mail_from_name: event.target.value })}
                            />
                        </Field>
                    </div>

                    <Field
                        label='授权码'
                        hint={authCodeSet ? '已保存。留空表示不修改，填写则覆盖。' : '尚未设置'}
                    >
                        <div className='flex gap-2'>
                            <Input
                                type='password'
                                autoComplete='new-password'
                                placeholder={authCodeSet ? '••••••••（已配置）' : '请输入邮箱授权码'}
                                onChange={(event) => setValues({ ...values, mail_auth_code: event.target.value })}
                            />
                            <Button
                                variant='outline'
                                disabled={!values.mail_auth_code || saving}
                                onClick={() => saveAuthCode(values.mail_auth_code)}
                            >
                                保存授权码
                            </Button>
                        </div>
                    </Field>

                    {resolved.host ? (
                        <div className='flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 px-4 py-3 text-sm'>
                            <span className='text-muted-foreground'>自动识别：</span>
                            <Badge variant='secondary' className='font-mono'>
                                {resolved.host}:{resolved.port}
                            </Badge>
                            <Badge variant='outline'>{SECURITY_LABEL[resolved.security] || resolved.security}</Badge>
                            <span className='text-muted-foreground'>登录账号 {resolved.username}</span>
                        </div>
                    ) : (
                        <p className='text-sm text-muted-foreground'>
                            填写邮箱地址后会在这里显示自动识别的服务器。
                        </p>
                    )}

                    <div>
                        <Button variant='ghost' size='sm' onClick={() => setAdvancedOpen(!advancedOpen)}>
                            {advancedOpen ? '收起高级设置' : '高级设置（自建邮件服务器）'}
                        </Button>
                        {advancedOpen ? (
                            <div className='mt-3 grid gap-5 rounded-lg border p-4 md:grid-cols-3'>
                                <Field label='SMTP 服务器' hint='留空按域名自动识别'>
                                    <Input
                                        placeholder='smtp.example.com'
                                        value={values.mail_host || ''}
                                        onChange={(event) => setValues({ ...values, mail_host: event.target.value })}
                                    />
                                </Field>
                                <Field label='端口' hint='0 表示自动'>
                                    <Input
                                        type='number'
                                        value={values.mail_port || '0'}
                                        onChange={(event) => setValues({ ...values, mail_port: event.target.value })}
                                    />
                                </Field>
                                <Field label='加密方式'>
                                    <Select
                                        value={values.mail_security || 'auto'}
                                        onValueChange={(value) => setValues({
                                            ...values,
                                            mail_security: value === 'auto' ? '' : value,
                                        })}
                                    >
                                        <SelectTrigger><SelectValue /></SelectTrigger>
                                        <SelectContent>
                                            <SelectItem value='auto'>自动</SelectItem>
                                            <SelectItem value='ssl'>SSL</SelectItem>
                                            <SelectItem value='starttls'>STARTTLS</SelectItem>
                                            <SelectItem value='none'>不加密</SelectItem>
                                        </SelectContent>
                                    </Select>
                                </Field>
                            </div>
                        ) : null}
                    </div>

                    <div className='grid gap-5 md:grid-cols-2'>
                        <Field
                            label='邮箱验证策略'
                            hint='强制：新注册账号必须点开验证邮件才能登录（无邮件配置时无法开启）'
                        >
                            <Select
                                value={values.email_verification || 'none'}
                                onValueChange={(value) => setValues({ ...values, email_verification: value })}
                            >
                                <SelectTrigger><SelectValue /></SelectTrigger>
                                <SelectContent>
                                    <SelectItem value='none'>不验证</SelectItem>
                                    <SelectItem value='optional'>可选（发信但不阻断登录）</SelectItem>
                                    <SelectItem value='mandatory'>强制验证</SelectItem>
                                </SelectContent>
                            </Select>
                        </Field>
                    </div>

                    <div className='flex justify-end'>
                        <Button onClick={save} disabled={saving}>
                            {saving ? '保存中…' : '保存'}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>测试发信</CardTitle>
                    <CardDescription>保存配置后先发一封测试邮件，确认授权码与网络都通。</CardDescription>
                </CardHeader>
                <CardContent>
                    <div className='flex flex-col gap-2 sm:flex-row'>
                        <Input
                            type='email'
                            placeholder='收件地址，例如 you@example.com'
                            value={testTo}
                            onChange={(event) => setTestTo(event.target.value)}
                            className='sm:max-w-sm'
                        />
                        <Button variant='outline' onClick={sendTest} disabled={sending}>
                            {sending ? '发送中…' : '发送测试邮件'}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <TemplateSection templates={templates} onReload={load} />
        </div>
    );
}

function TemplateSection({ templates, onReload }: { templates: MailTemplate[]; onReload: () => void }) {
    const [active, setActive] = useState(templates[0]?.key || 'verify');
    const [drafts, setDrafts] = useState<Record<string, { subject: string; body: string }>>({});
    const [preview, setPreview] = useState<{ subject: string; html: string } | null>(null);
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        if (!templates.some((item) => item.key === active) && templates[0]) {
            setActive(templates[0].key);
        }
    }, [templates, active]);

    const draftOf = (key: string) => {
        if (drafts[key]) return drafts[key];
        const found = templates.find((item) => item.key === key);
        return { subject: found?.subject || '', body: found?.body || '' };
    };

    const patch = (key: string, next: Partial<{ subject: string; body: string }>) => {
        setDrafts({ ...drafts, [key]: { ...draftOf(key), ...next } });
    };

    const save = async (key: string) => {
        setBusy(true);
        try {
            await adminApi.saveMailTemplate(key, draftOf(key));
            toast.success('模板已保存');
            onReload();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const reset = async (key: string) => {
        setBusy(true);
        try {
            await adminApi.resetMailTemplate(key);
            const nextDrafts = { ...drafts };
            delete nextDrafts[key];
            setDrafts(nextDrafts);
            toast.success('已恢复默认模板');
            onReload();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const doPreview = async (key: string) => {
        setBusy(true);
        try {
            setPreview(await adminApi.previewMailTemplate(key, draftOf(key)));
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    if (templates.length === 0) {
        return <Skeleton className='h-64 w-full rounded-xl' />;
    }

    return (
        <Card>
            <CardHeader>
                <CardTitle>邮件模板</CardTitle>
                <CardDescription>
                    正文是 HTML，支持 {'{{变量}}'} 插值；改完点保存即生效，可先预览再发。
                </CardDescription>
            </CardHeader>
            <CardContent>
                <Tabs value={active} onValueChange={setActive}>
                    <TabsList className='flex-wrap'>
                        {templates.map((item) => (
                            <TabsTrigger key={item.key} value={item.key}>{item.label}</TabsTrigger>
                        ))}
                    </TabsList>
                    {templates.map((item) => {
                        const draft = draftOf(item.key);
                        return (
                            <TabsContent key={item.key} value={item.key} className='mt-4 flex flex-col gap-4'>
                                <p className='text-sm text-muted-foreground'>{item.description}</p>
                                <div className='flex flex-wrap items-center gap-2'>
                                    <span className='text-xs text-muted-foreground'>可用变量：</span>
                                    {item.variables.map((variable) => (
                                        <Badge key={variable} variant='outline' className='font-mono text-xs'>
                                            {`{{${variable}}}`}
                                        </Badge>
                                    ))}
                                </div>
                                <Field label='主题'>
                                    <Input
                                        value={draft.subject}
                                        onChange={(event) => patch(item.key, { subject: event.target.value })}
                                    />
                                </Field>
                                <Field label='正文（HTML）'>
                                    <textarea
                                        spellCheck={false}
                                        className='min-h-[320px] w-full rounded-md border border-input bg-transparent px-3 py-2 font-mono text-xs shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50'
                                        value={draft.body}
                                        onChange={(event) => patch(item.key, { body: event.target.value })}
                                    />
                                </Field>
                                <div className='flex flex-wrap justify-end gap-2'>
                                    <Button variant='ghost' disabled={busy} onClick={() => reset(item.key)}>
                                        恢复默认
                                    </Button>
                                    <Button variant='outline' disabled={busy} onClick={() => doPreview(item.key)}>
                                        预览
                                    </Button>
                                    <Button disabled={busy} onClick={() => save(item.key)}>
                                        保存模板
                                    </Button>
                                </div>
                            </TabsContent>
                        );
                    })}
                </Tabs>
            </CardContent>

            <Dialog open={Boolean(preview)} onOpenChange={(open) => { if (!open) setPreview(null); }}>
                <DialogContent className='max-w-3xl'>
                    <DialogHeader>
                        <DialogTitle>邮件预览</DialogTitle>
                        <DialogDescription>{preview?.subject}</DialogDescription>
                    </DialogHeader>
                    <iframe
                        title='邮件预览'
                        className='h-[420px] w-full rounded-lg border bg-white'
                        srcDoc={preview?.html || ''}
                    />
                </DialogContent>
            </Dialog>
        </Card>
    );
}
