<template>
  <NuxtLink
    :to="to"
    class="flex items-center gap-[9px] px-[14px] py-[7px] mx-[7px] rounded-[6px] text-[0.8rem] font-medium text-white/48 transition-all hover:bg-white/[0.06] hover:text-white/78 no-underline relative"
    active-class="bg-rjl-red/15 text-white"
  >
    <!-- Active indicator -->
    <span class="active-bar absolute left-[-7px] top-1/2 -translate-y-1/2 w-[3px] h-4 rounded-r-[2px] bg-rjl-red opacity-0" />

    <!-- Icon -->
    <svg class="w-[14px] h-[14px] flex-shrink-0 opacity-80" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
      <path v-if="icon === 'calendar'" d="M3 4h18v18H3z M3 9h18 M9 3v6 M15 3v6"/>
      <path v-else-if="icon === 'wrench'" d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z"/>
      <path v-else-if="icon === 'link'" d="M10 13a5 5 0 007.54.54l3-3a5 5 0 00-7.07-7.07l-1.72 1.71M14 11a5 5 0 00-7.54-.54l-3 3a5 5 0 007.07 7.07l1.71-1.71"/>
      <path v-else-if="icon === 'flag'" d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1zM4 22v-7"/>
      <path v-else-if="icon === 'door'" d="M3 21h18M9 21V5a2 2 0 012-2h8a2 2 0 012 2v16M9 21H3M15 12h.01"/>
      <path v-else-if="icon === 'box'" d="M21 16V8a2 2 0 00-1-1.73l-7-4a2 2 0 00-2 0l-7 4A2 2 0 003 8v8a2 2 0 001 1.73l7 4a2 2 0 002 0l7-4A2 2 0 0021 16zM3.27 6.96L12 12.01l8.73-5.05M12 22.08V12"/>
      <path v-else-if="icon === 'map-pin'" d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0118 0z M12 10a1 1 0 100-2 1 1 0 000 2z"/>
      <path v-else-if="icon === 'users'" d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75"/>
      <path v-else-if="icon === 'shield'" d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>
      <path v-else-if="icon === 'chart'" d="M18 20V10M12 20V4M6 20v-6"/>
      <path v-else-if="icon === 'monitor'" d="M2 3h20v14H2zM8 21h8M12 17v4"/>
      <path v-else-if="icon === 'settings'" d="M12 15a3 3 0 100-6 3 3 0 000 6z M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 010 2.83 2 2 0 01-2.83 0l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 01-2.83-2.83l.06-.06A1.65 1.65 0 004.68 15a1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 012.83-2.83l.06.06A1.65 1.65 0 009 4.68a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 012.83 2.83l-.06.06A1.65 1.65 0 0019.4 9a1.65 1.65 0 001.51 1H21a2 2 0 010 4h-.09a1.65 1.65 0 00-1.51 1z"/>
      <path v-else-if="icon === 'globe'" d="M12 2a10 10 0 100 20A10 10 0 0012 2zM2 12h20M12 2a15.3 15.3 0 014 10 15.3 15.3 0 01-4 10 15.3 15.3 0 01-4-10 15.3 15.3 0 014-10z"/>
    </svg>

    <span class="flex-1">{{ label }}</span>

    <span
      v-if="badge !== undefined"
      class="text-[0.58rem] font-bold px-[5px] py-[1px] rounded-full"
      :class="badgeMuted ? 'bg-white/12 text-white/50' : 'bg-rjl-red text-white'"
    >
      {{ badge }}
    </span>
  </NuxtLink>
</template>

<script setup lang="ts">
defineProps<{
  to: string
  icon: string
  label: string
  badge?: number
  badgeMuted?: boolean
}>()
</script>

<style scoped>
.router-link-active .active-bar {
  opacity: 1;
}
</style>