import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      // cvat-ui 内部引用（baseUrl=src 解析），Vite 侧显式映射
      'cvat-logger': path.resolve(__dirname, 'src/cvat-logger.ts'),
      'cvat-store': path.resolve(__dirname, 'src/cvat-store.ts'),
      'cvat-core-wrapper': path.resolve(__dirname, 'src/cvat-core-wrapper.ts'),
      'cvat-canvas-wrapper': path.resolve(__dirname, 'src/cvat-canvas-wrapper.ts'),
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
});
