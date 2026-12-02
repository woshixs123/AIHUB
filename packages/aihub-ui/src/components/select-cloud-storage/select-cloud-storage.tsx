// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT
//
// SelectCloudStorage stub —— AIHUB 仅本地存储，无云存储，返回 null 占位。

import React from 'react';

interface Props {
    searchPhrase?: string;
    name?: string[];
    onSelectCloudStorage?: (cloudStorage: any) => void;
    [key: string]: any;
}

export default function SelectCloudStorage(_props: Props): null {
    return null;
}
