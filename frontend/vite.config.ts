import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 开发时把 API / 产物请求代理到本地引擎；构建产物由 FastAPI 直接托管
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:9000', changeOrigin: true },
      '/files': { target: 'http://127.0.0.1:9000', changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1500,
  },
});
