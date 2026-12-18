import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
// Build output goes to `build/` (FastAPI serves this in production).
// In dev, /api is proxied to the FastAPI backend on :8000.
export default defineConfig({
    plugins: [react()],
    build: {
        outDir: 'build',
        emptyOutDir: true,
        sourcemap: false,
        rollupOptions: {
            output: {
                manualChunks: {
                    recharts: ['recharts'],
                    react: ['react', 'react-dom', 'react-router-dom'],
                },
            },
        },
    },
    server: {
        port: 5173,
        proxy: {
            '/api': {
                target: 'http://localhost:8000',
                changeOrigin: true,
            },
        },
    },
});
