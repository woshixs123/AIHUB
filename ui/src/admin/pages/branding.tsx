// 站点与品牌页。
// 对应 CVAT 的 LOGO_FILENAME（静态常量）→ AIHUB 改成运行时替换：
//   1. 站点名称/短名/副标题/描述（about 接口直接读这些值）
//   2. 导航栏 logo（/api/server/logo）与浏览器标签页图标（/api/server/favicon）
// 上传接口沿用 CVAT 契约端点，删除覆盖文件即恢复出厂资源。
// i18n: 上游无对应（本项目新增）——本目录英文文案均为自撰。

import { useEffect, useRef, useState } from 'react';
import { RotateCcw, Upload } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';

import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
    CardHeader,
    CardTitle,
} from '@admin/components/ui/card';
import { Input } from '@admin/components/ui/input';
import { Label } from '@admin/components/ui/label';
import { type AdminBranding, type AdminOverview, type AdminSettings, adminApi } from '../api';
import { markKey } from 'i18n/mark-key';

interface Props {
    overview: AdminOverview;
}

interface FieldProps {
    label: string;
    hint?: string;
    value: string;
    onChange: (value: string) => void;
    multiline?: boolean;
}

function Field({ label, hint, value, onChange, multiline }: FieldProps) {
    return (
        <div className='flex flex-col gap-2'>
            <Label>{label}</Label>
            {multiline ? (
                <textarea
                    className='min-h-[96px] w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50'
                    value={value}
                    onChange={(event) => onChange(event.target.value)}
                />
            ) : (
                <Input value={value} onChange={(event) => onChange(event.target.value)} />
            )}
            {hint ? <p className='text-xs text-muted-foreground'>{hint}</p> : null}
        </div>
    );
}

export default function BrandingPage({ overview }: Props) {
    const { t } = useTranslation();
    const [site, setSite] = useState({
        site_name: overview.app_name,
        site_short_name: '',
        site_subtitle: '',
        site_description: '',
    });
    const [branding, setBranding] = useState<AdminBranding | null>(null);
    const [saving, setSaving] = useState(false);
    const [busy, setBusy] = useState(false);
    const logoInput = useRef<HTMLInputElement>(null);
    const faviconInput = useRef<HTMLInputElement>(null);

    const load = async () => {
        try {
            const [settings, data]: [AdminSettings, AdminBranding] = await Promise.all([
                adminApi.settings(),
                adminApi.branding(),
            ]);
            setSite({
                site_name: String(settings.values.site_name || ''),
                site_short_name: String(settings.values.site_short_name || ''),
                site_subtitle: String(settings.values.site_subtitle || ''),
                site_description: String(settings.values.site_description || ''),
            });
            setBranding(data);
        } catch (err) {
            toast.error((err as Error).message);
        }
    };

    useEffect(() => {
        load();
    }, []);

    const saveSite = async () => {
        setSaving(true);
        try {
            await adminApi.saveSettings(site);
            toast.success(t('Site information saved; refresh the page to see it'));
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setSaving(false);
        }
    };

    const upload = async (kind: 'logo' | 'favicon', file: File) => {
        setBusy(true);
        try {
            await adminApi.uploadBranding(kind, file);
            toast.success(t('{{asset}} updated', { asset: t(kind === 'logo' ? markKey('Logo') : markKey('Favicon')) }));
            await load();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const reset = async (kind: 'logo' | 'favicon') => {
        setBusy(true);
        try {
            await adminApi.resetBranding(kind);
            toast.success(t('Default assets restored'));
            await load();
        } catch (err) {
            toast.error((err as Error).message);
        } finally {
            setBusy(false);
        }
    };

    const assetCard = (
        kind: 'logo' | 'favicon',
        title: string,
        url: string,
        custom: boolean,
        inputRef: React.RefObject<HTMLInputElement>,
    ) => (
        <Card>
            <CardHeader>
                <CardTitle className='flex items-center gap-2'>
                    {title}
                    <Badge variant={custom ? 'default' : 'outline'}>
                        {custom ? t('Custom') : t('Default')}
                    </Badge>
                </CardTitle>
            </CardHeader>
            <CardContent className='flex flex-col gap-4'>
                <div className='flex h-24 items-center justify-center rounded-lg border bg-muted/40 p-4'>
                    <img
                        src={url}
                        alt={title}
                        className={kind === 'logo' ? 'max-h-12 w-auto' : 'size-12'}
                    />
                </div>
                <input
                    ref={inputRef}
                    type='file'
                    accept='.svg,.png,.ico'
                    className='hidden'
                    onChange={(event) => {
                        const file = event.target.files?.[0];
                        if (file) upload(kind, file);
                        event.target.value = '';
                    }}
                />
                <div className='flex gap-2'>
                    <Button variant='outline' disabled={busy} onClick={() => inputRef.current?.click()}>
                        <Upload />
                        {t('Upload')}
                    </Button>
                    <Button variant='ghost' disabled={busy || !custom} onClick={() => reset(kind)}>
                        <RotateCcw />
                        {t('Reset to default')}
                    </Button>
                </div>
                <p className='text-xs text-muted-foreground'>
                    {t('SVG / PNG / ICO, up to 2 MB.')}
                </p>
            </CardContent>
        </Card>
    );

    return (
        <div className='flex flex-col gap-6'>
            <h1 className='text-2xl font-bold tracking-tight'>{t('Site & branding')}</h1>

            <div className='grid gap-4 lg:grid-cols-2'>
                {assetCard(
                    'logo',
                    t('Navigation logo'),
                    branding?.logo_url || '/static/logo.svg',
                    Boolean(branding?.logo_custom),
                    logoInput,
                )}
                {assetCard(
                    'favicon',
                    t('Browser tab icon'),
                    branding?.favicon_url || '/api/server/favicon',
                    Boolean(branding?.favicon_custom),
                    faviconInput,
                )}
            </div>

            <Card>
                <CardHeader>
                    <CardTitle>{t('Site information')}</CardTitle>
                </CardHeader>
                <CardContent className='flex flex-col gap-5'>
                    <div className='grid gap-5 md:grid-cols-2'>
                        <Field
                            label={t('Full site name')}
                            hint={t('Used in the browser tab title and the page header.')}
                            value={site.site_name}
                            onChange={(value) => setSite({ ...site, site_name: value })}
                        />
                        <Field
                            label={t('Short site name')}
                            hint={t('Used in short places such as email subjects.')}
                            value={site.site_short_name}
                            onChange={(value) => setSite({ ...site, site_short_name: value })}
                        />
                    </div>
                    <Field
                        label={t('Subtitle')}
                        value={site.site_subtitle}
                        onChange={(value) => setSite({ ...site, site_subtitle: value })}
                    />
                    <Field
                        label={t('Site description')}
                        multiline
                        value={site.site_description}
                        onChange={(value) => setSite({ ...site, site_description: value })}
                    />
                    <div className='flex justify-end'>
                        <Button onClick={saveSite} disabled={saving}>
                            {saving ? t('Saving...') : t('Save site information')}
                        </Button>
                    </div>
                </CardContent>
            </Card>
        </div>
    );
}
