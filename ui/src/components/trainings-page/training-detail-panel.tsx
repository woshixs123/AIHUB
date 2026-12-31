import React, { useRef, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useInView } from 'react-intersection-observer';
import Tabs from 'antd/lib/tabs';
import Space from 'antd/lib/space';
import Progress from 'antd/lib/progress';
import Text from 'antd/lib/typography/Text';
import { Row, Col } from 'antd/lib/grid';
import dayjs from 'dayjs';
import { getCore } from 'cvat-core-wrapper';
import i18n from 'i18n';
import { subscribe } from '../../live';
import ProjectTopBar from 'components/project-page/top-bar';
import DetailsComponent from 'components/project-page/details';
import { formatDuration, phaseLabel, TrainingActions, useTrainingMenu } from './training-item';
import { TrainingCurves, isActive } from './types';

const TrainingCurvesComponent = React.lazy(() => import('./training-curves'));
const core = getCore();

interface Props extends TrainingActions {
    userId: number;
    onRename: (name: string) => void;
}

export default function TrainingDetailPanel(props: Readonly<Props>): JSX.Element {
    const { run, canManage, onRename } = props;
    const { t } = useTranslation();
    const { dropdown, assign } = useTrainingMenu(props);
    const curvesLoading = <div className='cvat-training-curves-empty'><Text type='secondary'>{t('Loading…')}</Text></div>;
    const [curves, setCurves] = useState<TrainingCurves | null>(null);
    const [log, setLog] = useState<string | null>(null);
    const active = isActive(run);
    const [visible, setVisible] = useState(!document.hidden);
    const [tab, setTab] = useState('peaks');
    const { ref: tabsRef, inView } = useInView();
    const showCurves = visible && inView && tab === 'curves';
    const showLog = visible && inView && tab === 'log';
    const logBox = useRef<HTMLPreElement>(null);
    const follow = useRef(active);
    const partialEscape = useRef('');
    const lastWasCR = useRef(false);
    const cursor = useRef<{ offset: number; generation: string } | null>(null);
    const finalLogLoaded = useRef(false);
    const finalCurvesLoaded = useRef(false);

    useEffect(() => {
        const update = (): void => setVisible(!document.hidden);
        document.addEventListener('visibilitychange', update);
        return () => document.removeEventListener('visibilitychange', update);
    }, []);

    useEffect(() => {
        if (!showCurves || finalCurvesLoaded.current) return undefined;
        const controller = new AbortController();
        const refresh = async (): Promise<void> => {
            try {
                const res = await core.server.request(`/api/trainings/${run.id}/metrics`, {
                    signal: controller.signal,
                }) as { data: TrainingCurves };
                if (!controller.signal.aborted) {
                    setCurves(res.data);
                    finalCurvesLoaded.current = !active;
                }
            } catch {
                // Keep the previous chart until the next epoch or resume.
            }
        };
        void refresh();
        return () => controller.abort();
    }, [run.id, run.metrics?.epoch, active, showCurves]);

    useEffect(() => {
        const box = logBox.current;
        if (showLog && box && follow.current) box.scrollTop = box.scrollHeight;
    }, [log, showLog]);

    useEffect(() => {
        if (!showLog || finalLogLoaded.current) return undefined;
        type Chunk = {
            kind: string; text: string; generation: string; offset: number;
            reset: boolean; start: number; has_more: boolean;
        };
        const base = '/api/trainings/' + run.id;
        const controller = new AbortController();
        let flushTimer: number | undefined;
        let retryTimer: number | undefined;
        let pending = '';
        let replace = false;
        let loading = false;
        let again = false;
        const flush = (): void => {
            window.clearTimeout(flushTimer);
            flushTimer = undefined;
            const addition = pending;
            pending = '';
            const reset = replace;
            replace = false;
            if (!reset && !addition) return;
            setLog((previous) => {
                const lines = ((reset ? '' : previous ?? '') + addition).split('\n').slice(-1000).join('\n');
                const bytes = new TextEncoder().encode(lines);
                if (bytes.length <= 524288) return lines;
                let start = bytes.length - 524288;
                while ((bytes[start] & 192) === 128) start += 1;
                return new TextDecoder().decode(bytes.slice(start));
            });
        };
        const accept = (chunk: Chunk): void => {
            if (chunk.reset) {
                replace = true;
                pending = cursor.current?.generation ?
                    i18n.t('Log rotated. Reloaded the latest lines.') + '\n' : '';
            }
            // Keep the server's byte cursor intact. ANSI erase/color sequences and CRLF
            // may straddle two log events, even when the user switches tabs in between.
            const raw = (chunk.reset ? '' : partialEscape.current) + chunk.text;
            const suffix = raw.match(/(?:\x1b(?:\[[0-?]*[ -/]*)?|\x9b[0-?]*[ -/]*)$/)?.[0] ?? '';
            partialEscape.current = suffix.slice(0, 128);
            const text = raw.slice(0, raw.length - suffix.length)
                .replace(/(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]/g, '');
            const content = !chunk.reset && lastWasCR.current && text.startsWith('\n') ? text.slice(1) : text;
            if (text || chunk.reset) lastWasCR.current = text.endsWith('\r');
            pending = (pending + content.replace(/\r\n?/g, '\n')).slice(-524288);
            cursor.current = { generation: chunk.generation, offset: chunk.offset };
            if (flushTimer === undefined) flushTimer = window.setTimeout(flush, 150);
        };
        const catchUp = async (): Promise<void> => {
            if (document.hidden || controller.signal.aborted) return;
            window.clearTimeout(retryTimer);
            retryTimer = undefined;
            if (loading) { again = true; return; }
            loading = true;
            try {
                do {
                    again = false;
                    const query = cursor.current ?
                        '?offset=' + cursor.current.offset + '&generation=' + encodeURIComponent(cursor.current.generation) : '';
                    const { data } = await core.server.request(base + '/log/tail' + query, {
                        signal: controller.signal,
                    }) as { data: Chunk };
                    if (controller.signal.aborted || document.hidden) return;
                    accept(data);
                    if (!active && !data.has_more) {
                        finalLogLoaded.current = true;
                        flush();
                    }
                    again = again || data.has_more;
                } while (again && !document.hidden);
            } catch (error) {
                if (controller.signal.aborted || document.hidden) return;
                retryTimer = window.setTimeout(catchUp, 5000);
                if (!cursor.current) {
                    setLog(i18n.t('Failed to read the log: {{error}}', { error: (error as Error).message }));
                }
            } finally {
                loading = false;
            }
        };
        const onChunk = (chunk: Chunk): void => {
            if (chunk.kind === 'revoked' || chunk.kind === 'deleted') {
                controller.abort();
                pending = '';
                cursor.current = null;
                setLog('');
                return;
            }
            if (document.hidden && chunk.kind === 'log') return;
            if (chunk.kind === 'end') {
                if (loading) again = true;
                flush();
            }
            if (chunk.kind !== 'log') return;
            if (loading) { again = true; return; }
            if (cursor.current?.generation && (chunk.start == null ||
                (!chunk.reset && (chunk.start !== cursor.current.offset || chunk.generation !== cursor.current.generation)))) {
                catchUp();
            } else accept(chunk);
        };
        const unsubscribe = active ? subscribe<Chunk>(base + '/logs/stream', props.userId, onChunk, catchUp) : undefined;
        void catchUp();
        return () => {
            window.clearTimeout(retryTimer);
            unsubscribe?.();
            controller.abort();
            flush();
        };
    }, [run.id, active, showLog, props.userId]);

    const date = dayjs(run.created_at).format(i18n.language.startsWith('zh') ? 'YYYY-MM-DD HH:mm' : 'MMMM Do YYYY, HH:mm');
    const description = run.owner?.username ?
        t('Training #{{id}} created by {{owner}} on {{date}}', { id: run.id, owner: run.owner.username, date }) :
        t('Training #{{id}} created on {{date}}', { id: run.id, date });
    const epoch = (run.metrics?.epoch as number | undefined) ?? 0;
    const totalEpochs = (run.metrics?.epochs as number | undefined) ?? run.config.epochs ?? 0;
    const cls = run.config.task === 'classify';
    const map50 = cls ? run.metrics?.top1 : run.metrics?.mAP50;
    const map5095 = cls ? run.metrics?.top5 : run.metrics?.['mAP50-95'];

    const resources = [
        ['gpu_pct', t('GPU utilization')], ['vram_used', t('GPU memory')],
        ['gpu_temp', t('GPU temperature')], ['cpu_pct', t('CPU usage')],
        ['ram_used', t('System memory')],
    ];
    const info: [label: string, value: string | JSX.Element, span?: number][] = [
        [t('Project'), run.project_name || (run.project_id ? t('Project #{{id}}', { id: run.project_id }) : '—')],
        [t('Base model'), run.base_model || '—'],
        [t('Task'), cls ? t('Classification') : run.config.task === 'pose' ? t('Pose estimation') : run.config.task === 'segment' ? t('Segment') :
            run.config.task === 'obb' ? t('Oriented boxes') : t('Detect')],
        [t('Settings'), t('{{epochs}} epochs · {{imgsz}}px · batch {{batch}}', {
            epochs: run.config.epochs ?? '?', imgsz: run.config.imgsz ?? '?', batch: run.config.batch ?? '?',
        })],
        [t('Validation split'), typeof run.config.val_split === 'number' ?
            Math.round(run.config.val_split * 100) + '%' : '—'],
        [t('Keep images without labels'), run.config.include_empty === false ? t('No') : t('Yes')],
        [t('Data'), t('{{frames}} frames · {{classes}} classes', {
            frames: run.config.frames ?? '?', classes: run.config.classes?.length ?? '?',
        })],
        [t('Duration'), formatDuration(run.duration_seconds)],
        [cls ? t('Top-1 accuracy') : 'mAP50', map50 == null ? '—' : Number(map50).toFixed(3)],
        [cls ? t('Top-5 accuracy') : 'mAP50-95', map5095 == null ? '—' : Number(map5095).toFixed(3)],
        [t('Epoch'), t('{{epoch}} / {{epochs}} epochs', { epoch, epochs: totalEpochs || '?' })],
        [t('Classes'), (run.config.classes ?? []).join(', ') || '—'],
    ];
    const storage = run.config.storage;
    if (storage?.image_count) {
        info.push([t('Hard-linked images'), String(storage.linked_images)],
            [t('Copied images'), String(storage.copied_images)],
            [t('Additional disk usage'), (storage.copied_image_bytes / 1048576).toFixed(2) + ' MiB']);
    }
    const args = Object.entries(run.train_args ?? {});
    if (args.length) {
        info.push([t('Advanced parameters'), (
            <Space size={[16, 4]} wrap>
                {args.map(([key, value]) => <Text key={key}>{key + '=' + String(value)}</Text>)}
            </Space>
        ), 24]);
    }
    const peaks = resources.filter(([key]) => run.resource_peaks?.[key]);
    const peakContent = peaks.length ? (
        <Space direction='vertical' size='middle' className='cvat-training-peaks'>
            <Row gutter={[24, 16]}>
                {peaks.map(([key, label]) => {
                    const peak = run.resource_peaks![key];
                    const value = key.endsWith('_used') ? (peak.value / 1048576).toFixed(0) + ' MiB' :
                        peak.value + (key === 'gpu_temp' ? ' °C' : '%');
                    return (
                        <Col key={key} xs={24} sm={12} lg={8}>
                            <Space direction='vertical' size={0}>
                                <Space><Text type='secondary'>{label}</Text><Text strong>{value}</Text></Space>
                                <Text type='secondary'>{dayjs(peak.at).format('YYYY-MM-DD HH:mm:ss')}</Text>
                            </Space>
                        </Col>
                    );
                })}
            </Row>
            <Text type='secondary'>{t('Includes SAM, auto-annotation and other GPU workloads.')}</Text>
        </Space>
    ) : <Text type='secondary'>{t('No data')}</Text>;

    return (
        <Row justify='center' align='top' className='cvat-project-page cvat-training-detail-page'>
            <Col xs={22} md={22} lg={18} xl={16} xxl={14}>
                <ProjectTopBar
                    backPath='/trainings'
                    backLabel={t('Back to trainings')}
                    dropdown={dropdown}
                />
                <DetailsComponent
                    name={run.name}
                    description={description}
                    onRename={canManage ? onRename : undefined}
                    assignee={run.assignee}
                    onAssign={assign}
                >
                    {active && (
                        <div className='cvat-training-info'>
                            <Text>{phaseLabel(run) || run.message || t('Training')}</Text>
                            <Progress percent={Math.round(run.progress * 100)} size='small' status='active' />
                        </div>
                    )}
                    {run.status === 'failed' && (
                        <div className='cvat-training-info'>
                            <Text type={run.cancelled ? 'secondary' : 'danger'}>
                                {run.cancelled ? t('Cancelled') : run.message || t('Failed')}
                            </Text>
                        </div>
                    )}
                    <Row className='cvat-training-fields' gutter={[24, 12]}>
                        {info.map(([label, value, span = 12]) => (
                            <Col key={label} xs={24} md={span}>
                                <Row wrap={false} gutter={12}>
                                    <Col flex='128px'><Text type='secondary'>{label}</Text></Col>
                                    <Col flex='auto'>{typeof value === 'string' ? <Text>{value}</Text> : value}</Col>
                                </Row>
                            </Col>
                        ))}
                    </Row>
                </DetailsComponent>
                <div className='cvat-project-details' ref={tabsRef}>
                    <Tabs
                        type='card'
                        activeKey={tab}
                        onChange={setTab}
                        items={[{
                            key: 'peaks',
                            label: t('Whole-GPU peaks during training'),
                            children: peakContent,
                        }, {
                            key: 'curves',
                            label: t('Curves'),
                            children: (
                                <React.Suspense fallback={curvesLoading}>
                                    {curves ? <TrainingCurvesComponent curves={curves} active={showCurves} /> : curvesLoading}
                                </React.Suspense>
                            ),
                        }, {
                            key: 'log',
                            label: t('Log'),
                            children: (
                                <pre
                                    className='cvat-training-log'
                                    ref={logBox}
                                    onScroll={({ currentTarget: box }) => {
                                        follow.current = box.scrollHeight - box.clientHeight - box.scrollTop < 24;
                                    }}
                                >
                                    {log === null ? t('Loading…') : log || t('(empty log)')}
                                </pre>
                            ),
                        }]}
                    />
                </div>
            </Col>
        </Row>
    );
}
