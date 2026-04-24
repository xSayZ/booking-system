<template>
  <div class="min-h-screen flex flex-col bg-surface">

    <!-- Red top line -->
    <div class="h-[5px] bg-rjl-red flex-shrink-0" />

    <!-- Nav -->
    <nav class="bg-white border-b border-border px-8 py-[14px] flex items-center justify-between flex-shrink-0">
      <div class="flex items-center gap-8">
        <!-- Logo -->
        <NuxtLink to="/dashboard" class="flex items-center gap-[10px] no-underline text-[#1C1C1C]">
          <div class="w-[30px] h-[30px] bg-rjl-red rounded-[7px] flex items-center justify-center">
            <svg class="w-4 h-4 text-white" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="3" y="3" width="7" height="7" rx="1"/>
              <rect x="14" y="3" width="7" height="7" rx="1"/>
              <rect x="3" y="14" width="7" height="7" rx="1"/>
              <rect x="14" y="14" width="7" height="7" rx="1"/>
            </svg>
          </div>
          <span class="font-serif text-[1.1rem] font-semibold tracking-[-0.01em]">Metodikum</span>
        </NuxtLink>

        <!-- Nav links -->
        <div class="flex gap-2">
          <NuxtLink
            v-for="link in navLinks"
            :key="link.to"
            :to="link.to"
            class="text-[0.88rem] font-medium text-[#555] no-underline px-[14px] py-[7px] rounded-[8px] transition-all duration-150 hover:bg-surface hover:text-[#1C1C1C]"
            active-class="bg-rjl-red-pale text-rjl-red font-semibold"
          >
            {{ link.label }}
          </NuxtLink>
        </div>
      </div>

      <!-- Right side -->
      <div class="flex items-center gap-5">
        <!-- User pill -->
        <div class="flex items-center gap-[9px] px-[14px] py-[6px] pl-2 bg-surface border border-border rounded-full text-[0.85rem] font-medium cursor-pointer transition-colors hover:border-[#ccc]">
          <div class="w-7 h-7 bg-rjl-red rounded-full flex items-center justify-center text-[0.72rem] font-bold text-white">
            {{ auth.initials }}
          </div>
          {{ auth.user?.name }}
        </div>
      </div>
    </nav>

    <!-- Page content -->
    <slot />

    <!-- Footer -->
    <footer class="py-4 px-8 text-center text-[0.78rem] text-[#999]">
      © {{ year }} Metodikum — Region Jönköpings län
    </footer>

  </div>
</template>

<script setup lang="ts">
const year = new Date().getFullYear()
const auth = useAuthStore()

const navLinks = [
  { to: '/dashboard', label: 'Min sida' },
  { to: '/book/rooms', label: 'Boka lokal' },
  { to: '/book/resources', label: 'Boka utrustning' },
  { to: '/schedule', label: 'Schema' },
  { to: '/bookings', label: 'Mina bokningar' },
]
</script>