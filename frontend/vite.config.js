import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
  ],
  server: {
    // `npm run dev` talks to the Django backend (python manage.py runserver 0.0.0.0:8001).
    proxy: {
      '/api': 'http://127.0.0.1:8001',
    },
  },
})
