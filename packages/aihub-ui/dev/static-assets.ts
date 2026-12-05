import fs from 'node:fs';
import path from 'node:path';
import type { Plugin } from 'vite';

/**
 * 把 src/assets 下的静态脚本（OpenCV.js 之类）按 /assets/<文件名> 暴露出去。
 *
 * Vite 只会把 src 里的模块打进 bundle，不会保留原始路径；而 cvat-core 的
 * `config.OPENCV_PATH = '/assets/opencv_4.8.0.js'` 是按 CVAT 的 webpack 产物写的，
 * 少了这层映射，交互式分割初始化 OpenCV 时会拿到 index.html，报
 * "Unexpected token '<'"。开发时用中间件直出，构建时拷进 dist/assets。
 */
export function staticAssets(options: { dir: string; urlPrefix?: string; extensions?: string[] }): Plugin {
    const urlPrefix = options.urlPrefix ?? '/assets';
    const extensions = options.extensions ?? ['.js', '.wasm'];
    const dir = path.resolve(options.dir);
    const files = fs.existsSync(dir)
        ? fs.readdirSync(dir).filter((name) => extensions.some((ext) => name.endsWith(ext)))
        : [];

    let outDir = path.resolve(dir, '../../dist');

    return {
        name: 'aihub-static-assets',
        configResolved(config) {
            outDir = path.resolve(config.root, config.build.outDir);
        },
        configureServer(server) {
            server.middlewares.use((req, res, next) => {
                const url = (req.url ?? '').split('?')[0];
                if (!url.startsWith(`${urlPrefix}/`)) {
                    next();
                    return;
                }

                const name = path.basename(url);
                if (!files.includes(name)) {
                    next();
                    return;
                }

                const file = path.join(dir, name);
                res.setHeader(
                    'Content-Type',
                    name.endsWith('.js') ? 'text/javascript; charset=utf-8' : 'application/wasm',
                );
                res.setHeader('Content-Length', String(fs.statSync(file).size));
                fs.createReadStream(file).pipe(res);
            });
        },
        closeBundle() {
            if (!files.length) {
                return;
            }

            const target = path.join(outDir, urlPrefix.replace(/^\//, ''));
            fs.mkdirSync(target, { recursive: true });
            for (const name of files) {
                fs.copyFileSync(path.join(dir, name), path.join(target, name));
            }
        },
    };
}
