import { fileURLToPath, URL } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'

// 代理目标从 .env.local 读取（DJANGO_TARGET / BLAST_TARGET），不进源码与版本库
const env = loadEnv('development', process.cwd(), '')
const DJANGO_TARGET = env.DJANGO_TARGET || 'http://172.28.226.114:8000'
const BLAST_TARGET = env.BLAST_TARGET || 'http://172.28.226.114:4567'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // 读取 .env.local 中的天地图密钥（仅 dev server 端使用，不打包进前端）
  const env = loadEnv(mode, process.cwd(), '')
  const tiandituKey = env.TIANDITU_KEY || ''

  return {
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          'chart-js': ['chart.js'],
          d3: ['d3'],
          tools: ['heatmap.js'],
          'vue-vendor': ['vue', 'vue-router', 'pinia', 'vue-i18n'],
          'utils': ['axios', '@element-plus/icons-vue'],
          igv: ['igv'],
          phylotree: ['phylotree']
        }
      }
    },
    chunkSizeWarningLimit: 2000
  },
  publicDir: 'public',
  plugins: [
    AutoImport({
      resolvers: [ElementPlusResolver()]
    }),
    Components({
      resolvers: [ElementPlusResolver()]
    }),
    vue()
  ],
  server: {
    port: 5713,
    hmr: true,
    historyApiFallback: true,
    sourcemapIgnoreList: (source) => source.includes('node_modules'),
    proxy: {
      '^/CottonOGD_api': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      '^/admin': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      '^/data/genome': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      '^/download_genome': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      '^/jbrowse': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      '^/synteny': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      '^/assets/jbrowse': {
        target: DJANGO_TARGET,
        changeOrigin: true,
        secure: false,
        cookieDomainRewrite: 'localhost'
      },
      // Sequence Server 代理配置
      '/blast': {
        target: BLAST_TARGET,
        changeOrigin: true,
        // 把前端 /blast 开头的路径，去掉 /blast 传给后端
        rewrite: (path) => path.replace(/^\/blast/, ''),
        // 核心逻辑：拦截并改写重定向地址
        configure: (proxy, options) => {
          proxy.on('proxyRes', (proxyRes, req, res) => {
            const code = proxyRes.statusCode;
            // 拦截 301, 302, 303, 307, 308 重定向
            if ([301, 302, 303, 307, 308].includes(code)) {
              if (proxyRes.headers.location) {
                const originalLocation = proxyRes.headers.location;

                // 后端(Sinatra)返回的 Location 可能是绝对地址
                // (http://<blast-host>:4567/<jid>)，也可能是根相对路径 (/<jid>)。
                // 统一取出 pathname，改写成根相对路径 /blast/<...>：
                //  - 浏览器 fetch 跟随重定向后会停在当前源(任意域名/IP:端口)下
                //  - 避免写死 localhost:5713 导致用局域网 IP 访问 dev server 时跳转失败
                let pathname = originalLocation;
                if (/^https?:\/\//i.test(originalLocation)) {
                  try {
                    const u = new URL(originalLocation);
                    pathname = u.pathname + u.search;
                  } catch {
                    pathname = originalLocation;
                  }
                }
                // 已经是 /blast 前缀就不重复加
                proxyRes.headers.location = pathname.startsWith('/blast')
                  ? pathname
                  : '/blast' + pathname;
              }
            }
          });
        }
      },
      // Sequence Server 静态资源代理
      '/css': {
        target: BLAST_TARGET,
        changeOrigin: true,
      },
      '/js': {
        target: BLAST_TARGET,
        changeOrigin: true,
      },
      '/fonts': {
        target: BLAST_TARGET,
        changeOrigin: true,
      },
      '/vendor': {
        target: BLAST_TARGET,
        changeOrigin: true,
      },
      '/images': {
        target: BLAST_TARGET,
        changeOrigin: true,
      },
      // 天地图 API 代理：前端通过 /tianditu-api 加载脚本，密钥由 proxy 注入
      // 密钥存储在 .env.local（TIANDITU_KEY），源码中无明文
      '/tianditu-api': {
        target: 'http://api.tianditu.gov.cn',
        changeOrigin: true,
        rewrite: (path) => {
          const query = path.includes('?') ? path.substring(path.indexOf('?')) : ''
          return `/api${query}${query ? '&' : '?'}tk=${tiandituKey}`
        },
      },
      // 天地图瓦片图代理（地图切片请求）
      '/tianditu-tile': {
        target: 'http://t0.tianditu.gov.cn',
        changeOrigin: true,
        rewrite: (path) => {
          const query = path.includes('?') ? path.substring(path.indexOf('?')) : ''
          return path.replace(/^\/tianditu-tile/, '') + (query ? '&' : '?') + 'tk=' + tiandituKey
        },
      }
    }
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  }
  }
})
