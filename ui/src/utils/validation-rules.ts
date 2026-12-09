// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import { RuleObject } from 'antd/lib/form';
// eslint-disable-next-line import/no-extraneous-dependencies
import { RuleType } from 'rc-field-form/lib/interface';

import i18n from 'i18n';
import patterns from './validation-patterns';

export function validateUsername(_: RuleObject, value: string): Promise<void> {
    if (!patterns.validateUsernameLength.pattern.test(value)) {
        return Promise.reject(new Error(patterns.validateUsernameLength.message));
    }

    if (!patterns.validateUsernameCharacters.pattern.test(value)) {
        return Promise.reject(new Error(patterns.validateUsernameCharacters.message));
    }

    return Promise.resolve();
}

/*
 * i18n：message 用 getter，理由同 validation-patterns.ts —— 本对象模块级求值一次，
 * 普通属性会把语言固定在首次加载时。英文原文照 cvat-src/cvat-ui/src/utils/validation-rules.ts。
 */
const validationRules = {
    firstName: [
        {
            required: true,
            get message(): string {
                return i18n.t('Please specify a first name');
            },
            pattern: patterns.validateName.pattern,
        },
    ],

    lastName: [
        {
            required: true,
            get message(): string {
                return i18n.t('Please specify a last name');
            },
            pattern: patterns.validateName.pattern,
        },
    ],

    email: [
        {
            type: 'email' as RuleType,
            get message(): string {
                return i18n.t('The input is not valid E-mail!');
            },
        },
        {
            required: true,
            get message(): string {
                return i18n.t('Please specify an email address');
            },
        },
    ],

    userName: [
        {
            required: true,
            get message(): string {
                return i18n.t('Please specify a username');
            },
        },
        {
            validator: validateUsername,
        },
    ],
};

export default validationRules;
