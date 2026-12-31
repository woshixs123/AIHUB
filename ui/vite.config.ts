import path from 'node:path';
import { defineConfig, loadEnv, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import tsconfigPaths from 'vite-tsconfig-paths';
import { mockCvatApi } from './dev/mock-cvat-api';
import { svgComponent } from './dev/svg-component';
import { dependencyNotices } from './dev/dependency-notices';

/**
 * 管理后台的独立入口。
 *
 * 后台是 admin.html（多页构建的第二个输入），刻意与标注平台完全分离：
 * 只加载 src/admin 下的代码，不 import cvat-app，因此不需要等 CVAT 那套
 * 「health → auth → about → formats → plugins → …」的串行启动闸门。
 *
 * 开发期把 /admin 重写到 /admin.html，这样浏览器地址栏仍然是干净的 /admin。
 * 生产环境由前置 nginx 完成同样的映射（deploy/nginx/conf.d/aihub.conf 的 location /admin）。
 */
function adminEntry(): Plugin {
    // dev 与 preview 共用：把 /admin 重写成 /admin.html（浏览器地址栏保持干净的 /admin）。
    // 生产环境没有这层中间件，由 deploy/nginx/conf.d/aihub.conf 的 location /admin 承担。
    const rewrite = (req: { url?: string }, _res: unknown, next: () => void): void => {
        const [pathname, query] = (req.url || '').split('?');
        if (pathname === '/admin' || pathname === '/admin/') {
            req.url = `/admin.html${query ? `?${query}` : ''}`;
        }
        next();
    };

    return {
        name: 'aihub-admin-entry',
        configureServer(server) {
            server.middlewares.use(rewrite);
        },
        configurePreviewServer(server) {
            server.middlewares.use(rewrite);
        },
    };
}

function localBackend(): string {
    const env = loadEnv('development', path.resolve(__dirname, '..'), ['AIHUB_HOST', 'AIHUB_PORT']);
    const port = env.AIHUB_PORT || '8091';
    if (!/^[0-9]{1,5}$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
        throw new Error('AIHUB_PORT 必须是 1 到 65535 的端口号');
    }
    let host = env.AIHUB_HOST || '127.0.0.1';
    if (host === '0.0.0.0') host = '127.0.0.1';
    if (host === '::') host = '::1';
    if (host.includes(':') && !host.startsWith('[')) host = '[' + host + ']';
    return host + ':' + port;
}

const backend = localBackend();
const notices = dependencyNotices();

export default defineConfig({
  plugins: [
    svgComponent(),
    notices.main,
    react(),
    tsconfigPaths({ root: '.' }),
    mockCvatApi(),
    adminEntry(),
    // 只有 admin 入口 import 了 index.css（含 @import "tailwindcss"），
    // 插件本身对主站无副作用：主站没有 tailwind 指令，产物不变。
    tailwindcss(),
  ],
  worker: { plugins: () => [notices.worker()] },
  build: {
    // 必须 esnext：上游 CVAT 的 src/utils/opencv-wrapper/opencv-wrapper.ts 结尾是
    //   const openCVWrapper = new OpenCVWrapper();
    //   await core.actions.register(new TrackerMILAction(openCVWrapper));
    // 顶层 await 是上游原样代码，按「移植不改逻辑」不动它。
    // Vite 默认 target（es2020/chrome87/safari14）不支持 TLA，esbuild 转译阶段会直接报
    // "Top-level await is not available in the configured target environment" 并中断构建。
    // 提到 esnext 后只做打包不降级语法；代价是放弃对 Chrome<89 / Safari<15 的语法降级，
    // 对局域网内网部署（现代 Chromium 内核）没有实际影响。
    target: 'esnext',
    rollupOptions: {
      input: {
        main: path.resolve(__dirname, 'index.html'),
        admin: path.resolve(__dirname, 'admin.html'),
        changelog: path.resolve(__dirname, 'changelog.html'),
        license: path.resolve(__dirname, 'license.html'),
      },
    },
  },
  // 静态资源（opencv_4.8.0.js、paid-feature.png）放 public/assets：
  // Vite 的 publicDir 对应 webpack 里 CopyPlugin 的 `src/assets/* → assets/*`，
  // 开发时按 /assets/<文件名> 直出，构建时原样拷进 dist/assets。
  // 依赖预构建缓存放在仓库根 .cache 下（不放 node_modules/.vite，避免与常规安装产物互相干扰）
  // ui/ 在仓库根下一层：.. 即仓库根（原 packages/aihub-ui 时的 ../../ 已随目录调整）
  cacheDir: path.resolve(__dirname, '../.cache/vite-ui'),
  resolve: {
    alias: {
      // cvat-ui 内部引用（baseUrl=src 解析），Vite 侧显式映射
      'cvat-logger': path.resolve(__dirname, 'src/cvat-logger.ts'),
      'cvat-store': path.resolve(__dirname, 'src/cvat-store.ts'),
      'cvat-core-wrapper': path.resolve(__dirname, 'src/cvat-core-wrapper.ts'),
      'cvat-canvas-wrapper': path.resolve(__dirname, 'src/cvat-canvas-wrapper.ts'),
      // 3D 画布 stub（AIHUB 仅 2D）
      'cvat-canvas3d/src/typescript/canvas3d': path.resolve(__dirname, 'src/stubs/canvas3d.ts'),
      'cvat-canvas3d/src/typescript/canvas3dModel': path.resolve(__dirname, 'src/stubs/canvas3d.ts'),
      // cvat-ui webpack 的 @modules alias（指向 monorepo 根 node_modules）
      '@modules': path.resolve(__dirname, '../node_modules'),
      // 管理后台内部引用（与上游 @/ 同义，改名避免与主站的 baseUrl 解析撞车）
      '@admin': path.resolve(__dirname, 'src/admin'),
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        // 从 src/ 解析 @use 'base' 等共享 Sass 模块。
        loadPaths: [path.resolve(__dirname, 'src')],
      },
    },
  },
  server: {
    port: 5173,
    // 刻意不配 Cross-Origin-Opener-Policy / Cross-Origin-Embedder-Policy。
    // 上游 CVAT 加这对 header 只为让 onnxruntime-web 走多线程（SharedArrayBuffer），
    // 由 cvat-ui/src/plugins/sam 在浏览器里跑 decoder.onnx。本项目交互式分割的
    // 编码+解码都在后端（server/app/services/sam.py），前端不加载 onnxruntime、不用 WASM 线程，
    // 加了反而要在 credentialless 下额外处理跨域资源，是净负担。请勿照抄上游配置"补全"。
    proxy: {
      // changeOrigin 关掉：CVAT 的 logo_url 是 build_absolute_uri(staticfiles.url(...))，
      // 即"和页面同源"的绝对地址。dev 下若改写 Host，logo_url 会变成 localhost:8091，
      // 局域网用 IP 访问时 <img> 指向错误的机器；保持原始 Host + 代理 /static 才能同源。
      '/api': {
        target: 'http://' + backend,
        changeOrigin: false,
      },
      '/static': {
        target: 'http://' + backend,
        changeOrigin: false,
      },
      '/ws': {
        target: 'ws://' + backend,
        ws: true,
      },
    },
  },
  optimizeDeps: {
    // 注意：不要 exclude @react-awesome-query-builder/*（以及 @ant-design/compatible）。
    // 被 exclude 的包不会参与依赖预扫描，其依赖树里的 CJS 包（clone / @babel/runtime 等）
    // 会被原样以原生 ESM 方式加载，浏览器直接报
    // "does not provide an export named 'default'" 并白屏。统一交给 Vite 预构建即可。
    include: ['@react-awesome-query-builder/antd', '@ant-design/compatible', 'jszip'],
  },
});
