import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8090',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('echarts') || id.includes('zrender')) return 'vendor-echarts';
          if (id.includes('@xyflow')) return 'vendor-xyflow';
          if (id.includes('@radix-ui')) return 'vendor-radix';
          if (id.includes('elkjs')) return 'vendor-elk';
          if (id.includes('react') || id.includes('zustand')) return 'vendor-react';
          return undefined;
        },
      },
    },
  },
});
