import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: '/static/',
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    // Chrome 90+ covers the local-agent use case; keeps bundle lean.
    target: 'chrome90',
  },
});
