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
  runtimeConfig: {
    public: {
      apiBase: process.env.NUXT_API_BASE || 'http://localhost:8000',
    }
  },
})
