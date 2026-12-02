import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tsconfigPaths from 'vite-tsconfig-paths';

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tsconfigPaths({ root: '.' })],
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
    // 这些包依赖 antd deep import，预构建会卡住/失败，改为运行时按需转换
    exclude: ['@ant-design/compatible', '@react-awesome-query-builder/antd'],
  },
});
