import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    rolldownOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/three/build/three.core.js')) return 'three-core'
          if (id.includes('node_modules/three/')) return 'three-webgl'
          if (id.includes('node_modules/prism-react-renderer') || id.includes('node_modules/prismjs')) return 'code-highlight'
          if (
            id.includes('node_modules/react-markdown')
            || id.includes('node_modules/remark-')
            || id.includes('node_modules/rehype-')
            || id.includes('node_modules/unified')
            || id.includes('node_modules/micromark')
            || id.includes('node_modules/mdast-')
            || id.includes('node_modules/hast-')
            || id.includes('node_modules/unist-')
            || id.includes('node_modules/vfile')
          ) return 'markdown'
          if (id.includes('node_modules/d3-')) return 'graph-layout'
          if (id.includes('node_modules/lucide-react')) return 'icons'
          if (id.includes('node_modules/react') || id.includes('node_modules/scheduler')) return 'react-vendor'
        },
      },
    },
  },
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
