<template>
  <div class="h-screen flex flex-col overflow-hidden bg-[#F9FAFB] text-[#1C1C1C]" style="font-size:14px">

    <!-- Topbar -->
    <header class="h-[52px] flex-shrink-0 bg-[#0F1117] flex items-center pr-[18px] border-b border-white/[0.06] z-50">

      <!-- Logo area -->
      <div class="w-[232px] flex-shrink-0 h-full flex items-center gap-[10px] px-[18px] border-r border-white/[0.06]">
        <div class="w-[26px] h-[26px] bg-rjl-red rounded-[6px] flex items-center justify-center flex-shrink-0">
          <svg class="w-[13px] h-[13px] text-white" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="3" y="3" width="7" height="7" rx="1"/>
            <rect x="14" y="3" width="7" height="7" rx="1"/>
            <rect x="3" y="14" width="7" height="7" rx="1"/>
            <rect x="14" y="14" width="7" height="7" rx="1"/>
          </svg>
        </div>
        <span class="font-serif text-[0.95rem] font-semibold text-white tracking-[-0.01em]">Metodikum</span>
        <span class="text-[0.55rem] font-bold bg-rjl-red/80 text-white px-[5px] py-[1px] rounded-[3px] tracking-[0.05em] uppercase border border-white/15">Admin</span>

        <!-- Mobile hamburger -->
        <button class="ml-auto lg:hidden text-white/50 hover:text-white" @click="sidebarOpen = !sidebarOpen">
          <svg class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/>
          </svg>
        </button>
      </div>

      <!-- Center: search + location pills -->
      <div class="flex-1 flex items-center px-[18px] gap-[10px]">
        <div class="relative max-w-[340px] w-full">
          <svg class="absolute left-[9px] top-1/2 -translate-y-1/2 w-[13px] h-[13px] text-white/30 pointer-events-none" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>
          </svg>
          <input
            v-model="search"
            type="text"
            placeholder="Sök bokningar, användare…"
            class="w-full bg-white/[0.07] border border-white/10 rounded-[6px] py-[5px] pr-[10px] pl-[28px] text-[0.8rem] text-white placeholder:text-white/28 outline-none transition-all focus:bg-white/10 focus:border-white/20"
          />
        </div>

        <!-- Location filter pills -->
        <div class="flex items-center gap-1 ml-2">
          <div class="w-px h-4 bg-white/10 mr-1" />
          <button
            v-for="loc in locationFilters"
            :key="loc.id"
            class="px-[10px] py-1 text-[0.72rem] font-semibold rounded-full border transition-all"
            :class="activeLocation === loc.id ? loc.activeClass : 'border-white/15 text-white/45 hover:bg-white/[0.08] hover:text-white/70'"
            @click="activeLocation = loc.id"
          >
            {{ loc.label }}
          </button>
        </div>
      </div>

      <!-- Right: icons + user -->
      <div class="flex items-center gap-[5px]">
        <button class="w-[30px] h-[30px] rounded-[6px] border-none bg-white/[0.07] flex items-center justify-center text-white/55 transition-all hover:bg-white/12 hover:text-white relative">
          <svg class="w-[14px] h-[14px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 8A6 6 0 006 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 01-3.46 0"/></svg>
          <span class="absolute top-[5px] right-[5px] w-[5px] h-[5px] rounded-full bg-rjl-red border-[1.5px] border-[#0F1117]" />
        </button>
        <div class="w-px h-[22px] bg-white/[0.08] mx-[3px]" />
        <div class="flex items-center gap-[7px] px-[9px] py-[3px] pl-[5px] bg-white/[0.07] border border-white/10 rounded-full transition-all hover:bg-white/12">
          <div class="w-[22px] h-[22px] rounded-full bg-rjl-red flex items-center justify-center text-[0.55rem] font-bold text-white flex-shrink-0">
            {{ auth.initials }}
          </div>
          <span class="text-[0.75rem] font-medium text-white/75">{{ auth.user?.name }}</span>
        </div>
      </div>
    </header>

    <!-- Location color strip -->
    <div class="h-[3px] flex-shrink-0 transition-colors duration-300" :style="{ background: activeLocationColor }" />

    <!-- Body -->
    <div class="flex flex-1 overflow-hidden">

      <!-- Sidebar backdrop (mobile) -->
      <div
        v-if="sidebarOpen"
        class="fixed inset-0 bg-black/50 z-40 lg:hidden"
        @click="sidebarOpen = false"
      />

      <!-- Sidebar -->
      <aside
        class="w-[232px] flex-shrink-0 bg-[#1C1F26] border-r border-white/[0.05] flex flex-col overflow-hidden transition-transform duration-200 z-40"
        :class="sidebarOpen ? 'translate-x-0 fixed inset-y-0 left-0 top-[55px]' : '-translate-x-full fixed lg:relative lg:translate-x-0'"
      >
        <nav class="flex-1 py-3 overflow-y-auto scrollbar-none">

          <!-- Favorites -->
          <div class="mb-1" id="fav-section">
            <div class="text-[0.6rem] font-bold uppercase tracking-[0.1em] text-white/48 px-4 pt-[10px] pb-[3px] mt-1">Favoriter</div>
            <p class="px-4 py-2 text-[0.72rem] text-white/20 italic">Stjärnmärk sidor för snabb åtkomst</p>
          </div>

          <!-- Bokningar -->
          <div class="mb-1">
            <div class="text-[0.6rem] font-bold uppercase tracking-[0.1em] text-white/48 px-4 pt-[10px] pb-[3px] mt-1">Bokningar</div>
            <AdminNavItem to="/admin/bookings/rooms" icon="calendar" label="Lokalbokningar" :badge="12" />
            <AdminNavItem to="/admin/bookings/resources" icon="wrench" label="Utrustningsbokningar" :badge="4" />
            <AdminNavItem to="/admin/sessions" icon="link" label="Sessioner" />
            <AdminNavItem to="/admin/bookings/flagged" icon="flag" label="Flaggade" :badge="2" badge-muted />
          </div>

          <!-- Resurser -->
          <div class="mb-1">
            <div class="text-[0.6rem] font-bold uppercase tracking-[0.1em] text-white/48 px-4 pt-[10px] pb-[3px] mt-1">Resurser</div>
            <AdminNavItem to="/admin/rooms" icon="door" label="Lokaler" />
            <AdminNavItem to="/admin/resources" icon="box" label="Utrustning" />
            <AdminNavItem to="/admin/locations" icon="map-pin" label="Platser" />
          </div>

          <!-- Användare -->
          <div class="mb-1">
            <div class="text-[0.6rem] font-bold uppercase tracking-[0.1em] text-white/48 px-4 pt-[10px] pb-[3px] mt-1">Användare</div>
            <AdminNavItem to="/admin/users" icon="users" label="Användare" />
            <AdminNavItem to="/admin/roles" icon="shield" label="Roller & behörigheter" />
          </div>

          <!-- System -->
          <div class="mb-1">
            <div class="text-[0.6rem] font-bold uppercase tracking-[0.1em] text-white/48 px-4 pt-[10px] pb-[3px] mt-1">System</div>
            <AdminNavItem to="/admin/stats" icon="chart" label="Statistik" />
            <AdminNavItem to="/admin/display" icon="monitor" label="Displayskärmar" />
            <AdminNavItem to="/admin/config" icon="settings" label="Inställningar" />
            <AdminNavItem to="/admin/translations" icon="globe" label="Översättningar" />
          </div>

        </nav>

        <!-- Sidebar footer -->
        <div class="flex-shrink-0 pt-2 border-t border-white/[0.06]">
          <NuxtLink
            to="/dashboard"
            class="m-2 rounded-[6px] bg-white/[0.05] border border-white/10 p-[9px] px-3 cursor-pointer transition-all hover:bg-white/[0.09] hover:border-white/20 flex items-center gap-[9px] no-underline"
          >
            <div class="w-[26px] h-[26px] rounded-[6px] bg-[#1B8C5A]/20 border border-[#1B8C5A]/30 flex items-center justify-center flex-shrink-0">
              <svg class="w-[13px] h-[13px] text-[#6EE7B7]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 9l9-7 9 7v11a2 2 0 01-2 2H5a2 2 0 01-2-2z"/></svg>
            </div>
            <div>
              <div class="text-[0.72rem] font-semibold text-white/60">Användarvyn</div>
              <div class="text-[0.62rem] text-white/30">Tillbaka till Min sida</div>
            </div>
          </NuxtLink>

          <!-- Sign out (spec: docs/design/specs/P0-7-sign-out.md) -->
          <button
            v-if="auth.isAuthenticated"
            type="button"
            class="m-2 mt-0 w-[calc(100%-1rem)] min-h-[44px] rounded-[6px] border border-white/10 bg-transparent px-3 flex items-center gap-[9px] whitespace-nowrap text-left text-[0.75rem] font-semibold text-white/75 transition-colors duration-150 ease-out motion-reduce:transition-none hover:bg-white/[0.09] hover:border-white/20 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            :disabled="signingOut"
            :aria-busy="signingOut"
            @click="onSignOut"
          >
            <svg class="w-[13px] h-[13px] flex-shrink-0" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>
            </svg>
            {{ signingOut ? t('auth.signingOut') : t('auth.signOut') }}
          </button>
        </div>
      </aside>

      <!-- Main content -->
      <main class="flex-1 overflow-y-auto min-w-0">
        <slot />
      </main>

    </div>
  </div>
</template>

<script setup lang="ts">
import { useAuthStore } from '~/stores/auth'

const auth = useAuthStore()
const { t } = useI18n()
const signingOut = ref(false)

async function onSignOut() {
  signingOut.value = true
  try {
    await auth.logout() // clears the user and goes to / even if the request fails
  } finally {
    signingOut.value = false
  }
}

const search = ref('')
const sidebarOpen = ref(false)
const activeLocation = ref('all')

const locationFilters = [
  { id: 'all', label: 'Alla', activeClass: 'bg-[#6B7280]/25 text-white border-[#6B7280]/50' },
  { id: 'jkp', label: 'Jönköping', activeClass: 'bg-rjl-red/25 text-[#FCA5A5] border-rjl-red/40' },
  { id: 'eks', label: 'Eksjö', activeClass: 'bg-[#2563EB]/25 text-[#93C5FD] border-[#2563EB]/40' },
  { id: 'varn', label: 'Värnamo', activeClass: 'bg-[#1B8C5A]/25 text-[#6EE7B7] border-[#1B8C5A]/40' },
]

const activeLocationColor = computed(() => {
  const colors: Record<string, string> = {
    all: '#6B7280',
    jkp: '#C8102E',
    eks: '#2563EB',
    varn: '#1B8C5A',
  }
  return colors[activeLocation.value] || '#6B7280'
})
</script>