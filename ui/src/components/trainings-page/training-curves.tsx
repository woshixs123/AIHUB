// 训练曲线。用 chart.js 画（CVAT 上游 quality-control 的阈值策略图也是它，
// 已经在 package.json 里，不算引入新依赖）。
//
// 两条 y 轴：左轴是 mAP / precision / recall（0..1），右轴是 loss（量级完全不同，
// 放同一轴会把曲线压成一条直线）。

import React, { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import Text from 'antd/lib/typography/Text';
import { Chart } from 'chart.js/auto';
import { TrainingCurves } from './types';

interface Props {
    curves: TrainingCurves;
    /**
     * 当前页签是不是这一页。chart.js 在**隐藏**的容器里创建时拿到的尺寸是 0，
     * 于是画布只按创建那一刻的宽度铺开（表现为「曲线只画了一半 / 挤在一条窄带里」）。
     * 所以切到曲线页时要调一次 resize()。
     */
    active?: boolean;
}

const METRIC_SERIES: Array<{ key: string; labelKey: string; color: string }> = [
    { key: 'mAP50', labelKey: 'mAP50', color: '#1890ff' },
    { key: 'mAP50-95', labelKey: 'mAP50-95', color: '#722ed1' },
    { key: 'precision', labelKey: 'Precision', color: '#13c2c2' },
    { key: 'recall', labelKey: 'Recall', color: '#52c41a' },
];

const LOSS_SERIES: Array<{ key: string; labelKey: string; color: string }> = [
    { key: 'box_loss', labelKey: 'Box loss', color: '#fa8c16' },
    { key: 'cls_loss', labelKey: 'Class loss', color: '#fa541c' },
    { key: 'dfl_loss', labelKey: 'DFL loss', color: '#8c8c8c' },
    { key: 'seg_loss', labelKey: 'Seg loss', color: '#eb2f96' },
];

export default function TrainingCurvesComponent(props: Readonly<Props>): JSX.Element {
    const { curves, active = true } = props;
    const { t } = useTranslation();
    const canvasRef = useRef<HTMLCanvasElement>(null);
    const chartRef = useRef<Chart | null>(null);

    const hasData = curves.epochs.length > 0;

    // 页签从隐藏变为可见时重新量一次尺寸（原因见 Props.active 的注释）
    useEffect(() => {
        if (active) {
            chartRef.current?.resize();
        }
    }, [active]);

    useEffect(() => {
        if (!canvasRef.current || !hasData || !active || document.hidden) {
            return undefined;
        }
        const seriesOf = (key: string): (number | null)[] => curves.series[key] ?? [];

        const datasets = [
            ...METRIC_SERIES.filter((item) => seriesOf(item.key).some((value) => value != null)),
            ...LOSS_SERIES.filter((item) => seriesOf(item.key).some((value) => value != null)),
        ].map((item) => {
            const isLoss = item.key.endsWith('_loss');
            return {
                label: isLoss ? t(item.labelKey) : item.labelKey,
                data: seriesOf(item.key),
                borderColor: item.color,
                backgroundColor: item.color,
                borderWidth: 2,
                pointRadius: curves.epochs.length > 60 ? 0 : 2,
                tension: 0.25,
                spanGaps: true,
                yAxisID: isLoss ? 'y1' : 'y',
            };
        });

        if (chartRef.current) {
            chartRef.current.data.labels = curves.epochs.map(String);
            chartRef.current.data.datasets = datasets;
            chartRef.current.update('none');
            return undefined;
        }
        chartRef.current = new Chart(canvasRef.current, {
            type: 'line',
            data: {
                labels: curves.epochs.map((epoch) => `${epoch}`),
                datasets,
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { position: 'bottom', labels: { boxWidth: 12, usePointStyle: true } },
                    tooltip: { mode: 'index', intersect: false },
                },
                scales: {
                    x: {
                        title: { display: true, text: t('Epoch') },
                        ticks: { maxTicksLimit: 20 },
                    },
                    y: {
                        position: 'left',
                        beginAtZero: true,
                        title: { display: true, text: t('Metrics') },
                    },
                    y1: {
                        position: 'right',
                        beginAtZero: true,
                        grid: { drawOnChartArea: false },
                        title: { display: true, text: t('Loss') },
                    },
                },
            },
        });

        return undefined;
    }, [curves, hasData, active, t]);

    useEffect(() => () => {
        chartRef.current?.destroy();
        chartRef.current = null;
    }, [hasData, t]);

    if (!hasData) {
        return (
            <div className='cvat-training-curves-empty'>
                <Text type='secondary'>
                    {t('No curves yet: the training has not finished an epoch')}
                </Text>
            </div>
        );
    }

    return (
        <div className='cvat-training-curves'>
            <canvas ref={canvasRef} />
        </div>
    );
}
