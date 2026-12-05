import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tsconfigPaths from 'vite-tsconfig-paths';
import { mockCvatApi } from './dev/mock-cvat-api';
import { staticAssets } from './dev/static-assets';
import { svgComponent } from './dev/svg-component';

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    svgComponent(),
    react(),
    tsconfigPaths({ root: '.' }),
    mockCvatApi(),
    // OpenCV.js 这类「按固定 URL 取」的资源：src/assets → /assets/<文件名>
    staticAssets({ dir: path.resolve(__dirname, 'src/assets'), urlPrefix: '/assets' }),
  ],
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
    proxy: {
      '/api': {
        target: 'http://localhost:8091',
        changeOrigin: true,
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
