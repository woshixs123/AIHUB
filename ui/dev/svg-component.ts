/**
 * 把 `import Icon from './xxx.svg'` 变成 React 组件，等价于 CVAT 里 webpack 的 @svgr/webpack。
 *
 * 原项目用 webpack + @svgr/webpack，`<SVGBrushIcon />` 能直接渲染；
 * Vite 默认把 svg 当静态资源返回 URL 字符串，渲染时会报
 * "The above error occurred in the <data:image/svg+xml,...> component"（元素类型非法）。
 *
 * 这里只拦截「从 TS/JS 模块导入的 .svg」，CSS 里的 url(...) 不受影响（仍走静态资源）。
 */

import { readFile } from 'node:fs/promises';
import path from 'node:path';
import type { Plugin } from 'vite';

const VIRTUAL_PREFIX = '\0aihub-svg:';

function camelize(name: string): string {
    return name.replace(/-([a-z])/g, (_, c: string) => c.toUpperCase());
}

/** SVG 属性名 -> React（DOM）属性名。aria- 与 data- 前缀保持原样，避免 React 报 "Invalid ARIA attribute"。 */
function reactAttrName(name: string): string {
    if (name.startsWith('aria-') || name.startsWith('data-')) return name;
    if (name === 'xmlns:xlink') return 'xmlnsXlink';
    if (name === 'xml:space') return 'xmlSpace';
    if (name.startsWith('xlink:')) return `xlink${name.slice(6, 7).toUpperCase()}${name.slice(7)}`;
    return camelize(name);
}

function buildComponent(svg: string, file: string): string {
    const rootMatch = svg.match(/<svg\b([^>]*)>([\s\S]*)<\/svg>\s*$/i);
    if (!rootMatch) {
        throw new Error(`[svg-component] 无法解析 SVG 根节点: ${file}`);
    }

    const [, rawAttrs, inner] = rootMatch;
    const attrs: Record<string, string> = {};
    const attrRe = /([\w:-]+)\s*=\s*"([^"]*)"/g;
    let match = attrRe.exec(rawAttrs);
    while (match) {
        attrs[reactAttrName(match[1])] = match[2];
        match = attrRe.exec(rawAttrs);
    }

    // 去掉根节点上与 React 冲突/无需透传的属性
    delete attrs.xmlns;
    delete attrs.width;
    delete attrs.height;
    delete attrs.class;
    delete attrs.style;

    const defaults = {
        xmlns: 'http://www.w3.org/2000/svg',
        width: '1em',
        height: '1em',
        fill: attrs.fill || 'currentColor',
        viewBox: attrs.viewBox,
        ...attrs,
    };

    return [
        "import React from 'react';",
        `const innerHTML = ${JSON.stringify(inner)};`,
        `const rootProps = ${JSON.stringify(defaults)};`,
        'export default function SvgComponent(props) {',
        "    return React.createElement('svg', { ...rootProps, ...props, dangerouslySetInnerHTML: { __html: innerHTML } });",
        '}',
    ].join('\n');
}

export function svgComponent(): Plugin {
    return {
        name: 'aihub-svg-component',
        enforce: 'pre',
        resolveId(source, importer) {
            if (!source.endsWith('.svg') || !importer) return null;
            const cleanImporter = importer.split('?')[0];
            if (!/\.(ts|tsx|js|jsx|mjs)$/.test(cleanImporter)) return null;
            if (cleanImporter.startsWith(VIRTUAL_PREFIX)) return null;

            return `${VIRTUAL_PREFIX}${path.resolve(path.dirname(cleanImporter), source)}`;
        },
        async load(id) {
            if (!id.startsWith(VIRTUAL_PREFIX)) return null;
            const file = id.slice(VIRTUAL_PREFIX.length);
            const svg = await readFile(file, 'utf8');
            return buildComponent(svg, file);
        },
    };
}
