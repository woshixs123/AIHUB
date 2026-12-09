// Copyright (C) 2021-2022 Intel Corporation
// Copyright (C) CVAT.ai Corporation
//
// SPDX-License-Identifier: MIT

import i18n from 'i18n';

/*
 * i18n：message 用 getter 而不是普通属性。
 * 原因：本对象在模块加载时求值一次，若直接写 `i18n.t(...)`，切换语言后所有
 * 已生成的 message 仍是旧语言。getter 保证每次读取（即每次校验）都按当前语言取译文。
 * 英文原文照 cvat-src/cvat-ui/src/utils/validation-patterns.ts。
 */
const validationPatterns = {
    validatePasswordLength: {
        pattern: /^(?=.{8,256}$)/,
        get message(): string {
            return i18n.t('Password must be between 8 and 256 characters');
        },
    },

    passwordContainsNumericCharacters: {
        pattern: /(?=.*[0-9])/,
        get message(): string {
            return i18n.t('Password must have at least 1 numeric characters');
        },
    },

    passwordContainsUpperCaseCharacter: {
        pattern: /(?=.*[A-Z])/,
        get message(): string {
            return i18n.t('Password must have at least 1 uppercase alphabetical character');
        },
    },

    passwordContainsLowerCaseCharacter: {
        pattern: /(?=.*[a-z])/,
        get message(): string {
            return i18n.t('Password must have at least 1 lowercase alphabetical character');
        },
    },

    validateUsernameLength: {
        pattern: /(?=.{5,})/,
        get message(): string {
            return i18n.t('Username must be between 5 and 150 characters');
        },
    },

    validateUsernameCharacters: {
        pattern: /^[a-zA-Z0-9_\-.]{5,}$/,
        get message(): string {
            // i18n: 上游同项文案为 'Only letters, numbers, and @/./+/-/_ characters are available'，
            // 但本项目正则不含 @ 与 +，照抄会误导用户，故英文按本项目实际规则撰写。
            return i18n.t('Only letters (a-z), (A-Z), numbers (0-9), -, _, . are allowed');
        },
    },

    /*
        \p{Pd} - dash connectors
        \p{Pc} - connector punctuations
        \p{Cf} - invisible formatting indicator
        \p{L} - any alphabetic character
        Useful links:
        https://stackoverflow.com/questions/4323386/multi-language-input-validation-with-utf-8-encoding
        https://stackoverflow.com/questions/280712/javascript-unicode-regexes
        https://stackoverflow.com/questions/6377407/how-to-validate-both-chinese-unicode-and-english-name
    */
    validateName: {
        // eslint-disable-next-line
        // 至少 1 个字符：中文单字姓（如「李」）与单字名都要放行，{2,} 会误判为非法。
        // 不带 g 标志：带 g 的正则在 test() 时会保留 lastIndex，连续校验多个输入框
        // 会出现「第一个通过、第二个莫名失败」的交替误判。
        pattern: /^(\p{L}|\p{Pd}|\p{Cf}|\p{Pc}|['\s]){1,}$/u,
        get message(): string {
            return i18n.t('Invalid name');
        },
    },

    validateAttributeName: {
        pattern: /\S+/,
        get message(): string {
            return i18n.t('Invalid name');
        },
    },

    validateLabelName: {
        pattern: /\S+/,
        get message(): string {
            return i18n.t('Invalid name');
        },
    },

    validateAttributeValue: {
        pattern: /\S+/,
        get message(): string {
            return i18n.t('Invalid attribute value');
        },
    },

    validateURL: {
        // eslint-disable-next-line
        pattern: /^(https?:\/\/)[^\s$.?#].[^\s]*$/, // url, ip
        get message(): string {
            return i18n.t('URL is not valid');
        },
    },

    validateOrganizationSlug: {
        pattern: /^[a-zA-Z\d]+$/,
        get message(): string {
            return i18n.t('Only Latin characters and numbers are allowed');
        },
    },

    validatePhoneNumber: {
        pattern: /^[+]*[-\s0-9]*$/g,
        get message(): string {
            return i18n.t('Input phone number is not correct');
        },
    },
};

export default validationPatterns;
