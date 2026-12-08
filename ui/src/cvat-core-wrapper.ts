// Copyright (C) 2020-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import CVATCore from 'aihub-core/src';
import _cvat from 'aihub-core/src/api';
import config from 'config';

import ObjectState from 'aihub-core/src/object-state';
import Webhook from 'aihub-core/src/webhook';
import MLModel from 'aihub-core/src/ml-model';
import CloudStorage from 'aihub-core/src/cloud-storage';
import {
    Label, Attribute,
} from 'aihub-core/src/labels';
import {
    SerializedAttribute, SerializedLabel, SerializedAPISchema,
    OrganizationMembersFilter, AnalyticsEventsFilter, SerializedApiToken,
    ApiTokensFilter,
} from 'aihub-core/src/server-response-types';
import { ApiTokenModifiableFields } from 'aihub-core/src/server-request-types';
import { UpdateStatusData } from 'aihub-core/src/core-types';
import { Job, Task } from 'aihub-core/src/session';
import Project from 'aihub-core/src/project';
import QualityReport, { QualitySummary } from 'aihub-core/src/quality-report';
import QualityConflict, { AnnotationConflict, ConflictSeverity } from 'aihub-core/src/quality-conflict';
import QualitySettings, { TargetMetric, QualitySettingsSaveFields } from 'aihub-core/src/quality-settings';
import ConsensusSettings from 'aihub-core/src/consensus-settings';
import ApiToken from 'aihub-core/src/api-token';
import { FramesMetaData, FrameData } from 'aihub-core/src/frames';
import { ServerError, RequestError } from 'aihub-core/src/exceptions';
import {
    ShapeType, ObjectType, LabelType, ModelKind, ModelProviders,
    DimensionType, JobType, Source, MembershipRole,
    JobStage, JobState, RQStatus, StorageLocation,
} from 'aihub-core/src/enums';
import { Storage, StorageData } from 'aihub-core/src/storage';
import Issue from 'aihub-core/src/issue';
import Comment from 'aihub-core/src/comment';
import User from 'aihub-core/src/user';
import Organization, { Membership, Invitation } from 'aihub-core/src/organization';
import AnnotationGuide from 'aihub-core/src/guide';
import { JobValidationLayout, TaskValidationLayout } from 'aihub-core/src/validation-layout';
import AnnotationFormats, { Dumper, Loader } from 'aihub-core/src/annotation-formats';
import { Event } from 'aihub-core/src/event';
import { APIWrapperEnterOptions } from 'aihub-core/src/plugins';
import { BaseShapesAction } from 'aihub-core/src/annotations-actions/base-shapes-action';
import { BaseCollectionAction } from 'aihub-core/src/annotations-actions/base-collection-action';
import { ActionParameterType, BaseAction } from 'aihub-core/src/annotations-actions/base-action';
import { Request, RequestOperation } from 'aihub-core/src/request';
import { ImageProcessing, BaseImageFilter, SerializedImageFilter } from 'aihub-core/src/opencv/image-processing';
import AboutData from 'aihub-core/src/about';
import { MinimalShape, TrackerResults, InteractorResults } from 'aihub-core/src/lambda-manager';

const cvat: CVATCore = _cvat;

cvat.config.backendAPI = '/api';
cvat.config.origin = window.location.origin;
// Set the TUS chunk size to 2 MB. A small value works better in case of a slow internet connection.
// A larger value may cause a server-side timeout errors in the current implementation.
cvat.config.uploadChunkSize = 2;
cvat.config.opencvPath = config.OPENCV_PATH;
(globalThis as any).cvat = cvat;

function getCore(): typeof cvat {
    return cvat;
}

type ProjectOrTaskOrJob = Project | Task | Job;

export {
    getCore,
    ObjectState,
    Label,
    Job,
    Task,
    Project,
    AnnotationGuide,
    Attribute,
    ShapeType,
    Source,
    ObjectType,
    LabelType,
    Storage,
    Webhook,
    Issue,
    User,
    CloudStorage,
    Organization,
    Membership,
    Invitation,
    Comment,
    MLModel,
    ModelKind,
    ModelProviders,
    DimensionType,
    AnnotationFormats,
    Dumper,
    Loader,
    JobType,
    JobStage,
    JobState,
    RQStatus,
    BaseAction,
    BaseShapesAction,
    BaseCollectionAction,
    QualityReport,
    QualityConflict,
    QualitySettings,
    ConsensusSettings,
    ApiToken,
    TargetMetric,
    AnnotationConflict,
    ConflictSeverity,
    FramesMetaData,
    ServerError,
    RequestError,
    Event,
    FrameData,
    ActionParameterType,
    Request,
    JobValidationLayout,
    TaskValidationLayout,
    StorageLocation,
    MembershipRole,
    AboutData,
    BaseImageFilter,
};

export type {
    SerializedAttribute,
    SerializedLabel,
    SerializedApiToken,
    StorageData,
    APIWrapperEnterOptions,
    QualitySummary,
    CVATCore,
    SerializedAPISchema,
    ProjectOrTaskOrJob,
    RequestOperation,
    UpdateStatusData,
    OrganizationMembersFilter,
    QualitySettingsSaveFields,
    AnalyticsEventsFilter,
    MinimalShape,
    InteractorResults,
    TrackerResults,
    ApiTokenModifiableFields,
    ApiTokensFilter,
    ImageProcessing,
    SerializedImageFilter,
};
