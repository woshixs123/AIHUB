// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { ObjectState, ShapeType, getCore } from 'cvat-core-wrapper';
import config from 'config';
import TrackerMILAction from './annotations-actions/tracker-mil';

const core = getCore();

type OpenCVInterface = ReturnType<typeof core.opencv.createOpenCVInterface>;
export type IntelligentScissors = ReturnType<OpenCVInterface['segmentation']['intelligentScissorsFactory']>;

type OpenCVTrackingWrapper = OpenCVInterface['tracking'] & {
    trackerMIL: {
        model: () => ReturnType<OpenCVInterface['tracking']['trackerMIL']['model']>,
        name: string,
        description: string,
        kind: string,
    }
};
export type OpenCVTracker = OpenCVTrackingWrapper['trackerMIL'];

export class OpenCVWrapper {
    private initialized: boolean;
    private onProgress: ((percent: number) => void) | null;
    private injectionProcess: Promise<void> | null;
    private cvInterface: OpenCVInterface | null;

    public constructor() {
        this.initialized = false;
        this.onProgress = null;
        this.injectionProcess = null;
        this.cvInterface = null;
    }

    private getCVInterface(): OpenCVInterface {
        if (!this.cvInterface) {
            throw new Error('OpenCV is not initialized. Please call initialize() method first.');
        }
        return this.cvInterface;
    }

    private async inject(): Promise<void> {
        let cacheStore: Cache | null = null;
        try {
            const CACHE_NAME = 'cached_assets';
            cacheStore = 'caches' in window ? await caches?.open(CACHE_NAME) : null;
        } catch (_) {
            // cache not available, do nothing
        }

        // 缓存 key 带版本号。踩过的坑：静态资源没配好时 fetch 拿到的是 SPA 的
        // index.html（HTTP 200），这份 HTML 被原样写进了 Cache Storage；之后即使
        // 资源修好了，浏览器也一直命中它，`new Function('<html>')` 报
        // "Unexpected token '<'"。换 key 让坏条目失效，再校验内容兜底。
        const OPENCV_URL = `${config.OPENCV_PATH}?v=2`;

        // 不到 1KB 或去掉空白后以 '<' 开头，基本可以断定是 HTML 回退页
        const isHtml = (data: Uint8Array): boolean => {
            const head = new TextDecoder('utf-8').decode(data.subarray(0, 1024)).trimStart();
            return data.length < 1024 || head.startsWith('<');
        };

        let bytes: Uint8Array | null = null;

        const cachedResponse = await cacheStore?.match(OPENCV_URL);
        if (cachedResponse) {
            bytes = new Uint8Array(await cachedResponse.arrayBuffer());
            if (isHtml(bytes)) {
                // 缓存里是坏的（历史上把 HTML 当过脚本），删掉重新拉
                await cacheStore?.delete(OPENCV_URL);
                bytes = null;
            } else {
                this.onProgress?.(100);
            }
        }

        if (!bytes) {
            // no-store：绕过浏览器 HTTP 缓存，避免又拿到那份 index.html
            const response = await fetch(OPENCV_URL, { cache: 'no-store' });

            if (!response.ok) {
                throw new Error(`Could not fetch data from the server: ${response.status} ${response.statusText}`);
            }

            const contentLengthHeader = response.headers.get('Content-Length');
            const contentLength = contentLengthHeader ? Number(contentLengthHeader) : 0;
            let received = false;
            let receivedLength = 0;

            if (response.body === null) {
                throw new Error('Unexpected response body');
            }

            const reader = response.body.getReader();
            const chunks: Uint8Array[] = [];
            while (!received) {
                const { done, value } = await reader.read();
                received = done;

                if (value instanceof Uint8Array) {
                    chunks.push(value);
                    receivedLength += value.length;

                    // Cypress workaround: content-length is always zero in cypress, it is done optional here
                    // Just progress bar will be disabled
                    const percentage = contentLength ? (receivedLength * 100) / contentLength : 0;
                    this.onProgress?.(+percentage.toFixed(0));
                }
            }

            let offset = 0;
            bytes = new Uint8Array(receivedLength);
            for (const chunk of chunks) {
                bytes.set(chunk, offset);
                offset += chunk.length;
            }

            if (isHtml(bytes)) {
                const contentType = response.headers.get('Content-Type') ?? 'unknown';
                throw new Error(
                    `OpenCV 资源返回的不是脚本（Content-Type: ${contentType}，URL: ${OPENCV_URL}），`
                    + `请检查 ${config.OPENCV_PATH} 的静态资源映射`,
                );
            }

            if (cacheStore) {
                try {
                    // content may be gzip-encoded, but we store decoded version
                    // so, need to remove irrelevant headers
                    const headers = new Headers(response.headers);
                    headers.delete('Content-Encoding');
                    headers.delete('Content-Length');
                    headers.set('Content-Length', bytes.length.toString());
                    const cachedResult = new Response(bytes.slice(), { headers });
                    await cacheStore.put(OPENCV_URL, cachedResult);
                } catch (_) {
                    // could not write to cache, but ok, do nothing
                }
            }
        }

        const decodedScript = new TextDecoder('utf-8').decode(bytes);
        await new Promise<void>((resolve, reject) => {
            (window as any).Module = {
                onRuntimeInitialized: () => {
                    delete (window as any).Module;
                    resolve();
                },
            };

            try {
                // Inject OpenCV to DOM
                // eslint-disable-next-line @typescript-eslint/no-implied-eval
                const OpenCVConstructor = new Function(decodedScript);
                OpenCVConstructor();
            } catch (error: unknown) {
                delete (window as any).Module;
                reject(new Error(`初始化错误：${error instanceof Error ? error.message : '未知'}`));
            }
        });

        this.cvInterface = core.opencv.createOpenCVInterface((window as any).cv);
    }

    public async initialize(onProgress: (percent: number) => void): Promise<void> {
        if (this.initialized) {
            return;
        }

        this.onProgress = onProgress;
        this.injectionProcess = this.injectionProcess ?? this.inject();

        try {
            await this.injectionProcess;
        } finally {
            this.onProgress = null;
            this.injectionProcess = null;
        }

        this.initialized = true;
    }

    public get isInitialized(): boolean {
        return this.initialized;
    }

    public get initializationInProgress(): boolean {
        return !!this.injectionProcess;
    }

    public get mat(): OpenCVInterface['mat'] {
        return this.getCVInterface().mat;
    }

    public get matVector(): OpenCVInterface['matVector'] {
        return this.getCVInterface().matVector;
    }

    public get contours(): OpenCVInterface['contours'] {
        return this.getCVInterface().contours;
    }

    public get enums(): OpenCVInterface['enums'] {
        return this.getCVInterface().enums;
    }

    public getContoursFromStateSync = (
        state: { points: Int32Array; shapeType: ShapeType },
    ): [number, number][][] => {
        if (state.shapeType === ShapeType.MASK) {
            const { length } = state.points;
            const left = state.points[length - 4];
            const top = state.points[length - 3];
            const right = state.points[length - 2];
            const bottom = state.points[length - 1];
            const width = right - left + 1;
            const height = bottom - top + 1;

            const mask = core.utils.rle2Mask(state.points.subarray(0, -4), width, height);
            const src = this.mat.fromData(width, height, this.enums.MatType.CV_8UC1, mask);

            try {
                const contours = this.contours.findContours(src);
                if (contours.length) {
                    return contours.map((contour) => contour.map((val) => (
                        [val[0] + left, val[1] + top]
                    )));
                }
                throw new Error('Empty contour received from state');
            } finally {
                src.delete();
            }
        }

        throw new Error(`Not implemented getContour for ${state.shapeType}`);
    };

    public getContoursFromState = async (
        state: { points: Int32Array; shapeType: ShapeType },
    ): Promise<[number, number][][]> => {
        if (!this.isInitialized) {
            try {
                await this.initialize(() => {});
            } catch (error: any) {
                throw new Error('Could not initialize OpenCV');
            }
        }

        return this.getContoursFromStateSync(state);
    };

    public getContourFromState = async (state: ObjectState): Promise<[number, number][]> => {
        const contours = await this.getContoursFromState({
            points: Int32Array.from(state.points!),
            shapeType: state.shapeType,
        });
        return contours.length > 1 ? this.contours.convexHull(contours) : contours[0];
    };

    public get segmentation(): OpenCVInterface['segmentation'] {
        return this.getCVInterface().segmentation;
    }

    public get imgproc(): OpenCVInterface['imgproc'] {
        return this.getCVInterface().imgproc;
    }

    public get utils(): OpenCVInterface['utils'] {
        return this.getCVInterface().utils;
    }

    public get tracking(): OpenCVTrackingWrapper {
        return {
            trackerMIL: {
                model: () => this.getCVInterface().tracking.trackerMIL.model(),
                name: 'TrackerMIL',
                description: '轻量级客户端算法，适用于跟踪简单对象',
                kind: 'opencv_tracker_mil',
            },
        };
    }
}

const openCVWrapper = new OpenCVWrapper();
await core.actions.register(new TrackerMILAction(openCVWrapper));
export default openCVWrapper;
