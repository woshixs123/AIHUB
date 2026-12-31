// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import React, { ReactPortal } from 'react';
import ReactDOM from 'react-dom';
import { connect } from 'react-redux';
import Icon, {
    EnvironmentFilled,
    EnvironmentOutlined,
    LoadingOutlined,
    QuestionCircleOutlined,
} from '@ant-design/icons';
import Popover from 'antd/lib/popover';
import Select from 'antd/lib/select';
import Button from 'antd/lib/button';
import Modal from 'antd/lib/modal';
import Text from 'antd/lib/typography/Text';
import Tabs from 'antd/lib/tabs';
import { Row, Col } from 'antd/lib/grid';
import notification from 'antd/lib/notification';
import message from 'antd/lib/message';
import Switch from 'antd/lib/switch';
import lodash from 'lodash';

import { AIToolsIcon } from 'icons';
import { Canvas, convertShapesForInteractor, InteractionResult } from 'cvat-canvas-wrapper';
import {
    getCore, Label, MLModel, ObjectState, ObjectType, ShapeType, Job,
    MinimalShape, InteractorResults, TrackerResults,
} from 'cvat-core-wrapper';
import openCVWrapper from 'utils/opencv-wrapper/opencv-wrapper';
import {
    CombinedState, ActiveControl, ToolsBlockerState, PluginComponent,
} from 'reducers';
import {
    interactWithCanvas,
    switchNavigationBlocked as switchNavigationBlockedAction,
    fetchAnnotationsAsync,
    updateAnnotationsAsync,
    createAnnotationsAsync,
} from 'actions/annotation-actions';
import RegionInput, { type RegionOfInterest } from 'components/model-runner-modal/region-of-interest-input';
import ModelSelectorDropdownContent from 'components/model-runner-modal/model-selector-dropdown-content';
import DetectorRunner, { AnnotateTaskRequestBody } from 'components/model-runner-modal/detector-runner';
import LabelSelector from 'components/label-selector/label-selector';
import CVATTooltip from 'components/common/cvat-tooltip';
import CVATMarkdown from 'components/common/cvat-markdown';

import ApproximationAccuracy from 'components/annotation-page/standard-workspace/controls-side-bar/approximation-accuracy';
import ConfidenceThreshold from 'components/annotation-page/standard-workspace/controls-side-bar/confidence-threshold';
import { switchToolsBlockerState } from 'actions/settings-actions';
import withVisibilityHandling from './handle-popover-visibility';
import ToolsTooltips from './interactor-tooltips';
import i18n from 'i18n';

interface StateToProps {
    canvasInstance: Canvas;
    labels: Label[];
    states: ObjectState[];
    activeLabelID: number | null;
    jobInstance: Job;
    isActivated: boolean;
    frame: number;
    frameWidth: number;
    frameHeight: number;
    interactors: MLModel[];
    detectors: MLModel[];
    trackers: MLModel[];
    curZOrder: number;
    defaultApproxPolyAccuracy: number;
    toolsBlockerState: ToolsBlockerState;
    frameIsDeleted: boolean;
    interactorExtras: PluginComponent[];
}

interface DispatchToProps {
    updateAnnotations: (states: ObjectState[]) => Promise<void>;
    createAnnotations: (states: ObjectState[]) => void;
    fetchAnnotations: () => void;
    onInteractionStart: typeof interactWithCanvas;
    onSwitchToolsBlockerState: typeof switchToolsBlockerState;
    switchNavigationBlocked: typeof switchNavigationBlockedAction;
}

const MIN_SUPPORTED_INTERACTOR_VERSION = 2;
const core = getCore();
const CustomPopover = withVisibilityHandling(Popover, 'tools-control');
const startWithBoxStorageItem = 'startInteractingWithBox';

function mapStateToProps(state: CombinedState): StateToProps {
    const {
        annotation: {
            job: { instance: jobInstance, labels },
            canvas: { instance: canvasInstance, activeControl },
            player: {
                frame: { number: frame, data: { deleted: frameIsDeleted, width: frameWidth, height: frameHeight } },
            },
            annotations: {
                zLayer: { cur: curZOrder },
                states,
            },
            drawing: { activeLabelID },
        },
        models: {
            interactors, detectors, trackers,
        },
        settings: {
            workspace: { toolsBlockerState, defaultApproxPolyAccuracy },
        },
        plugins: {
            components: {
                aiTools: {
                    interactors: {
                        extras: interactorExtras,
                    },
                },
            },
        },
    } = state;

    return {
        interactors,
        detectors,
        trackers,
        isActivated: activeControl === ActiveControl.AI_TOOLS,
        activeLabelID,
        labels,
        states,
        canvasInstance: canvasInstance as Canvas,
        jobInstance: jobInstance as Job,
        frame, frameWidth, frameHeight,
        curZOrder,
        defaultApproxPolyAccuracy,
        toolsBlockerState,
        frameIsDeleted,
        interactorExtras,
    };
}

const mapDispatchToProps = {
    onInteractionStart: interactWithCanvas,
    updateAnnotations: updateAnnotationsAsync,
    createAnnotations: createAnnotationsAsync,
    fetchAnnotations: fetchAnnotationsAsync,
    onSwitchToolsBlockerState: switchToolsBlockerState,
    switchNavigationBlocked: switchNavigationBlockedAction,
};

type Props = StateToProps & DispatchToProps;
interface TrackedShape {
    clientID: number;
    serverlessState: any;
    shapePoints: number[];
    trackerModel: MLModel;
}

interface State {
    activeTab?: string;
    toolsPopoverVisible: boolean;
    interactorRegionOfInterest: RegionOfInterest | null;
    detectorRegionOfInterest: RegionOfInterest | null;
    invalidRegion: boolean;
    regionRevision: number;
    activeInteractor: MLModel | null;
    activeLabelID: number | null;
    activeTracker: MLModel | null;
    startInteractingWithBox: boolean;
    convertMasksToPolygons: boolean;
    trackedShapes: TrackedShape[];
    fetching: boolean;
    interactorResponseReceived: boolean;
    showConfidenceControl: boolean;
    approxPolyAccuracy: number;
    thresholdValue: number;
    mode: 'detection' | 'interaction' | 'tracking';
    portals: React.ReactPortal[];
}

type DetectorResults = Extract<Awaited<ReturnType<typeof core.lambda.call>>, { version: number }>;

function trackedRectangleMapper(shape: MinimalShape): MinimalShape {
    return {
        type: ShapeType.RECTANGLE,
        points: shape.points.reduce(
            (acc: number[], value: number, index: number): number[] => {
                if (index % 2) {
                // y
                    acc[1] = Math.min(acc[1], value);
                    acc[3] = Math.max(acc[3], value);
                } else {
                // x
                    acc[0] = Math.min(acc[0], value);
                    acc[2] = Math.max(acc[2], value);
                }
                return acc;
            },
            [Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER, Number.MIN_SAFE_INTEGER, Number.MIN_SAFE_INTEGER],
        ),
    };
}

function registerPlugin(): (callback: null | (() => void)) => void {
    let onTrigger: null | (() => void) = null;
    const listener = {
        name: i18n.t('Remove annotations listener'),
        description: i18n.t('Tracker needs to know when annotations is reset in the job'),
        cvat: {
            classes: {
                Job: {
                    prototype: {
                        annotations: {
                            clear: {
                                leave(self: any, result: any) {
                                    if (typeof onTrigger === 'function') {
                                        onTrigger();
                                    }
                                    return result;
                                },
                            },
                        },
                    },
                },
            },
        },
    };

    core.plugins.register(listener);

    return (callback: null | (() => void)) => {
        onTrigger = callback;
    };
}

const onRemoveAnnotations = registerPlugin();

export class ToolsControlComponent extends React.PureComponent<Props, State> {
    private interaction: {
        id: string | null;
        isAborted: boolean;
        latestPostponedEvent: Event | null;
        latestResponse: {
            rle: Int32Array;
            maskOutlines: number[][];
            points: [number, number][];
            approximatedPoints: [number, number][];
            confidence: number;
        }[];
        latestRequest: null | {
            interactor: MLModel;
            data: {
                frame: number;
                neg_points: number[][];
                pos_points: number[][];
                obj_bbox: number[][];
                roi?: RegionOfInterest;
            };
        } | null;
        closeFetchingMessage: (() => void) | null;
        noShapesMessage: (() => void) | null;
    };

    public constructor(props: Props) {
        super(props);

        const supportedTrackers = this.getSupportedTrackers();

        this.state = {
            toolsPopoverVisible: false,
            interactorRegionOfInterest: null,
            detectorRegionOfInterest: null,
            invalidRegion: false,
            regionRevision: 0,
            convertMasksToPolygons: false,
            startInteractingWithBox: (localStorage.getItem(startWithBoxStorageItem) ?? 'true') === 'true',
            activeInteractor: props.interactors.length ? props.interactors[0] : null,
            activeTracker: supportedTrackers.length ? supportedTrackers[0] : null,
            activeLabelID: props.labels.find((label) => label.id === props.activeLabelID)?.id ??
                props.labels[0]?.id ?? null,
            approxPolyAccuracy: props.defaultApproxPolyAccuracy,
            thresholdValue: 0.5,
            trackedShapes: [],
            fetching: false,
            interactorResponseReceived: false,
            showConfidenceControl: false,
            mode: 'interaction',
            portals: [],
        };

        this.interaction = {
            id: null,
            isAborted: false,
            latestPostponedEvent: null,
            latestResponse: [],
            latestRequest: null,
            closeFetchingMessage: null,
            noShapesMessage: null,
        };
    }

    private detection?: AbortController;

    private cancelDetection = (): void => {
        if (this.detection) {
            this.detection.abort();
            this.detection = undefined;
            this.setState({ fetching: false });
        }
    };

    public componentDidMount(): void {
        const { canvasInstance } = this.props;
        onRemoveAnnotations(() => {
            this.setState({ trackedShapes: [] });
        });

        this.setState({
            portals: this.collectTrackerPortals(),
        });

        canvasInstance.html().addEventListener('canvas.interacted', this.interactionListener);
        canvasInstance.html().addEventListener('canvas.canceled', this.cancelListener);
    }

    public componentDidUpdate(prevProps: Props, prevState: State): void {
        if (this.props.jobInstance.id !== prevProps.jobInstance.id ||
            (prevProps.isActivated && !this.props.isActivated)) {
            this.setState((state) => ({
                interactorRegionOfInterest: null, invalidRegion: false, regionRevision: state.regionRevision + 1,
                detectorRegionOfInterest: this.props.jobInstance.id === prevProps.jobInstance.id ?
                    state.detectorRegionOfInterest : null,
            }));
        }
        if (this.props.frame !== prevProps.frame || this.props.jobInstance !== prevProps.jobInstance) {
            this.cancelDetection();
        }
        const {
            isActivated, defaultApproxPolyAccuracy, states, toolsBlockerState,
        } = this.props;
        const {
            approxPolyAccuracy, mode, activeTracker, thresholdValue,
        } = this.state;

        const { interactors, labels, trackers } = this.props;
        if (prevProps.interactors !== interactors || prevProps.trackers !== trackers ||
            prevProps.labels !== labels) {
            const supported = this.getSupportedTrackers();
            this.setState((state) => ({
                activeInteractor: interactors.find((model) => model.id === state.activeInteractor?.id) ??
                    interactors[0] ?? null,
                activeTracker: supported.find((model) => model.id === state.activeTracker?.id) ??
                    supported[0] ?? null,
                activeLabelID: labels.find((label) => label.id === state.activeLabelID)?.id ??
                    labels[0]?.id ?? null,
            }));
        }

        if (prevProps.states !== states || prevState.activeTracker !== activeTracker) {
            this.setState({
                portals: this.collectTrackerPortals(),
            });
        }

        if (prevProps.isActivated && !isActivated) {
            window.removeEventListener('contextmenu', this.contextmenuDisabler);

            // hide interaction messages if exists
            for (const messageCallback of ['closeFetchingMessage', 'noShapesMessage'] as const) {
                if (this.interaction[messageCallback]) {
                    this.interaction[messageCallback]?.();
                    this.interaction[messageCallback] = null;
                }
            }
        } else if (!prevProps.isActivated && isActivated) {
            // reset flags when start interaction/tracking
            this.interaction = {
                id: null,
                isAborted: false,
                latestPostponedEvent: null,
                latestResponse: [],
                latestRequest: null,
                closeFetchingMessage: null,
                noShapesMessage: null,
            };

            this.setState({
                approxPolyAccuracy: defaultApproxPolyAccuracy,
                interactorResponseReceived: false,
                showConfidenceControl: false,
            });
            window.addEventListener('contextmenu', this.contextmenuDisabler);
        }

        if (
            prevProps.toolsBlockerState.algorithmsLocked &&
            !toolsBlockerState.algorithmsLocked &&
            isActivated && mode === 'interaction' && this.interaction.latestPostponedEvent
        ) {
            this.onInteraction(this.interaction.latestPostponedEvent);
        }

        if (prevState.thresholdValue !== thresholdValue) {
            if (isActivated && mode === 'interaction') {
                this.drawIntermediateShapesOnCanvas();
            }
        }

        if (prevState.approxPolyAccuracy !== approxPolyAccuracy) {
            if (isActivated && mode === 'interaction') {
                this.interaction.latestResponse.forEach(({ points }, idx) => {
                    const approximated = this.approximateResponsePoints(points);
                    this.interaction.latestResponse[idx].approximatedPoints = approximated;
                });

                this.drawIntermediateShapesOnCanvas();
            }
        }

        this.checkTrackedStates(prevProps);
    }

    public componentWillUnmount(): void {
        this.detection?.abort();
        this.detection = undefined;
        const { canvasInstance } = this.props;
        onRemoveAnnotations(null);
        canvasInstance.html().removeEventListener('canvas.interacted', this.interactionListener);
        canvasInstance.html().removeEventListener('canvas.canceled', this.cancelListener);
    }

    private getSupportedTrackers(): MLModel[] {
        const { trackers } = this.props;
        return trackers.filter((tracker) => tracker.supportedShapeTypes?.includes(ShapeType.RECTANGLE));
    }

    private contextmenuDisabler = (e: MouseEvent): void => {
        if (
            e.target &&
            (e.target as Element).classList &&
            (e.target as Element).classList.toString().includes('ant-modal')
        ) {
            e.preventDefault();
        }
    };

    private cancelListener = async (): Promise<void> => {
        if (this.detection) return this.cancelDetection();
        const { fetching } = this.state;
        if (fetching) {
            // user pressed ESC
            this.setState({ fetching: false });
            this.interaction.isAborted = true;
        }
    };

    private runInteractionRequest = async (interactionId: string): Promise<void> => {
        const { jobInstance } = this.props;
        const { activeInteractor, fetching } = this.state;

        const { id, latestRequest } = this.interaction;
        if (id !== interactionId || !latestRequest || fetching) {
            // id !== interactionId: request not relevant anymore (new session has started)
            // !latestRequest: nothing to process
            // fetching: another request is already running
            return;
        }

        const { interactor, data } = latestRequest;
        this.interaction.latestRequest = null;

        try {
            this.interaction.closeFetchingMessage = message.loading({
                content: i18n.t('Waiting for a response from {{activeInteractor__name}}', { activeInteractor__name: activeInteractor?.name }),
                duration: 0,
                className: 'cvat-tracking-notice',
            });

            try {
                // run server request
                this.setState({ fetching: true });

                await this.initializeOpenCV();
                const response = await core.lambda.call(
                    jobInstance.taskId,
                    interactor,
                    { ...data, job: jobInstance.id },
                ) as InteractorResults;

                if (this.interaction.id !== interactionId || this.interaction.isAborted) {
                    // new interaction session or the session is aborted
                    return;
                }

                const latestResponse: ToolsControlComponent['interaction']['latestResponse'] = [];
                let showConfidenceControl = false;
                for (const item of response.shapes) {
                    const contours = this.receiveContoursFromMask(item.points);
                    const polygonPoints = contours.find((contour) => contour.length >= 3);
                    if (!polygonPoints) {
                        continue;
                    }

                    const approximated = this.approximateResponsePoints(polygonPoints);
                    const confidenceAttr = item.attributes.find((attr) => attr.spec_id === 0);
                    const confidence = confidenceAttr ? +confidenceAttr.value : 1;
                    showConfidenceControl = showConfidenceControl || !!confidenceAttr;
                    latestResponse.push({
                        rle: item.points,
                        maskOutlines: contours.map((contour) => contour.flat()),
                        points: polygonPoints,
                        approximatedPoints: approximated,
                        confidence,
                    });
                }

                this.interaction.latestResponse = latestResponse;
                this.setState({
                    interactorResponseReceived: !!latestResponse.length,
                    showConfidenceControl,
                });
            } finally {
                if (this.interaction.id === interactionId) {
                    this.interaction.closeFetchingMessage?.();
                    this.interaction.closeFetchingMessage = null;
                }

                this.setState({ fetching: false });
            }

            this.drawIntermediateShapesOnCanvas();
            setTimeout(() => this.runInteractionRequest(interactionId));
        } catch (error: any) {
            if (this.interaction.id !== interactionId || this.interaction.isAborted) {
                return;
            }
            this.interaction.latestRequest = null;
            this.interaction.latestResponse = [];
            this.interaction.latestPostponedEvent = null;
            this.setState({ interactorResponseReceived: false, showConfidenceControl: false });
            this.drawIntermediateShapesOnCanvas(false);
            notification.error({
                description: <CVATMarkdown>{error.message}</CVATMarkdown>,
                message: i18n.t('Interaction error occurred'),
                duration: null,
            });
        }
    };

    private onInteraction = (e: Event): void => {
        const { frame, isActivated } = this.props;
        const { activeInteractor } = this.state;

        if (!isActivated) {
            return;
        }

        if (!this.interaction.id) {
            this.interaction.id = lodash.uniqueId('interaction_');
        }

        const { shapes } = (e as CustomEvent).detail;
        const interactor = activeInteractor as MLModel;
        const boxes = convertShapesForInteractor(shapes, 'rectangle', 'positive');
        const posPoints = convertShapesForInteractor(shapes, 'points', 'positive');
        const negPoints = convertShapesForInteractor(shapes, 'points', 'negative');
        this.interaction.latestRequest = {
            interactor,
            data: {
                frame,
                obj_bbox: boxes,
                ...(this.state.interactorRegionOfInterest ? { roi: this.state.interactorRegionOfInterest } : {}),
                pos_points: posPoints,
                neg_points: negPoints,
            },
        };

        this.runInteractionRequest(this.interaction.id);
    };

    private onTracking = async (e: Event): Promise<void> => {
        const { trackedShapes, activeTracker, activeLabelID } = this.state;
        const {
            isActivated, jobInstance, frame, curZOrder, fetchAnnotations,
        } = this.props;

        if (!isActivated || !activeLabelID) {
            return;
        }

        const [label] = jobInstance.labels.filter((_label: any): boolean => _label.id === activeLabelID);

        const { finished } = (e as CustomEvent).detail;
        if (!finished) {
            return;
        }

        // TODO: support more rectangles at the same time
        // OR: drop this tracking method

        try {
            const { points } = (e as CustomEvent).detail.shapes[0];
            const state = new core.classes.ObjectState({
                shapeType: ShapeType.RECTANGLE,
                objectType: ObjectType.TRACK,
                source: core.enums.Source.SEMI_AUTO,
                zOrder: curZOrder,
                label,
                points,
                frame,
                occluded: false,
                attributes: {},
                descriptions: [i18n.t('Trackable ({{trackerName}})', { trackerName: activeTracker?.name })],
            });

            const [clientID] = await jobInstance.annotations.put([state]);
            this.setState({
                trackedShapes: [
                    ...trackedShapes,
                    {
                        clientID,
                        serverlessState: null,
                        shapePoints: points,
                        trackerModel: activeTracker as MLModel,
                    },
                ],
            });

            // update annotations on a canvas
            fetchAnnotations();
        } catch (error: any) {
            notification.error({
                description: <CVATMarkdown>{error.message}</CVATMarkdown>,
                message: i18n.t('Tracking error occurred'),
                duration: null,
            });
        }
    };

    private interactionListener = async (e: Event): Promise<void> => {
        const { toolsBlockerState, isActivated, canvasInstance } = this.props;
        const { activeInteractor, mode } = this.state;

        if (!isActivated || !activeInteractor) {
            return;
        }

        if (mode === 'interaction') {
            const { shapes, finished } = (e as CustomEvent<{ shapes: InteractionResult[], finished: boolean }>).detail;

            if (finished) {
                // make an object from current result
                // do not make one more request
                // prevent future requests if possible
                this.interaction.isAborted = true;
                this.interaction.latestRequest = null;
                this.constructFromLatestResponse();
            } else {
                const isRectangleRequired = activeInteractor!.params.canvas.startWithBox === true;
                const minPosPoints = activeInteractor!.params.canvas.minPosVertices ?? 0;
                const minNegPoints = activeInteractor!.params.canvas.minNegVertices ?? 0;

                const boxes = convertShapesForInteractor(shapes, 'rectangle', 'positive');
                const posPoints = convertShapesForInteractor(shapes, 'points', 'positive');
                const negPoints = convertShapesForInteractor(shapes, 'points', 'negative');

                if (isRectangleRequired && !boxes.length) {
                    // there should be at least one box to proceed
                    canvasInstance.interact({
                        enabled: true,
                        command: 'draw_box',
                        settings: { crosshair: true },
                    });
                    return;
                }

                // auto-switch to points when something is already drawn
                canvasInstance.interact({
                    enabled: true,
                    command: 'draw_points',
                    settings: { crosshair: false },
                });

                if (posPoints.length < minPosPoints || negPoints.length < minNegPoints) {
                    // there should be enough points to proceed
                    return;
                }

                // request data is enough, but it is postponed
                if (toolsBlockerState.algorithmsLocked) {
                    this.interaction.latestPostponedEvent = e;
                    return;
                }

                this.onInteraction(e);
            }
        }

        if (mode === 'tracking') {
            this.onTracking(e);
        }
    };

    private setActiveInteractor = (value: MLModel['id']): void => {
        const { interactors } = this.props;
        const interactor = interactors.find((model) => model.id === value);
        if (!interactor) return;

        if (interactor.version < MIN_SUPPORTED_INTERACTOR_VERSION) {
            notification.warning({
                // i18n: 上游无对应（本项目新增）
                message: i18n.t('Interactor API is outdated'),
                // i18n: 上游无对应（本项目新增）
                description: i18n.t('You may want to consider updating the serverless functions'),
            });
        }

        this.setState({
            activeInteractor: interactor,
        });
    };

    private setActiveTracker = (value: MLModel['id']): void => {
        const { trackers } = this.props;
        this.setState({
            activeTracker: trackers.find((tracker) => tracker.id === value) ?? null,
        });
    };

    private drawIntermediateShapesOnCanvas(showEmptyMessage = true): void {
        const { canvasInstance } = this.props;
        const { convertMasksToPolygons, thresholdValue } = this.state;
        const shapesToBeDrawn = this.interaction.latestResponse
            .filter(({ confidence }) => typeof confidence !== 'number' || confidence >= thresholdValue)
            .filter(({ approximatedPoints }) => !convertMasksToPolygons || approximatedPoints.length >= 3)
            .map(({ rle, approximatedPoints, maskOutlines }) => ({
                shapeType: convertMasksToPolygons ? ShapeType.POLYGON : ShapeType.MASK,
                points: convertMasksToPolygons ? approximatedPoints.flat() : rle,
                maskOutlines: convertMasksToPolygons ? undefined : maskOutlines,
            }));

        canvasInstance.interact({
            enabled: true,
            command: 'put_shapes',
            payload: {
                shapes: shapesToBeDrawn,
            },
        });

        if (!shapesToBeDrawn.length && showEmptyMessage) {
            if (!this.interaction.noShapesMessage) {
                this.interaction.noShapesMessage = message.info({
                    content: i18n.t('No shapes to display'),
                    duration: 0,
                });
            }
        } else if (this.interaction.noShapesMessage) {
            this.interaction.noShapesMessage();
            this.interaction.noShapesMessage = null;
        }
    }

    private collectTrackerPortals(): React.ReactPortal[] {
        const { states, fetchAnnotations } = this.props;
        const { trackedShapes, activeTracker } = this.state;

        const trackedClientIDs = trackedShapes.map((trackedShape: TrackedShape) => trackedShape.clientID);
        const portals = !activeTracker ?
            [] :
            states
                .filter((objectState) => objectState.objectType === 'track' && objectState.shapeType === 'rectangle')
                .map((objectState: any): React.ReactPortal | null => {
                    const { clientID } = objectState;
                    const selectorID = `#cvat-objects-sidebar-state-item-${clientID}`;
                    let targetElement = window.document.querySelector(
                        `${selectorID} .cvat-object-item-button-prev-keyframe`,
                    ) as HTMLElement;

                    const isTracked = trackedClientIDs.includes(clientID);
                    if (targetElement) {
                        targetElement = targetElement.parentElement?.parentElement as HTMLElement;
                        return ReactDOM.createPortal(
                            <Col>
                                {isTracked ? (
                                    <CVATTooltip overlay={i18n.t('Disable tracking')}>
                                        <EnvironmentFilled
                                            onClick={() => {
                                                const filteredStates = trackedShapes.filter(
                                                    (trackedShape: TrackedShape) => trackedShape.clientID !== clientID,
                                                );
                                                /* eslint no-param-reassign: ["error", { "props": false }] */
                                                objectState.descriptions = [];
                                                objectState.save().then(() => {
                                                    this.setState({
                                                        trackedShapes: filteredStates,
                                                    });
                                                    fetchAnnotations();
                                                });
                                            }}
                                        />
                                    </CVATTooltip>
                                ) : (
                                    <CVATTooltip overlay={i18n.t('Enable tracking using {{trackerName}}', { trackerName: activeTracker.name })}>
                                        <EnvironmentOutlined
                                            onClick={() => {
                                                objectState.descriptions = [i18n.t('Trackable ({{trackerName}})', { trackerName: activeTracker.name })];
                                                objectState.keyframe = true;
                                                objectState.save().then(() => {
                                                    this.setState({
                                                        trackedShapes: [
                                                            ...trackedShapes,
                                                            {
                                                                clientID,
                                                                serverlessState: null,
                                                                shapePoints: objectState.points,
                                                                trackerModel: activeTracker,
                                                            },
                                                        ],
                                                    });
                                                    fetchAnnotations();
                                                });
                                            }}
                                        />
                                    </CVATTooltip>
                                )}
                            </Col>,
                            targetElement,
                        );
                    }

                    return null;
                })
                .filter((portal: ReactPortal | null) => portal !== null);

        return portals as React.ReactPortal[];
    }

    private async checkTrackedStates(prevProps: Props): Promise<void> {
        const {
            frame,
            jobInstance,
            states: objectStates,
            trackers,
            fetchAnnotations,
            switchNavigationBlocked,
        } = this.props;
        const { trackedShapes } = this.state;
        let withServerRequest = false;

        type AccumulatorType = {
            // These maps are indexed by tracker ID.
            stateful: Map<string | number, {
                clientIDs: number[];
                states: any[];
                shapes: MinimalShape[];
            }>;
            stateless: Map<string | number, {
                clientIDs: number[];
                shapes: MinimalShape[];
            }>;
        };

        if (prevProps.frame !== frame && trackedShapes.length) {
            // 1. find all trackable objects on the current frame
            // 2. divide them into two groups: with relevant state, without relevant state
            const trackingData = trackedShapes.reduce<AccumulatorType>(
                (acc: AccumulatorType, trackedShape: TrackedShape): AccumulatorType => {
                    const {
                        serverlessState, shapePoints, clientID, trackerModel,
                    } = trackedShape;
                    const clientState = objectStates.find((_state): boolean => _state.clientID === clientID);
                    const keyframes = clientState?.keyframes;

                    if (
                        !clientState || !keyframes ||
                        keyframes?.prev !== frame - 1 ||
                        (typeof keyframes?.last === 'number' && keyframes?.last >= frame)
                    ) {
                        return acc;
                    }

                    if (clientState && !clientState.outside) {
                        const points = clientState.points as number[];
                        withServerRequest = true;
                        const stateIsRelevant =
                            serverlessState !== null &&
                            points.length === shapePoints.length &&
                            points.every((coord: number, i: number) => coord === shapePoints[i]);
                        if (stateIsRelevant) {
                            const container = acc.stateful.get(trackerModel.id) ?? {
                                clientIDs: [],
                                shapes: [],
                                states: [],
                            };
                            container.clientIDs.push(clientID);
                            container.shapes.push({ type: clientState.shapeType, points });
                            container.states.push(serverlessState);
                            acc.stateful.set(trackerModel.id, container);
                        } else {
                            const container = acc.stateless.get(trackerModel.id) ?? {
                                clientIDs: [],
                                shapes: [],
                            };
                            container.clientIDs.push(clientID);
                            container.shapes.push({ type: clientState.shapeType, points });
                            acc.stateless.set(trackerModel.id, container);
                        }
                    }

                    return acc;
                },
                {
                    stateful: new Map(),
                    stateless: new Map(),
                },
            );

            try {
                if (withServerRequest) {
                    switchNavigationBlocked(true);
                }
                // 3. get relevant state for the second group
                for (const [trackerID, trackableObjects] of trackingData.stateless) {
                    let hideMessage = null;
                    try {
                        const [tracker] = trackers.filter((_tracker: MLModel) => _tracker.id === trackerID);
                        if (!tracker) {
                            throw new Error(i18n.t('Suitable tracker with ID {{trackerID}} not found in tracker list', { trackerID }));
                        }

                        const numOfObjects = trackableObjects.clientIDs.length;
                        hideMessage = message.loading({
                            content: `${tracker.name}: states are being initialized for ${numOfObjects} ${
                                numOfObjects > 1 ? 'objects' : 'object'
                            } ..`,
                            duration: 0,
                            className: 'cvat-tracking-notice',
                        });

                        const response = await core.lambda.call(jobInstance.taskId, tracker, {
                            type: 'init_tracking',
                            frame: frame - 1,
                            shapes: trackableObjects.shapes,
                            job: jobInstance.id,
                        }) as TrackerResults;

                        const { states: serverlessStates } = response;
                        const statefulContainer = trackingData.stateful.get(trackerID) ?? {
                            clientIDs: [],
                            shapes: [],
                            states: [],
                        };

                        Array.prototype.push.apply(statefulContainer.clientIDs, trackableObjects.clientIDs);
                        Array.prototype.push.apply(statefulContainer.shapes, trackableObjects.shapes);
                        Array.prototype.push.apply(statefulContainer.states, serverlessStates);
                        trackingData.stateful.set(trackerID, statefulContainer);
                        trackingData.stateless.delete(trackerID);
                    } catch (error: any) {
                        notification.error({
                            message: i18n.t('Tracker initialization error'),
                            description: <CVATMarkdown>{error.message}</CVATMarkdown>,
                            duration: null,
                        });
                    } finally {
                        if (hideMessage) hideMessage();
                    }
                }

                for (const [trackerID, trackableObjects] of trackingData.stateful) {
                    // 4. run tracking for all the objects
                    let hideMessage = null;
                    try {
                        const [tracker] = trackers.filter((_tracker: MLModel) => _tracker.id === trackerID);
                        if (!tracker) {
                            throw new Error(i18n.t('Suitable tracker with ID {{trackerID}} not found in tracker list', { trackerID }));
                        }

                        const numOfObjects = trackableObjects.clientIDs.length;
                        hideMessage = message.loading({
                            content: i18n.t('{{trackerName}}: states are being initialized for {{numOfObjects}} {{objects}} ..', {
                                trackerName: tracker.name,
                                numOfObjects,
                                objects: i18n.t(numOfObjects > 1 ? 'objects' : 'object'),
                            }),
                            duration: 0,
                            className: 'cvat-tracking-notice',
                        });
                        // eslint-disable-next-line no-await-in-loop
                        const response = await core.lambda.call(jobInstance.taskId, tracker, {
                            type: 'track',
                            frame,
                            states: trackableObjects.states,
                            job: jobInstance.id,
                        }) as TrackerResults;

                        response.shapes = response.shapes.map(trackedRectangleMapper);
                        for (let i = 0; i < trackableObjects.clientIDs.length; i++) {
                            const clientID = trackableObjects.clientIDs[i];
                            const shape = response.shapes[i];
                            const state = response.states[i];
                            const [objectState] = objectStates.filter(
                                (_state: any): boolean => _state.clientID === clientID,
                            );
                            const [trackedShape] = trackedShapes.filter(
                                (_trackedShape: TrackedShape) => _trackedShape.clientID === clientID,
                            );
                            objectState.points = shape.points;
                            objectState.save().then(() => {
                                trackedShape.serverlessState = state;
                                trackedShape.shapePoints = shape.points;
                            });
                        }
                    } catch (error: any) {
                        notification.error({
                            message: i18n.t('Tracking error'),
                            description: <CVATMarkdown>{error.message}</CVATMarkdown>,
                            duration: null,
                        });
                    } finally {
                        if (hideMessage) hideMessage();
                        fetchAnnotations();
                    }
                }
            } finally {
                if (withServerRequest) {
                    switchNavigationBlocked(false);
                }
            }
        }
    }

    private async constructFromLatestResponse(): Promise<void> {
        const { convertMasksToPolygons, thresholdValue } = this.state;
        const {
            frame, labels, curZOrder, activeLabelID, createAnnotations,
        } = this.props;

        if (!this.interaction.latestResponse.length) {
            return;
        }

        const common = {
            frame,
            objectType: ObjectType.SHAPE,
            source: core.enums.Source.SEMI_AUTO,
            label: labels.find((label) => label.id === activeLabelID as number) as Label,
            occluded: false,
            zOrder: curZOrder,
        };

        const objectsToConstruct = this.interaction.latestResponse.filter(
            ({ confidence }) => typeof confidence !== 'number' || confidence >= thresholdValue,
        );

        let objects: ObjectState[] = [];
        if (convertMasksToPolygons) {
            objects = objectsToConstruct
                .filter(({ approximatedPoints }) => approximatedPoints.length >= 3)
                .map(({ approximatedPoints }) => (
                    new core.classes.ObjectState({
                        shapeType: ShapeType.POLYGON,
                        points: approximatedPoints.flat(),
                        ...common,
                    })
                ));
        } else {
            objects = objectsToConstruct
                .filter(({ rle }) => rle.length >= 6) // minimal RLE length for a valid shape
                .map(({ rle }) => (
                    new core.classes.ObjectState({
                        shapeType: ShapeType.MASK,
                        points: Array.from(rle),
                        ...common,
                    })
                ));
        }
        createAnnotations(objects);
    }

    private async initializeOpenCV(): Promise<void> {
        if (!openCVWrapper.isInitialized) {
            const hide = message.loading(i18n.t('Initializing contour utilities..'), 0);
            try {
                await openCVWrapper.initialize(() => {});
            } catch (error: any) {
                notification.error({
                    message: i18n.t('Could not initialize contour utilities'),
                    description: <CVATMarkdown>{error.message}</CVATMarkdown>,
                    duration: null,
                });
            } finally {
                hide();
            }
        }
    }

    private receiveContoursFromMask(mask: Int32Array): [number, number][][] {
        if (!openCVWrapper.isInitialized) {
            throw new Error(i18n.t('OpenCV was not initialized'));
        }

        if (mask.length < 6) {
            // minimal non-empty RLE is 6 points
            return [];
        }

        return openCVWrapper.getContoursFromStateSync({ points: mask, shapeType: ShapeType.MASK });
    }

    private approximateResponsePoints(points: [number, number][]): [number, number][] {
        if (!openCVWrapper.isInitialized) {
            throw new Error(i18n.t('OpenCV was not initialized'));
        }

        const { approxPolyAccuracy } = this.state;
        if (points.length > 3) {
            const threshold = openCVWrapper.utils.thresholdFromAccuracy(approxPolyAccuracy);
            return openCVWrapper.contours.approxPoly(points, threshold);
        }

        return points;
    }

    private renderLabelBlock(): JSX.Element {
        const { labels } = this.props;
        const { activeLabelID } = this.state;
        return (
            <>
                <Row justify='start'>
                    <Col>
                        <Text className='cvat-text-color'>{i18n.t('Label')}</Text>
                    </Col>
                </Row>
                <Row justify='center'>
                    <Col span={24}>
                        <LabelSelector
                            style={{ width: '100%' }}
                            labels={labels}
                            value={activeLabelID}
                            onChange={(value: any) => this.setState({ activeLabelID: value.id })}
                        />
                    </Col>
                </Row>
            </>
        );
    }

    private renderTrackerBlock(): JSX.Element {
        const {
            canvasInstance, jobInstance, frame, onInteractionStart,
        } = this.props;
        const { activeTracker, activeLabelID, fetching } = this.state;

        const supportedTrackers = this.getSupportedTrackers();

        if (!supportedTrackers.length) {
            return (
                <Row justify='center' align='middle' style={{ marginTop: '5px' }}>
                    <Col>
                        <Text type='warning' className='cvat-text-color'>
                            {i18n.t('No available trackers found')}
                        </Text>
                    </Col>
                </Row>
            );
        }

        return (
            <>
                <Row justify='start'>
                    <Col>
                        <Text className='cvat-text-color'>{i18n.t('Tracker')}</Text>
                    </Col>
                </Row>
                <Row align='middle' justify='center'>
                    <Col span={24}>
                        <Select
                            style={{ width: '100%' }}
                            value={activeTracker?.id}
                            onChange={this.setActiveTracker}
                        >
                            {supportedTrackers.map(
                                (tracker: MLModel): JSX.Element => (
                                    <Select.Option value={tracker.id} title={tracker.description} key={tracker.id}>
                                        {tracker.name}
                                    </Select.Option>
                                ),
                            )}
                        </Select>
                    </Col>
                </Row>
                <Row align='middle' justify='end'>
                    <Col>
                        <Button
                            type='primary'
                            loading={fetching}
                            className='cvat-tools-track-button'
                            disabled={!activeTracker || !activeLabelID || fetching || frame === jobInstance.stopFrame}
                            onClick={() => {
                                if (activeTracker && activeLabelID) {
                                    const { onSwitchToolsBlockerState } = this.props;
                                    this.setState({ mode: 'tracking' });
                                    const parameters = { command: 'draw_box' as const, settings: { crosshair: true } };
                                    canvasInstance.cancel();
                                    canvasInstance.interact({ enabled: true, ...parameters });
                                    onInteractionStart(activeTracker, activeLabelID, parameters);
                                    onSwitchToolsBlockerState({ buttonVisible: false });
                                }
                            }}
                        >
                            {i18n.t('Track')}
                        </Button>
                    </Col>
                </Row>
            </>
        );
    }

    private onDrawingChange = (drawing: boolean): void => {
        this.setState({ toolsPopoverVisible: !drawing });
    };

    private onToolsOpenChange = (toolsPopoverVisible: boolean): void => {
        this.setState({ toolsPopoverVisible });
        if (!toolsPopoverVisible && !this.props.isActivated) {
            this.setState((state) => ({
                regionRevision: state.regionRevision + 1,
                detectorRegionOfInterest: null,
                interactorRegionOfInterest: null,
                invalidRegion: false,
            }));
        }
    };

    private renderRegionOfInterestOverlay(): React.ReactPortal | null {
        const {
            canvasInstance,
            frameWidth, frameHeight,
            isActivated,
        } = this.props;
        const {
            interactorRegionOfInterest, detectorRegionOfInterest, toolsPopoverVisible, mode, activeTab,
        } = this.state;
        const attachmentBoard = window.document.getElementById('cvat_canvas_attachment_board');
        let regionOfInterest = null;
        if (((activeTab ?? (this.props.interactors.length ? 'interactors' : 'detectors')) === 'interactors' && toolsPopoverVisible) || (isActivated && mode === 'interaction')) {
            regionOfInterest = interactorRegionOfInterest;
        } else if ((activeTab ?? (!this.props.interactors.length && 'detectors')) === 'detectors' && toolsPopoverVisible) {
            regionOfInterest = detectorRegionOfInterest;
        }

        if (
            !attachmentBoard ||
            !Number.isInteger(frameWidth) ||
            !Number.isInteger(frameHeight) ||
            !regionOfInterest
        ) {
            return null;
        }

        const { offset } = canvasInstance.geometry;
        const overlayWidth = frameWidth + offset * 2;
        const overlayHeight = frameHeight + offset * 2;
        const overlayROI = {
            xtl: regionOfInterest[0] + offset,
            ytl: regionOfInterest[1] + offset,
            xbr: regionOfInterest[2] + offset,
            ybr: regionOfInterest[3] + offset,
        };

        const clipPath = `
            polygon(
                evenodd,
                0 0,
                ${overlayWidth}px 0,
                ${overlayWidth}px ${overlayHeight}px,
                0 ${overlayHeight}px,
                0 0,
                ${overlayROI.xtl}px ${overlayROI.ytl}px,
                ${overlayROI.xbr}px ${overlayROI.ytl}px,
                ${overlayROI.xbr}px ${overlayROI.ybr}px,
                ${overlayROI.xtl}px ${overlayROI.ybr}px,
                ${overlayROI.xtl}px ${overlayROI.ytl}px
            )
        `;

        return ReactDOM.createPortal(
            <div
                className='cvat-automatic-annotation-region-of-interest-overlay'
                style={{
                    width: overlayWidth,
                    height: overlayHeight,
                    clipPath,
                }}
            />,
            attachmentBoard,
        );
    }

    private renderInteractorBlock(): JSX.Element {
        const {
            interactors, canvasInstance, labels, onInteractionStart, interactorExtras,
        } = this.props;
        const {
            activeInteractor, activeLabelID, fetching, startInteractingWithBox, convertMasksToPolygons,
        } = this.state;

        if (!interactors.length) {
            return (
                <Row justify='center' align='middle' style={{ marginTop: '5px' }}>
                    <Col>
                        <Text type='warning' className='cvat-text-color'>
                            {i18n.t('No available interactors found')}
                        </Text>
                    </Col>
                </Row>
            );
        }

        const minNegVertices = activeInteractor?.params?.canvas?.minNegVertices ?? -1;
        const renderStartWithBox = activeInteractor?.params?.canvas?.startWithBoxOptional ?? false;

        const renderedInteractorExtras = interactorExtras
            .sort((a, b) => a.data.weight - b.data.weight)
            .filter((plugin) => plugin.data.shouldBeRendered(this.props, this.state))
            .map(({ component: Component }, index) => (
                <Component targetProps={this.props} targetState={this.state} key={index} />
            ));

        return (
            <>
                <Row justify='start'>
                    <Col>
                        <Text className='cvat-text-color'>{i18n.t('Interactor')}</Text>
                    </Col>
                </Row>
                <Row align='middle' justify='space-between'>
                    <Col span={22}>
                        <Select
                            style={{ width: '100%' }}
                            dropdownRender={(menu) => <ModelSelectorDropdownContent>{menu}</ModelSelectorDropdownContent>}
                            value={activeInteractor?.id}
                            onChange={this.setActiveInteractor}
                        >
                            {interactors.map(
                                (interactor: MLModel): JSX.Element => (
                                    <Select.Option
                                        value={interactor.id}
                                        title={interactor.description}
                                        key={interactor.id}
                                    >
                                        {interactor.name}
                                    </Select.Option>
                                ),
                            )}
                        </Select>
                    </Col>
                    <Col span={2} className='cvat-interactors-tips-icon-container'>
                        <Popover
                            destroyTooltipOnHide
                            content={(
                                <ToolsTooltips
                                    name={activeInteractor?.name}
                                    withNegativePoints={minNegVertices >= 0}
                                    {...(activeInteractor?.tip || {})}
                                />
                            )}
                        >
                            <QuestionCircleOutlined />
                        </Popover>
                    </Col>
                </Row>
                <div className='cvat-tools-interactor-setups'>
                    <div>
                        <Switch
                            aria-label={i18n.t('Convert masks to polygons')}
                            checked={convertMasksToPolygons}
                            onChange={(checked: boolean) => {
                                this.setState({ convertMasksToPolygons: checked });
                            }}
                        />
                        <Text>{i18n.t('Convert masks to polygons')}</Text>
                    </div>

                    {renderStartWithBox && (
                        <div>
                            <Switch
                                aria-label={i18n.t('Start with a bounding box')}
                                checked={startInteractingWithBox}
                                onChange={(value: boolean) => {
                                    localStorage.setItem(startWithBoxStorageItem, value.toString());
                                    this.setState({ startInteractingWithBox: value });
                                }}
                            />
                            <Text>{i18n.t('Start with a bounding box')}</Text>
                        </div>
                    )}
                </div>
                <RegionInput
                    key={this.state.regionRevision}
                    onDrawingChange={this.onDrawingChange}
                    frameWidth={this.props.frameWidth}
                    frameHeight={this.props.frameHeight}
                    canvasInstance={canvasInstance}
                    onSubmit={(interactorRegionOfInterest, invalidRegion) => (
                        this.setState({ interactorRegionOfInterest, invalidRegion })
                    )}
                />
                <div className='cvat-tools-interactor-extras'>
                    {renderedInteractorExtras}
                </div>
                <Row align='middle' justify='end'>
                    <Col span={24}>
                        <Button
                            type='primary'
                            loading={fetching}
                            className='cvat-tools-interact-button'
                            disabled={this.state.invalidRegion || !activeInteractor || !activeLabelID ||
                                fetching ||
                                activeInteractor.version < MIN_SUPPORTED_INTERACTOR_VERSION}
                            onClick={() => {
                                if (activeInteractor && activeLabelID && labels.length) {
                                    this.setState({ mode: 'interaction' });
                                    canvasInstance.cancel();
                                    const startWithBox = activeInteractor.params.canvas.startWithBoxOptional ? (
                                        startInteractingWithBox
                                    ) : activeInteractor.params.canvas.startWithBox ?? false;

                                    const parameters = {
                                        command: startWithBox ? 'draw_box' as const : 'draw_points' as const,
                                        settings: {
                                            appendCursorPositionAsPoint: false,
                                            removalStrategy: 'any' as const,
                                            points_type: 'any' as const,
                                            crosshair: startWithBox,
                                        },
                                    };
                                    canvasInstance.interact({ enabled: true, ...parameters });
                                    onInteractionStart(activeInteractor, activeLabelID, parameters);
                                }
                            }}
                        >
                            {i18n.t('Add visual prompts')}
                        </Button>
                    </Col>
                </Row>
            </>
        );
    }

    private renderDetectorBlock(): JSX.Element {
        const {
            jobInstance, detectors, curZOrder, frame, labels, createAnnotations,
        } = this.props;

        if (!detectors.length) {
            return (
                <Row justify='center' align='middle' style={{ marginTop: '5px' }}>
                    <Col>
                        <Text type='warning' className='cvat-text-color'>
                            {i18n.t('No available detectors found')}
                        </Text>
                    </Col>
                </Row>
            );
        }

        return (
            <DetectorRunner
                key={jobInstance.id}
                regionRevision={this.state.regionRevision}
                onDrawingChange={this.onDrawingChange}
                canvasInstance={this.props.canvasInstance}
                frameWidth={this.props.frameWidth}
                frameHeight={this.props.frameHeight}
                onRegionChange={(detectorRegionOfInterest) => this.setState({ detectorRegionOfInterest })}
                busy={this.state.fetching}
                onModelChange={this.cancelDetection}
                withCleanup={false}
                models={detectors}
                labels={labels}
                dimension={jobInstance.dimension}
                runInference={async (model: MLModel, body: AnnotateTaskRequestBody) => {
                    function loadAttributes(
                        attributes: { spec_id: number; value: string }[],
                    ): Record<number, string> {
                        return Object.fromEntries(attributes.map((a) => [a.spec_id, a.value]));
                    }

                    if (this.detection || this.state.fetching) return;
                    const controller = new AbortController();
                    this.detection = controller;
                    const current = (): boolean => this.detection === controller &&
                        jobInstance === this.props.jobInstance && this.props.frame === frame;
                    try {
                        this.setState({ mode: 'detection', fetching: true });

                        // The function call endpoint doesn't support the cleanup parameter.
                        const { cleanup, ...restOfBody } = body;

                        const result = await core.lambda.call(jobInstance.taskId, model, {
                            ...restOfBody, signal: controller.signal, type: 'annotate_frame', frame, job: jobInstance.id,
                        }) as DetectorResults;

                        if (!current()) return;
                        const present = new Set(this.props.states.filter((state) => state.objectType === ObjectType.TAG)
                            .map((state) => state.label.id));
                        const tagStates = result.tags.filter((tag) => !present.has(tag.label_id)).map((tag) => {
                            const jobLabel = jobInstance.labels
                                .find((jLabel) => jLabel.id === tag.label_id)!;

                            return new core.classes.ObjectState({
                                attributes: loadAttributes(tag.attributes),
                                frame,
                                label: jobLabel,
                                objectType: ObjectType.TAG,
                                source: core.enums.Source.AUTO,
                            });
                        });

                        const shapeStates = result.shapes.map((shape) => {
                            const jobLabel = jobInstance.labels
                                .find((jLabel) => jLabel.id === shape.label_id)!;

                            return new core.classes.ObjectState({
                                attributes: loadAttributes(shape.attributes),
                                elements: shape.elements?.map((element) => {
                                    const jobSublabel = jobLabel.structure!.sublabels
                                        .find((sublabel) => sublabel.id === element.label_id)!;

                                    return {
                                        attributes: loadAttributes(element.attributes),
                                        frame,
                                        label: jobSublabel,
                                        objectType: ObjectType.SHAPE,
                                        occluded: element.occluded,
                                        outside: element.outside,
                                        points: element.points,
                                        shapeType: element.type,
                                        source: core.enums.Source.AUTO,
                                    };
                                }),
                                frame,
                                label: jobLabel,
                                objectType: ObjectType.SHAPE,
                                occluded: shape.occluded,
                                points: shape.points,
                                rotation: shape.rotation,
                                shapeType: shape.type,
                                source: core.enums.Source.AUTO,
                                zOrder: curZOrder,
                            });
                        });

                        if (tagStates.length || shapeStates.length) createAnnotations([...tagStates, ...shapeStates]);
                    } catch (error: any) {
                        if (!current()) return;
                        notification.error({
                            description: <CVATMarkdown>{error.message}</CVATMarkdown>,
                            message: i18n.t('Detection error occurred'),
                            duration: null,
                        });
                    } finally {
                        if (this.detection === controller) {
                            this.detection = undefined;
                            this.setState({ fetching: false });
                        }
                    }
                }}
            />
        );
    }

    private renderPopoverContent(): JSX.Element {
        const { interactors, detectors } = this.props;
        const items = [];
        if (interactors.length) {
            items.push({
                key: 'interactors',
                label: i18n.t('Prompting'),
                children: <>{this.renderLabelBlock()}{this.renderInteractorBlock()}</>,
            });
        }
        if (detectors.length) {
            items.push({
                key: 'detectors',
                label: i18n.t('Auto-labeling'),
                children: this.renderDetectorBlock(),
            });
        }
        if (this.getSupportedTrackers().length) {
            items.push({
                key: 'trackers',
                label: i18n.t('Tracking'),
                children: <>{this.renderLabelBlock()}{this.renderTrackerBlock()}</>,
            });
        }
        return (
            <div className='cvat-tools-control-popover-content'>
                <Row justify='start'>
                    <Col>
                        <Text className='cvat-text-color' strong>
                            {i18n.t('AI assistance')}
                        </Text>
                    </Col>
                </Row>
                <Tabs
                    type='card'
                    tabBarGutter={8}
                    onChange={(activeTab) => this.setState({ activeTab })}
                    items={items}
                />
            </div>
        );
    }

    public render(): JSX.Element | null {
        const {
            interactors, detectors, isActivated,
            canvasInstance, labels, frameIsDeleted,
        } = this.props;
        const {
            fetching, approxPolyAccuracy, interactorResponseReceived, thresholdValue,
            showConfidenceControl, mode, portals, convertMasksToPolygons,
        } = this.state;

        if (!interactors.length && !detectors.length && !this.getSupportedTrackers().length) return null;

        const dynamicPopoverProps = isActivated ?
            {
                overlayStyle: {
                    display: 'none',
                },
            } :
            {};

        const dynamicIconProps = isActivated ?
            {
                className: 'cvat-tools-control cvat-active-canvas-control',
                onClick: (): void => {
                    canvasInstance.interact({ enabled: false });
                },
            } :
            {
                className: 'cvat-tools-control',
            };

        const showAnyContent = labels.length && !frameIsDeleted;
        const showInteractionContent = isActivated && mode === 'interaction' && interactorResponseReceived;
        const showDetectionContent = fetching && mode === 'detection';

        const interactionContent: JSX.Element | null = showInteractionContent ? (
            <>
                { convertMasksToPolygons && (
                    <ApproximationAccuracy
                        approxPolyAccuracy={approxPolyAccuracy}
                        onChange={(value: number) => {
                            this.setState({ approxPolyAccuracy: value });
                        }}
                    />
                )}
                { showConfidenceControl && (
                    <ConfidenceThreshold
                        thresholdValue={thresholdValue}
                        onChange={(value: number) => {
                            this.setState({ thresholdValue: value });
                        }}
                    />
                )}
            </>
        ) : null;

        const detectionContent: JSX.Element | null = showDetectionContent ? (
            <Modal
                title={i18n.t('Making a server request')}
                zIndex={Number.MAX_SAFE_INTEGER}
                open
                destroyOnClose
                onCancel={this.cancelDetection}
                keyboard
                footer={<Button onClick={this.cancelDetection}>{i18n.t('Cancel')}</Button>}
            >
                <Text>{i18n.t('Waiting for a server response..')}</Text>
                <LoadingOutlined style={{ marginLeft: '10px' }} />
            </Modal>
        ) : null;

        return showAnyContent ? (
            <>
                {this.renderRegionOfInterestOverlay()}
                <CustomPopover
                    {...dynamicPopoverProps}
                    open={this.state.toolsPopoverVisible}
                    onOpenChange={this.onToolsOpenChange}
                    placement='right'
                    content={this.renderPopoverContent()}
                >
                    <Icon
                        {...dynamicIconProps}
                        component={AIToolsIcon}
                        aria-label={i18n.t('AI assistance')}
                        role='button'
                        tabIndex={0}
                        aria-pressed={isActivated}
                        onKeyDown={(event) => {
                            if (event.key === 'Enter' || event.key === ' ') {
                                event.preventDefault();
                                event.stopPropagation();
                                if (!event.repeat) event.currentTarget.click();
                            }
                        }}
                    />
                </CustomPopover>
                {interactionContent}
                {detectionContent}
                {portals}
            </>
        ) : (
            <Icon className=' cvat-tools-control cvat-disabled-canvas-control' component={AIToolsIcon} />
        );
    }
}

export default connect(mapStateToProps, mapDispatchToProps)(ToolsControlComponent);
