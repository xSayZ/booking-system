<template>
  <div class="min-h-screen flex flex-col bg-surface">

    <!-- Red top line -->
    <div class="h-[5px] bg-rjl-red flex-shrink-0" />

    <!-- Header -->
    <header class="px-8 py-[18px] flex items-center justify-between bg-white border-b border-border flex-shrink-0">
      <div class="flex items-center gap-[10px]">
        <div class="w-[30px] h-[30px] bg-rjl-red rounded-[7px] flex items-center justify-center">
          <svg class="w-4 h-4 text-white" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="3" y="3" width="7" height="7" rx="1"/>
            <rect x="14" y="3" width="7" height="7" rx="1"/>
            <rect x="3" y="14" width="7" height="7" rx="1"/>
            <rect x="14" y="14" width="7" height="7" rx="1"/>
          </svg>
        </div>
        <span class="font-serif text-[1.1rem] font-semibold tracking-[-0.01em]">
          {{ instanceName }}
        </span>
        <span class="text-[0.75rem] text-[#999] font-medium ml-3 hidden sm:inline">
          {{ regionName }}
        </span>
      </div>

      <!-- Language toggle -->
      <div class="flex gap-[2px] text-[0.82rem] font-semibold text-[#999]">
        <span
          v-for="locale in locales"
          :key="locale.code"
          class="px-2 py-1 rounded-[5px] cursor-pointer transition-all duration-150"
          :class="locale.code === currentLocale ? 'bg-rjl-red-pale text-rjl-red' : 'hover:text-[#555]'"
          @click="setLocale(locale.code)"
        >
          {{ locale.code.toUpperCase() }}
        </span>
      </div>
    </header>

    <!-- Page content -->
    <main class="flex-1 flex items-center justify-center px-6 py-10">
      <slot />
    </main>

    <!-- Footer -->
    <footer class="py-4 px-8 text-center text-[0.78rem] text-[#999] flex-shrink-0">
      <span>© {{ year }} {{ instanceName }} — {{ regionName }}</span>
      <a href="#" class="text-[#999] no-underline ml-4 hover:text-[#555] transition-colors">Allmänna villkor</a>
    </footer>

  </div>
</template>

<script setup lang="ts">
const { locales, locale: currentLocale, setLocale } = useI18n()
const year = new Date().getFullYear()

const instanceName = 'Metodikum'
const regionName = 'Region Jönköpings län'
</script>