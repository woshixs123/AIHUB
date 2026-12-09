// 邮件服务页。
//
// 核心变化（相对上一版）：不再让用户填 SMTP 五项，只要「邮箱地址 + 授权码」。
// 服务器/端口/加密方式由后端按域名推断（services/mailer.py 的 SMTP_PRESETS），
// 这里只把推断结果只读回显；自建服务器才需要展开「高级」手动覆盖。
//
// 页面语言与上游一致：h1 text-2xl font-bold + 副标题、Card 分组、表单用 Label + Input、
// 操作用 Button（默认 primary / variant=outline 次级）。
//
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。
// 邮件模板自 P5 起支持中英两份（docs/i18n-plan.md §4.9）：模板页签内再分「中文 / English」
// 两个语言页签，分别编辑 subject / body；后端按 mail_tpl_<name>_<locale>_* 存。

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import { Alert, AlertDescription, AlertTitle } from '@admin/components/ui/alert';
import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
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
import { markKey } from 'i18n/mark-key';

/**
 * i18n key（英文原文），渲染时 t() 现翻 —— 模块级常量不能存译文。
 * 渲染处是 t(SECURITY_LABEL[...])，markKey 让门禁能看到这些 key。
 */
const SECURITY_LABEL: Record<string, string> = {
    ssl: markKey('SSL'),
    starttls: markKey('STARTTLS'),
    none: markKey('No encryption'),
    '': markKey('Automatic'),
};

/** 模板语言档，与后端 mail_template.LOCALES 一致 */
const TEMPLATE_LOCALES = ['zh', 'en'] as const;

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
    const { t } = useTranslation();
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
            toast.success(t('Saved; the configuration takes effect immediately'));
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
            toast.success(t('Auth code saved'));
            onChanged();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setSaving(false);
        }
    };

    const sendTest = async () => {
        if (!testTo) {
            toast.error(t('Enter the recipient address first'));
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
            <h1 className='text-2xl font-bold tracking-tight'>{t('Mail service')}</h1>

            {overview.mail.configured ? (
                <Alert>
                    <AlertTitle>{t('Ready to send')}</AlertTitle>
                    <AlertDescription>
                        {t('{{address}} → {{host}}:{{port}} ({{security}})', {
                            address: overview.mail.address,
                            host: overview.mail.host,
                            port: overview.mail.port,
                            security: SECURITY_LABEL[overview.mail.security]
                                ? t(SECURITY_LABEL[overview.mail.security])
                                : overview.mail.security,
                        })}
                    </AlertDescription>
                </Alert>
            ) : (
                <Alert variant='destructive'>
                    <AlertTitle>{t('Not fully configured')}</AlertTitle>
                    <AlertDescription>
                        {t('Fill in both the email address and the auth code before sending mail.')}
                    </AlertDescription>
                </Alert>
            )}

            <Card>
                <CardHeader>
                    <CardTitle>{t('System mailbox')}</CardTitle>
                </CardHeader>
                <CardContent className='flex flex-col gap-5'>
                    <div className='grid gap-5 md:grid-cols-2'>
                        <Field
                            label={t('Email address')}
                            hint={t('Sender address; also the SMTP login account')}
                        >
                            <Input
                                type='email'
                                placeholder='notify@your-domain.com'
                                value={values.mail_address || ''}
                                onChange={(event) => setValues({ ...values, mail_address: event.target.value })}
                            />
                        </Field>
                        <Field
                            label={t('Sender name')}
                            hint={t('Sender display name shown to recipients')}
                        >
                            <Input
                                placeholder='AIHUB'
                                value={values.mail_from_name || ''}
                                onChange={(event) => setValues({ ...values, mail_from_name: event.target.value })}
                            />
                        </Field>
                    </div>

                    <Field
                        label={t('Auth code')}
                        hint={authCodeSet
                            ? t('Saved. Leave blank to keep it, or fill in to overwrite.')
                            : t('Not set')}
                    >
                        <div className='flex gap-2'>
                            <Input
                                type='password'
                                autoComplete='new-password'
                                placeholder={authCodeSet
                                    ? t('•••••••• (configured)')
                                    : t('Enter the mailbox auth code')}
                                onChange={(event) => setValues({ ...values, mail_auth_code: event.target.value })}
                            />
                            <Button
                                variant='outline'
                                disabled={!values.mail_auth_code || saving}
                                onClick={() => saveAuthCode(values.mail_auth_code)}
                            >
                                {t('Save auth code')}
                            </Button>
                        </div>
                    </Field>

                    {resolved.host ? (
                        <div className='flex flex-wrap items-center gap-2 rounded-lg border bg-muted/40 px-4 py-3 text-sm'>
                            <span className='text-muted-foreground'>{t('Detected automatically:')}</span>
                            <Badge variant='secondary' className='font-mono'>
                                {resolved.host}:{resolved.port}
                            </Badge>
                            <Badge variant='outline'>
                                {SECURITY_LABEL[resolved.security]
                                    ? t(SECURITY_LABEL[resolved.security])
                                    : resolved.security}
                            </Badge>
                            <span className='text-muted-foreground'>
                                {t('Login account {{username}}', { username: resolved.username })}
                            </span>
                        </div>
                    ) : null}

                    <div>
                        <Button variant='ghost' size='sm' onClick={() => setAdvancedOpen(!advancedOpen)}>
                            {advancedOpen
                                ? t('Hide advanced settings')
                                : t('Advanced settings (self-hosted mail server)')}
                        </Button>
                        {advancedOpen ? (
                            <div className='mt-3 grid gap-5 rounded-lg border p-4 md:grid-cols-3'>
                                <Field
                                    label={t('SMTP server')}
                                    hint={t('Leave blank to detect it from the domain')}
                                >
                                    <Input
                                        placeholder='smtp.example.com'
                                        value={values.mail_host || ''}
                                        onChange={(event) => setValues({ ...values, mail_host: event.target.value })}
                                    />
                                </Field>
                                <Field label={t('Port')} hint={t('0 means automatic')}>
                                    <Input
                                        type='number'
                                        value={values.mail_port || '0'}
                                        onChange={(event) => setValues({ ...values, mail_port: event.target.value })}
                                    />
                                </Field>
                                <Field label={t('Encryption')}>
                                    <Select
                                        value={values.mail_security || 'auto'}
                                        onValueChange={(value) => setValues({
                                            ...values,
                                            mail_security: value === 'auto' ? '' : value,
                                        })}
                                    >
                                        <SelectTrigger><SelectValue /></SelectTrigger>
                                        <SelectContent>
                                            <SelectItem value='auto'>{t('Automatic')}</SelectItem>
                                            <SelectItem value='ssl'>SSL</SelectItem>
                                            <SelectItem value='starttls'>STARTTLS</SelectItem>
                                            <SelectItem value='none'>{t('No encryption')}</SelectItem>
                                        </SelectContent>
                                    </Select>
                                </Field>
                            </div>
                        ) : null}
                    </div>

                    <div className='grid gap-5 md:grid-cols-2'>
                        <Field
                            label={t('Email verification policy')}
                            hint={t('Mandatory: new accounts must open the verification email before signing in '
                                + '(cannot be enabled without mail configuration)')}
                        >
                            <Select
                                value={values.email_verification || 'none'}
                                onValueChange={(value) => setValues({ ...values, email_verification: value })}
                            >
                                <SelectTrigger><SelectValue /></SelectTrigger>
                                <SelectContent>
                                    <SelectItem value='none'>{t('None')}</SelectItem>
                                    <SelectItem value='optional'>
                                        {t('Optional (send the email but do not block sign-in)')}
                                    </SelectItem>
                                    <SelectItem value='mandatory'>{t('Mandatory')}</SelectItem>
                                </SelectContent>
                            </Select>
                        </Field>
                    </div>

                    <div className='flex justify-end'>
                        <Button onClick={save} disabled={saving}>
                            {saving ? t('Saving...') : t('Save')}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Test sending')}</CardTitle>
                </CardHeader>
                <CardContent>
                    <div className='flex flex-col gap-2 sm:flex-row'>
                        <Input
                            type='email'
                            placeholder={t('Recipient address, e.g. you@example.com')}
                            value={testTo}
                            onChange={(event) => setTestTo(event.target.value)}
                            className='sm:max-w-sm'
                        />
                        <Button variant='outline' onClick={sendTest} disabled={sending}>
                            {sending ? t('Sending...') : t('Send test email')}
                        </Button>
                    </div>
                </CardContent>
            </Card>

            <TemplateSection templates={templates} onReload={load} />
        </div>
    );
}

function TemplateSection({ templates, onReload }: { templates: MailTemplate[]; onReload: () => void }) {
    const { t, i18n } = useTranslation();
    const language = (i18n.language || 'zh').startsWith('en') ? 'en' : 'zh';
    const [active, setActive] = useState(templates[0]?.key || 'verify');
    const [locale, setLocale] = useState<string>(language);
    // 草稿按「模板 + 语言档」存，切页签不丢未保存的改动
    const [drafts, setDrafts] = useState<Record<string, { subject: string; body: string }>>({});
    const [preview, setPreview] = useState<{ subject: string; html: string } | null>(null);
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        if (!templates.some((item) => item.key === active) && templates[0]) {
            setActive(templates[0].key);
        }
    }, [templates, active]);

    const draftKey = (key: string, loc: string) => `${key}:${loc}`;

    const draftOf = (key: string, loc: string) => {
        const cached = drafts[draftKey(key, loc)];
        if (cached) return cached;
        const found = templates.find((item) => item.key === key)?.locales?.[loc];
        return { subject: found?.subject || '', body: found?.body || '' };
    };

    const patch = (key: string, loc: string, next: Partial<{ subject: string; body: string }>) => {
        setDrafts({ ...drafts, [draftKey(key, loc)]: { ...draftOf(key, loc), ...next } });
    };

    const save = async (key: string, loc: string) => {
        setBusy(true);
        try {
            await adminApi.saveMailTemplate(key, loc, draftOf(key, loc));
            toast.success(t('Template saved'));
            onReload();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const reset = async (key: string, loc: string) => {
        setBusy(true);
        try {
            // 只重置当前语言档，另一份保持不动
            await adminApi.resetMailTemplate(key, loc);
            const nextDrafts = { ...drafts };
            delete nextDrafts[draftKey(key, loc)];
            setDrafts(nextDrafts);
            toast.success(t('Default template restored'));
            onReload();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const doPreview = async (key: string, loc: string) => {
        setBusy(true);
        try {
            setPreview(await adminApi.previewMailTemplate(key, loc, draftOf(key, loc)));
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
                <CardTitle>{t('Email templates')}</CardTitle>
            </CardHeader>
            <CardContent>
                <Tabs value={active} onValueChange={setActive}>
                    <TabsList className='flex-wrap'>
                        {templates.map((item) => (
                            <TabsTrigger key={item.key} value={item.key}>
                                {item.label[language] || item.label.zh || item.key}
                            </TabsTrigger>
                        ))}
                    </TabsList>
                    {templates.map((item) => {
                        const draft = draftOf(item.key, locale);
                        return (
                            <TabsContent key={item.key} value={item.key} className='mt-4 flex flex-col gap-4'>
                                <p className='text-sm text-muted-foreground'>
                                    {item.description[language] || item.description.zh}
                                </p>

                                {/* 语言档页签：中英两份分别编辑，切语言不影响另一份 */}
                                <Tabs value={locale} onValueChange={setLocale}>
                                    <TabsList>
                                        <TabsTrigger value='zh'>{'中文'}</TabsTrigger>
                                        <TabsTrigger value='en'>{'English'}</TabsTrigger>
                                    </TabsList>
                                </Tabs>

                                <div className='flex flex-wrap items-center gap-2'>
                                    <span className='text-xs text-muted-foreground'>
                                        {t('Available variables:')}
                                    </span>
                                    {item.variables.map((variable) => (
                                        <Badge key={variable} variant='outline' className='font-mono text-xs'>
                                            {`{{${variable}}}`}
                                        </Badge>
                                    ))}
                                </div>
                                <Field label={t('Subject')}>
                                    <Input
                                        value={draft.subject}
                                        onChange={(event) => patch(item.key, locale, { subject: event.target.value })}
                                    />
                                </Field>
                                <Field label={t('Body (HTML)')}>
                                    <textarea
                                        spellCheck={false}
                                        className='min-h-[320px] w-full rounded-md border border-input bg-transparent px-3 py-2 font-mono text-xs shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50'
                                        value={draft.body}
                                        onChange={(event) => patch(item.key, locale, { body: event.target.value })}
                                    />
                                </Field>
                                <div className='flex flex-wrap justify-end gap-2'>
                                    <Button variant='ghost' disabled={busy} onClick={() => reset(item.key, locale)}>
                                        {t('Reset to default')}
                                    </Button>
                                    <Button variant='outline' disabled={busy} onClick={() => doPreview(item.key, locale)}>
                                        {t('Preview')}
                                    </Button>
                                    <Button disabled={busy} onClick={() => save(item.key, locale)}>
                                        {t('Save template')}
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
                        <DialogTitle>{t('Email preview')}</DialogTitle>
                        <DialogDescription>{preview?.subject}</DialogDescription>
                    </DialogHeader>
                    <iframe
                        title={t('Email preview')}
                        className='h-[420px] w-full rounded-lg border bg-white'
                        srcDoc={preview?.html || ''}
                    />
                </DialogContent>
            </Dialog>
        </Card>
    );
}
