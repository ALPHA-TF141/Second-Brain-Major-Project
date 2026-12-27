import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

// A browser preview is served on a random *.e2b.app host while the FastAPI
// backend runs locally. Rather than hard-code every sandbox hostname, the dev
// server accepts the demo hosts and forwards /api and /ws to the backend.
// In Electron (file://) the API base is absolute, so this proxy is unused.
const PREVIEW_HOSTS = ['.e2b.app', '.arena.ai', '.localhost'];

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  return {
    plugins: [react()],
    server: {
      host: '0.0.0.0',
      port: 5173,
      strictPort: true,
      // true: accept any Host header, so a phone on the same Wi-Fi can open
      // http://<this-PC-IP>:5173. The dev proxy only forwards to the local backend.
      allowedHosts: true,
      proxy: {
        '/api': { target: env.SECONDBRAIN_BACKEND_TARGET || 'http://127.0.0.1:8000', changeOrigin: true },
        '/ws': { target: env.SECONDBRAIN_BACKEND_TARGET || 'http://127.0.0.1:8000', ws: true },
      },
    },
    build: { outDir: 'dist' },
  };
});
