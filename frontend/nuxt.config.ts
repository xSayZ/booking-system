export default defineNuxtConfig({
  compatibilityDate: '2024-11-01',
  tailwindcss: {
  configPath: '~/tailwind.config.js',
  exposeConfig: true,
  },
  devtools: { enabled: true },
  modules: [
    '@nuxtjs/tailwindcss',
    '@pinia/nuxt',
    '@nuxtjs/i18n',
    '@vueuse/nuxt',
  ],
  ssr: false,
  // @ts-ignore
  i18n: {
    locales: [
      { code: 'sv', name: 'Svenska', file: 'sv.json' },
      { code: 'en', name: 'English', file: 'en.json' },
    ],
    defaultLocale: 'sv',
    langDir: 'locales/',
    strategy: 'no_prefix',
  },
  // The API is same-origin: the browser calls relative /api/... on the tenant's own host,
  // because the backend resolves the tenant from the Host header (ADR 0001).
  runtimeConfig: {
    public: {
      apiBase: process.env.NUXT_API_BASE || '',
    }
  },
  // Dev only: proxy /api to the backend and keep the browser's Host header
  // (changeOrigin: false), so the backend sees e.g. demo.localhost:3000.
  // In production nginx does the same (see ADR 0001, "Deployment").
  nitro: {
    devProxy: {
      '/api': {
        target: `${process.env.NUXT_DEV_API_PROXY || 'http://localhost:8000'}/api`,
        changeOrigin: false,
      },
    },
  },
  hooks: {
    // Nuxt (4.7.1) still sets Vite's deprecated `css.devSourcemap`, which Vite 8 warns about
    // on every build. Move the value to its replacement, `dev.sourcemap.css`. Drop this hook
    // once Nuxt stops setting the old option.
    'vite:extendConfig'(config) {
      const css = config.css
      if (css?.devSourcemap === undefined) return
      const sourcemap = config.dev?.sourcemap
      // The hook's type is Readonly at the top level only; Nuxt passes the mutable config.
      Object.assign(config, {
        dev: {
          ...config.dev,
          sourcemap: {
            ...(typeof sourcemap === 'object' ? sourcemap : { js: sourcemap }),
            css: css.devSourcemap,
          },
        },
      })
      delete css.devSourcemap
    },
  },
})
