// 站点与品牌页。
// 对应 CVAT 的 LOGO_FILENAME（静态常量）→ AIHUB 改成运行时替换：
//   1. 站点名称/短名/副标题/描述（about 接口直接读这些值）
//   2. 导航栏 logo（/api/server/logo）与浏览器标签页图标（/api/server/favicon）
// 上传接口沿用 CVAT 契约端点，删除覆盖文件即恢复出厂资源。

import { useEffect, useRef, useState } from 'react';
import { RotateCcw, Upload } from 'lucide-react';
import { toast } from 'sonner';

import { Badge } from '@admin/components/ui/badge';
import { Button } from '@admin/components/ui/button';
import {
    Card,
    CardContent,
    CardDescription,
    CardHeader,
    CardTitle,
} from '@admin/components/ui/card';
import { Input } from '@admin/components/ui/input';
import { Label } from '@admin/components/ui/label';
import { type AdminBranding, type AdminOverview, type AdminSettings, adminApi } from '../api';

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
            toast.success('站点信息已保存，刷新页面即可看到');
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
            toast.success(`${kind === 'logo' ? 'Logo' : '站点图标'}已更新`);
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
            toast.success('已恢复默认资源');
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
        description: string,
        url: string,
        custom: boolean,
        inputRef: React.RefObject<HTMLInputElement>,
    ) => (
        <Card>
            <CardHeader>
                <CardTitle className='flex items-center gap-2'>
                    {title}
                    <Badge variant={custom ? 'default' : 'outline'}>{custom ? '自定义' : '默认'}</Badge>
                </CardTitle>
                <CardDescription>{description}</CardDescription>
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
                        上传
                    </Button>
                    <Button variant='ghost' disabled={busy || !custom} onClick={() => reset(kind)}>
                        <RotateCcw />
                        恢复默认
                    </Button>
                </div>
                <p className='text-xs text-muted-foreground'>支持 SVG / PNG / ICO，不超过 2 MB。</p>
            </CardContent>
        </Card>
    );

    return (
        <div className='flex flex-col gap-6'>
            <div>
                <h1 className='text-2xl font-bold tracking-tight'>站点与品牌</h1>
                <p className='text-muted-foreground'>
                    站点名称与描述会出现在登录页、页头与邮件里；Logo 与图标即时生效。
                </p>
            </div>

            <div className='grid gap-4 lg:grid-cols-2'>
                {assetCard(
                    'logo',
                    '导航栏 Logo',
                    '对应 CVAT 的 LOGO_FILENAME，替换后页头与后台侧栏同时生效。',
                    branding?.logo_url || '/static/logo.svg',
                    Boolean(branding?.logo_custom),
                    logoInput,
                )}
                {assetCard(
                    'favicon',
                    '浏览器标签页图标',
                    '浏览器标签页与收藏夹显示的小图标。',
                    branding?.favicon_url || '/api/server/favicon',
                    Boolean(branding?.favicon_custom),
                    faviconInput,
                )}
            </div>

            <Card>
                <CardHeader>
                    <CardTitle>站点信息</CardTitle>
                    <CardDescription>这些值由 /api/server/about 下发给前端。</CardDescription>
                </CardHeader>
                <CardContent className='flex flex-col gap-5'>
                    <div className='grid gap-5 md:grid-cols-2'>
                        <Field
                            label='站点全称'
                            hint='浏览器标签页标题与页头使用'
                            value={site.site_name}
                            onChange={(value) => setSite({ ...site, site_name: value })}
                        />
                        <Field
                            label='站点短名'
                            hint='邮件标题等短场景使用'
                            value={site.site_short_name}
                            onChange={(value) => setSite({ ...site, site_short_name: value })}
                        />
                    </div>
                    <Field
                        label='副标题'
                        value={site.site_subtitle}
                        onChange={(value) => setSite({ ...site, site_subtitle: value })}
                    />
                    <Field
                        label='站点描述'
                        multiline
                        value={site.site_description}
                        onChange={(value) => setSite({ ...site, site_description: value })}
                    />
                    <div className='flex justify-end'>
                        <Button onClick={saveSite} disabled={saving}>
                            {saving ? '保存中…' : '保存站点信息'}
                        </Button>
                    </div>
                </CardContent>
            </Card>
        </div>
    );
}
