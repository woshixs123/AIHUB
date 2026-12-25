// 导入模型弹窗（.onnx / .pt）。逻辑沿用改造前的 trainings-page.tsx，只是拆成组件。

import React, { useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import Modal from 'antd/lib/modal';
import Input from 'antd/lib/input';
import Text from 'antd/lib/typography/Text';
import Space from 'antd/lib/space';
import message from 'antd/lib/message';
import { getCore } from 'cvat-core-wrapper';

const core = getCore();

interface Props {
    open: boolean;
    onClose: (result: 'canceled' | 'imported') => void;
}

export default function ImportModelModal({ open, onClose }: Readonly<Props>): JSX.Element | null {
    // Each opening owns its files and name. Closing must discard the entire selection.
    return open ? <ImportModelForm onClose={onClose} /> : null;
}

function ImportModelForm({ onClose }: Pick<Props, 'onClose'>): JSX.Element {
    const { t } = useTranslation();
    const [name, setName] = useState('');
    const [file, setFile] = useState<File | null>(null);
    const [cover, setCover] = useState<File | null>(null);
    const [importing, setImporting] = useState(false);

    const submit = useCallback(async () => {
        if (!file) {
            message.warning(t('Please select a .onnx or .pt weights file'));
            return;
        }
        setImporting(true);
        try {
            const form = new FormData();
            form.append('file', file);
            form.append('name', name.trim());
            if (cover) {
                form.append('cover', cover);
            }
            const created = await core.server.request('/api/models', {
                method: 'POST',
                data: form,
            }) as { data?: { name?: string; labels?: string[] } };
            const labels = created.data?.labels ?? [];
            message.success(
                t('Imported "{{name}}": {{count}} classes.', {
                    name: created.data?.name ?? '',
                    count: labels.length,
                }) + t('You can use it in Actions → Automatic annotation on the tasks page'),
            );
            onClose('imported');
        } catch (error) {
            message.error(t('Failed to import: {{error}}', { error: (error as Error).message }));
        } finally {
            setImporting(false);
        }
    }, [file, cover, name, onClose, t]);

    return (
        <Modal
            title={t('Import model')}
            open
            okText={importing ? t('Importing…') : t('Import')}
            cancelText={t('Cancel')}
            confirmLoading={importing}
            onOk={submit}
            onCancel={() => { if (!importing) onClose('canceled'); }}
            cancelButtonProps={{ disabled: importing }}
            closable={!importing}
            maskClosable={!importing}
            keyboard={!importing}
        >
            <Space direction='vertical' size={12} style={{ width: '100%' }}>
                <div>
                    <Text strong>{t('Weights file')}</Text>
                    <div style={{ marginTop: 4 }}>
                        <input
                            type='file'
                            accept='.onnx,.pt'
                            disabled={importing}
                            onChange={(event) => {
                                const picked = event.target.files?.[0] ?? null;
                                setFile(picked);
                                if (!name && picked) {
                                    setName(picked.name.replace(/\.[^.]+$/, ''));
                                }
                            }}
                        />
                    </div>
                    <Text type='secondary'>
                        {t('Supports .onnx and .pt exported by Ultralytics, '
                            + 'class names are read from the weights metadata.')}
                    </Text>
                </div>
                <div>
                    <Text strong>{t('Name')}</Text>
                    <Input
                        style={{ marginTop: 4 }}
                        placeholder={t('Leave empty to use the file name')}
                        value={name}
                        disabled={importing}
                        onChange={(event) => setName(event.target.value)}
                    />
                </div>
                <div>
                    <Text strong>{t('Cover (optional)')}</Text>
                    <div style={{ marginTop: 4 }}>
                        <input
                            type='file'
                            accept='.png,.jpg,.jpeg,.webp'
                            disabled={importing}
                            onChange={(event) => setCover(event.target.files?.[0] ?? null)}
                        />
                    </div>
                    <Text type='secondary'>
                        {t('Cover image of the model page card, 3:2 and at least 720px wide is recommended, '
                            + 'a gray placeholder is shown if omitted.')}
                    </Text>
                </div>
            </Space>
        </Modal>
    );
}
