import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tsconfigPaths from 'vite-tsconfig-paths';
import { mockCvatApi } from './dev/mock-cvat-api';
import { svgComponent } from './dev/svg-component';

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    svgComponent(),
    react(),
    tsconfigPaths({ root: '.' }),
    mockCvatApi(),
  ],
  // 静态资源（opencv_4.8.0.js、paid-feature.png）放 public/assets：
  // Vite 的 publicDir 对应 webpack 里 CopyPlugin 的 `src/assets/* → assets/*`，
  // 开发时按 /assets/<文件名> 直出，构建时原样拷进 dist/assets。
  // 依赖预构建缓存放在仓库根 .cache 下（不放 node_modules/.vite，避免与常规安装产物互相干扰）
  cacheDir: path.resolve(__dirname, '../../.cache/vite-ui'),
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
      '@modules': path.resolve(__dirname, '../../node_modules'),
    },
  },
  css: {
    preprocessorOptions: {
      scss: {
        // cvat-ui 的 `@import 'base'` 依赖 sass 加载路径指向 src/；Vite6 走 Dart Sass，用 loadPaths（非 includePaths）
        loadPaths: [path.resolve(__dirname, 'src')],
      },
    },
  },
  server: {
    port: 5173,
    // 刻意不配 Cross-Origin-Opener-Policy / Cross-Origin-Embedder-Policy。
    // 上游 CVAT 加这对 header 只为让 onnxruntime-web 走多线程（SharedArrayBuffer），
    // 由 cvat-ui/src/plugins/sam 在浏览器里跑 decoder.onnx。本项目交互式分割的
    // 编码+解码都在后端（backend/app/services/sam.py），前端不加载 onnxruntime、不用 WASM 线程，
    // 加了反而要在 credentialless 下额外处理跨域资源，是净负担。请勿照抄上游配置"补全"。
    proxy: {
      // changeOrigin 关掉：CVAT 的 logo_url 是 build_absolute_uri(staticfiles.url(...))，
      // 即"和页面同源"的绝对地址。dev 下若改写 Host，logo_url 会变成 localhost:8091，
      // 局域网用 IP 访问时 <img> 指向错误的机器；保持原始 Host + 代理 /static 才能同源。
      '/api': {
        target: 'http://localhost:8091',
        changeOrigin: false,
      },
      '/static': {
        target: 'http://localhost:8091',
        changeOrigin: false,
      },
      '/ws': {
        target: 'ws://localhost:8091',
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
