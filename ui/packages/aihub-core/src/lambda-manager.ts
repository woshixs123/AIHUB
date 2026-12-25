// Copyright (C) 2019-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import serverProxy from './server-proxy';
import { ArgumentError } from './exceptions';
import MLModel from './ml-model';
import {
    ModelKind, RQStatus, ShapeType, Source,
} from './enums';
import { SerializedCollection, SerializedShape, SerializedFunctionRequest } from './server-response-types';
import { mask2Rle } from './rle-utils';
import { t } from './i18n';

type InteractorShape = Pick<SerializedShape, 'group' | 'source' | 'attributes' | 'occluded' | 'rotation' | 'type'> & {
    points: Int32Array;
};

// This type is compatible with our SerializedCollection, however the client only supports it partly
// The idea behind is to let us extend it in the future by necessary
// And at the same type to keep compatibility with existing interactors by converting old type in runtime
// Also supported service "confidence" attribute in attributes list with "spec_id" equal to 0
export type InteractorResults = {
    shapes: InteractorShape[];
};

export interface MinimalShape {
    type: ShapeType;
    points: number[];
}

export interface TrackerResults {
    states: any[];
    shapes: MinimalShape[];
}

class LambdaManager {
    private listening: Record<number, {
        onUpdate: ((status: RQStatus, progress: number, message?: string) => void)[];
        timeout: number | null;
    }>;

    constructor() {
        this.listening = {};
    }

    async list(): Promise<{ models: MLModel[], count: number }> {
        const lambdaFunctions = await serverProxy.lambda.list();
        const models = [];

        for (const model of lambdaFunctions) {
            models.push(
                new MLModel({
                    ...model,
                }),
            );
        }

        return { models, count: lambdaFunctions.length };
    }

    async run(taskID: number, model: MLModel, args: any): Promise<SerializedFunctionRequest> {
        if (!Number.isInteger(taskID) || taskID < 0) {
            throw new ArgumentError(`Argument taskID must be a positive integer. Got "${taskID}"`);
        }

        if (!(model instanceof MLModel)) {
            throw new ArgumentError(
                `Argument model is expected to be an instance of MLModel class, but got ${typeof model}`,
            );
        }

        if (args && typeof args !== 'object') {
            throw new ArgumentError(`Argument args is expected to be an object, but got ${typeof model}`);
        }

        const body = {
            ...args,
            task: taskID,
            function: model.id,
        };

        return serverProxy.lambda.run(body);
    }

    /**
     * 删除模型（AIHUB 扩展）。上游 CVAT 没有这个入口，模型页的删除菜单是
     * 本项目新增的；系统自带模型由后端 403 兜底，这里只做参数校验。
     */
    async delete(model: MLModel): Promise<void> {
        if (!(model instanceof MLModel)) {
            throw new ArgumentError(
                `Argument model is expected to be an instance of MLModel class, but got ${typeof model}`,
            );
        }

        await serverProxy.lambda.delete(model.id);
    }

    async call(taskID, model, args): Promise<TrackerResults | InteractorResults | SerializedCollection> {
        if (!Number.isInteger(taskID) || taskID < 0) {
            throw new ArgumentError(`Argument taskID must be a positive integer. Got "${taskID}"`);
        }

        const { signal, ...params } = args;
        const result = await serverProxy.lambda.call(model.id, { ...params, task: taskID }, signal);

        if (model.kind === ModelKind.INTERACTOR && typeof result === 'object') {
            if ('mask' in result) {
                // wrap old interactor interfaces for backward compatibility
                const maskHeight = result.mask.length;
                const maskWidth = result.mask[0].length;
                let rle = mask2Rle(result.mask.flat());
                if (rle.length < 2) {
                    rle = [0, 0, 0, 0, 0];
                } else {
                    rle.push(0, 0, maskWidth - 1, maskHeight - 1);
                }
                return {
                    shapes: [{
                        points: Int32Array.from(rle),
                        group: 0,
                        source: Source.SEMI_AUTO,
                        attributes: [],
                        occluded: false,
                        rotation: 0,
                        type: ShapeType.MASK,
                    }],
                };
            }

            if (Array.isArray(result.shapes)) {
                // perhaps already returned object according to the new interface
                // in this case we just skip shapes which are not supported on client
                return {
                    shapes: (result as InteractorResults).shapes.map((item) => ({
                        points: Int32Array.from(item.points),
                        group: typeof item.group === 'number' ? item.group : 0,
                        source: Source.SEMI_AUTO,
                        attributes: Array.isArray(item.attributes) && item.attributes.every((attr) => {
                            if (typeof attr !== 'object') {
                                return false;
                            }
                            return typeof attr === 'object' &&
                                typeof attr.spec_id === 'number' &&
                                typeof attr.value === 'string';
                        }) ? item.attributes : [],
                        occluded: typeof item.occluded === 'boolean' ? item.occluded : false,
                        rotation: typeof item.rotation === 'number' ? item.rotation : 0,
                        type: item.type ?? ShapeType.MASK,
                    })).filter((item) => item.type === ShapeType.MASK),
                };
            }
        }

        return result;
    }

    async requests(): Promise<SerializedFunctionRequest[]> {
        const lambdaRequests = await serverProxy.lambda.requests();
        return lambdaRequests
            .filter((request) => [RQStatus.QUEUED, RQStatus.STARTED].includes(request.status));
    }

    async cancel(requestID): Promise<void> {
        if (typeof requestID !== 'string') {
            throw new ArgumentError(`Request id argument is required to be a string. But got ${requestID}`);
        }

        try {
            await serverProxy.lambda.cancel(requestID);
        } catch (error) {
            if (error.code !== 409) throw error;
        }
    }

    async listen(
        requestID: string,
        callback: (status: RQStatus, progress: number, message?: string) => void,
    ): Promise<void> {
        if (requestID in this.listening) {
            this.listening[requestID].onUpdate.push(callback);
            // already listening, avoid sending extra requests
            return;
        }

        const timeoutCallback = (): void => {
            serverProxy.lambda.status(requestID).then((response) => {
                const { status } = response;
                if (requestID in this.listening) {
                    // check it was not cancelled
                    const { onUpdate } = this.listening[requestID];
                    if ([RQStatus.QUEUED, RQStatus.STARTED].includes(status)) {
                        onUpdate.forEach((update) => update(status, response.progress || 0, response.cancel_requested ? response.message : undefined));
                        this.listening[requestID].timeout = window
                            .setTimeout(timeoutCallback, response.cancel_requested ? 500 : 2000);
                    } else {
                        delete this.listening[requestID];
                        if (status === RQStatus.FINISHED) {
                            onUpdate
                                .forEach((update) => update(status, response.progress ?? 100));
                        } else {
                            onUpdate
                                .forEach((update) => update(status, response.progress ?? 0, response.exc_info ?? ''));
                        }
                    }
                }
            }).catch((error) => {
                if (requestID in this.listening) {
                    const { onUpdate } = this.listening[requestID];
                    if ([403, 404, 410].includes(error?.code)) {
                        delete this.listening[requestID];
                        onUpdate.forEach((update) => update(RQStatus.UNAVAILABLE, 0));
                        return;
                    }
                    onUpdate
                        .forEach((update) => update(
                            RQStatus.UNKNOWN,
                            0,
                            t('Could not get a status of the request {{id}}. {{error}}', { id: requestID, error: error.toString() }),
                        ));
                }
                if (requestID in this.listening) {
                    this.listening[requestID].timeout = window.setTimeout(timeoutCallback, 5000);
                }
            });
        };

        this.listening[requestID] = {
            onUpdate: [callback],
            timeout: window.setTimeout(timeoutCallback),
        };
    }
}

export default new LambdaManager();
