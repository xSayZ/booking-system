<template>
  <div class="max-w-[1120px] mx-auto px-8 py-8 pb-16">

    <!-- Greeting -->
    <div class="mb-6" style="animation: fadeIn 0.5s ease-out both">
      <h1 class="font-serif text-[1.65rem] font-bold tracking-[-0.02em] mb-1">Hej, {{ auth.user?.name?.split(' ')[0] }} 👋</h1>
      <p class="text-[0.92rem] text-[#555]">Onsdag 5 mars 2026 — Metodikum, Jönköping</p>
    </div>

    <!-- Stats row -->
    <div class="grid grid-cols-3 gap-4 mb-6" style="animation: fadeIn 0.5s 0.08s ease-out both">

      <!-- Attendance rate -->
      <div class="bg-white border border-border rounded-[12px] p-6 flex items-center gap-[18px]">
        <div class="w-16 h-16 relative flex-shrink-0">
          <svg class="w-16 h-16 -rotate-90" viewBox="0 0 64 64">
            <circle cx="32" cy="32" r="27" fill="none" stroke="#F3F0EB" stroke-width="5"/>
            <circle cx="32" cy="32" r="27" fill="none" stroke="#2EA366" stroke-width="5" stroke-linecap="round"
              stroke-dasharray="169.6"
              stroke-dashoffset="27.1"
            />
          </svg>
          <div class="absolute inset-0 flex items-center justify-center text-[1.05rem] font-bold text-[#1A7D5A]">84%</div>
        </div>
        <div>
          <h3 class="text-[0.82rem] font-semibold text-[#999] uppercase tracking-[0.04em] mb-0.5">Närvaro</h3>
          <div class="text-[1.3rem] font-bold leading-[1.2]">84%</div>
          <div class="text-[0.8rem] text-[#999] mt-0.5">senaste 90 dagarna</div>
        </div>
      </div>

      <!-- Streak -->
      <div class="bg-white border border-border rounded-[12px] p-6 flex items-center gap-[18px]">
        <div class="w-[52px] h-[52px] bg-[#FEF3E2] rounded-[14px] flex items-center justify-center flex-shrink-0 text-[1.5rem]">
          🔥
        </div>
        <div>
          <h3 class="text-[0.82rem] font-semibold text-[#999] uppercase tracking-[0.04em] mb-0.5">Streak</h3>
          <div class="text-[1.3rem] font-bold leading-[1.2]">6 veckor</div>
          <div class="text-[0.8rem] text-[#999] mt-0.5">i rad med bokningar</div>
        </div>
      </div>

      <!-- Total bookings -->
      <div class="bg-white border border-border rounded-[12px] p-6 flex items-center gap-[18px]">
        <div class="w-[52px] h-[52px] bg-[#EDE9FE] rounded-[14px] flex items-center justify-center flex-shrink-0">
          <svg class="w-6 h-6 text-[#6D28D9]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>
          </svg>
        </div>
        <div>
          <h3 class="text-[0.82rem] font-semibold text-[#999] uppercase tracking-[0.04em] mb-0.5">Bokningar</h3>
          <div class="text-[1.3rem] font-bold leading-[1.2]">23 st</div>
          <div class="text-[0.8rem] text-[#999] mt-0.5">totalt i år</div>
        </div>
      </div>

    </div>

    <!-- Quick actions -->
    <div class="flex gap-3 mb-6" style="animation: fadeIn 0.5s 0.12s ease-out both">
      <NuxtLink to="/book/rooms" class="flex items-center gap-[10px] px-5 py-[14px] bg-white border border-border rounded-[12px] no-underline text-[#1C1C1C] text-[0.88rem] font-semibold transition-all duration-150 hover:border-rjl-red hover:shadow-[0_2px_10px_rgba(200,16,46,0.07)]">
        <svg class="w-[19px] h-[19px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 9l9-7 9 7v11a2 2 0 01-2 2H5a2 2 0 01-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>
        Boka lokal
      </NuxtLink>
      <NuxtLink to="/book/resources" class="flex items-center gap-[10px] px-5 py-[14px] bg-white border border-border rounded-[12px] no-underline text-[#1C1C1C] text-[0.88rem] font-semibold transition-all duration-150 hover:border-rjl-red hover:shadow-[0_2px_10px_rgba(200,16,46,0.07)]">
        <svg class="w-[19px] h-[19px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z"/></svg>
        Boka utrustning
      </NuxtLink>
      <NuxtLink to="/schedule" class="flex items-center gap-[10px] px-5 py-[14px] bg-white border border-border rounded-[12px] no-underline text-[#1C1C1C] text-[0.88rem] font-semibold transition-all duration-150 hover:border-rjl-red hover:shadow-[0_2px_10px_rgba(200,16,46,0.07)]">
        <svg class="w-[19px] h-[19px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
        Visa schema
      </NuxtLink>
      <button class="flex items-center gap-[10px] px-5 py-[14px] bg-[#FDF6E3] border border-[#E8D5A0] rounded-[12px] text-[#1C1C1C] text-[0.88rem] font-semibold transition-all duration-150 hover:border-[#B8860B] hover:shadow-[0_2px_10px_rgba(184,134,11,0.1)]">
        <svg class="w-[19px] h-[19px] text-[#B8860B]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>
        Veckans utmaning
      </button>
      <NuxtLink
      v-if="auth.user?.isAdmin"
      to="/admin"
      class="flex items-center gap-[10px] px-5 py-[14px] bg-[#0F1117] border border-[#0F1117] rounded-[12px] no-underline text-white text-[0.88rem] font-semibold transition-all duration-150 hover:bg-[#1C1F26] ml-auto">
      <svg class="w-[19px] h-[19px]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/>
      </svg>
      Adminpanel
    </NuxtLink>
    </div>

    <!-- Main grid -->
    <div class="grid grid-cols-[1fr_360px] gap-6 items-start">

      <!-- Left column -->
      <div class="flex flex-col gap-5">

        <!-- Attendance needed -->
        <div class="bg-white border-[1.5px] border-[#D97706] rounded-[12px] overflow-hidden" style="animation: fadeIn 0.5s 0.16s ease-out both">
          <div class="bg-[#FEF3E2] px-6 py-4 flex items-center gap-3">
            <svg class="w-[22px] h-[22px] text-[#D97706] flex-shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
            <h2 class="font-serif text-[1.05rem] font-semibold">Rapportera närvaro</h2>
            <span class="ml-auto text-[0.78rem] font-bold bg-[#D97706] text-white px-2 py-0.5 rounded-full">3</span>
          </div>
          <div v-for="item in pendingAttendance" :key="item.id" class="flex items-center justify-between px-6 py-4 border-b border-border last:border-0">
            <div>
              <div class="text-[0.92rem] font-semibold mb-0.5">{{ item.title }}</div>
              <div class="text-[0.8rem] text-[#999]">{{ item.meta }}</div>
            </div>
            <button class="text-[0.82rem] font-semibold text-[#D97706] border border-[#D97706] px-3 py-1.5 rounded-[6px] transition-colors hover:bg-[#FEF3E2]">
              Rapportera
            </button>
          </div>
        </div>

        <!-- Upcoming bookings -->
        <div class="bg-white border border-border rounded-[12px] overflow-hidden">
          <div class="px-6 py-5 flex items-center justify-between border-b border-border">
            <h2 class="font-serif text-[1.15rem] font-semibold tracking-[-0.01em]">Kommande bokningar</h2>
            <NuxtLink to="/bookings" class="text-[0.82rem] font-medium text-rjl-red no-underline hover:underline">Visa alla</NuxtLink>
          </div>

          <!-- Session group -->
          <div v-for="booking in upcomingBookings" :key="booking.id">

            <!-- Session -->
            <div v-if="booking.type === 'session'" class="border-b border-border last:border-0">
              <div class="flex items-center gap-4 px-6 py-4">
                <div class="text-center w-10 flex-shrink-0">
                  <div class="text-[1.4rem] font-bold leading-none">{{ booking.day }}</div>
                  <div class="text-[0.7rem] font-semibold text-[#999] uppercase">{{ booking.month }}</div>
                  <div class="text-[0.65rem] text-[#999]">{{ booking.weekday }}</div>
                </div>
                <div class="flex-1 min-w-0">
                  <div class="text-[0.95rem] font-semibold mb-1">{{ booking.title }}</div>
                  <div class="flex gap-3 text-[0.8rem] text-[#999]">
                    <span>{{ booking.time }}</span>
                    <span v-if="booking.participants">{{ booking.participants }} deltagare</span>
                  </div>
                </div>
                <span class="text-[0.72rem] font-bold px-2.5 py-1 rounded-full bg-[#EDE9FE] text-[#6D28D9]">Session</span>
              </div>
              <div class="flex items-center gap-2 px-6 py-2 bg-surface text-[0.78rem] text-[#999]">
                <svg class="w-3.5 h-3.5 flex-shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M10 13a5 5 0 007.54.54l3-3a5 5 0 00-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 00-7.54-.54l-3 3a5 5 0 007.07 7.07l1.71-1.71"/></svg>
                Lokal + {{ booking.resourceCount }} resurser i samma session
              </div>
              <div class="px-6 py-3 flex flex-wrap gap-2 border-t border-border">
                <span v-for="r in booking.resources" :key="r" class="text-[0.75rem] font-medium bg-surface border border-border px-2.5 py-1 rounded-full">{{ r }}</span>
              </div>
            </div>

            <!-- Standalone -->
            <div v-else class="flex items-center gap-4 px-6 py-4 border-b border-border last:border-0">
              <div class="text-center w-10 flex-shrink-0">
                <div class="text-[1.4rem] font-bold leading-none">{{ booking.day }}</div>
                <div class="text-[0.7rem] font-semibold text-[#999] uppercase">{{ booking.month }}</div>
                <div class="text-[0.65rem] text-[#999]">{{ booking.weekday }}</div>
              </div>
              <div class="flex-1 min-w-0">
                <div class="text-[0.95rem] font-semibold mb-1">{{ booking.title }}</div>
                <div class="flex gap-3 text-[0.8rem] text-[#999]">
                  <span>{{ booking.time }}</span>
                  <span v-if="booking.participants">{{ booking.participants }} deltagare</span>
                </div>
              </div>
              <span
                class="text-[0.72rem] font-bold px-2.5 py-1 rounded-full"
                :class="booking.type === 'room' ? 'bg-[#E6F5ED] text-[#1A7D5A]' : 'bg-[#EFF6FF] text-[#2563EB]'"
              >
                {{ booking.type === 'room' ? 'Lokal' : 'Utrustning' }}
              </span>
            </div>

          </div>
        </div>

      </div>

      <!-- Sidebar -->
      <div class="flex flex-col gap-5">

        <!-- SimSupport -->
        <div class="bg-white border border-border rounded-[12px] overflow-hidden">
          <div class="px-6 py-5 border-b border-border">
            <h2 class="font-serif text-[1.15rem] font-semibold tracking-[-0.01em]">SimSupport</h2>
          </div>
          <div class="px-6 py-5">
            <p class="text-[0.88rem] text-[#555] mb-4">Översikt över all utrustning, simulatorer och instruktioner.</p>
            <a href="/simsupport" class="flex items-center gap-2.5 px-4 py-3 bg-rjl-red text-white rounded-[8px] no-underline text-[0.88rem] font-semibold transition-colors hover:bg-rjl-red-dark">
              <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z"/></svg>
              Öppna SimSupport
            </a>
          </div>
        </div>

        <!-- Today at Metodikum -->
        <div class="bg-white border border-border rounded-[12px] overflow-hidden">
          <div class="px-6 py-5 border-b border-border">
            <h2 class="font-serif text-[1.15rem] font-semibold tracking-[-0.01em]">Idag på Metodikum</h2>
          </div>
          <div class="divide-y divide-border">
            <div v-for="room in todayRooms" :key="room.name" class="flex items-center justify-between px-6 py-3">
              <span class="text-[0.88rem] font-medium">{{ room.name }}</span>
              <span
                class="text-[0.72rem] font-semibold px-2.5 py-1 rounded-full"
                :class="{
                  'bg-[#E6F5ED] text-[#1A7D5A]': room.status === 'free',
                  'bg-[#FEF3E2] text-[#D97706]': room.status === 'partial',
                  'bg-[#FDF0F2] text-[#C8102E]': room.status === 'booked',
                }"
              >
                {{ room.label }}
              </span>
            </div>
          </div>
        </div>

        <!-- Weekly challenge -->
        <div class="bg-white border border-border rounded-[12px] overflow-hidden">
          <div class="px-6 py-5 border-b border-border">
            <h2 class="font-serif text-[1.15rem] font-semibold tracking-[-0.01em]">Veckans utmaning</h2>
          </div>
          <div class="px-6 py-5 text-center">
            <div class="text-[2rem] mb-2">💪</div>
            <div class="text-[0.95rem] font-semibold mb-2">Testa en ny simulator!</div>
            <div class="text-[0.82rem] text-[#555] leading-[1.55] mb-3">Boka något du inte använt förut den här veckan. Utforska vårt utbud på SimSupport.</div>
            <div class="text-[0.75rem] text-[#999]">Vecka 10 · 3–7 mars</div>
          </div>
        </div>

        <!-- Announcements -->
        <div class="bg-white border border-border rounded-[12px] overflow-hidden">
          <div class="px-6 py-5 border-b border-border">
            <h2 class="font-serif text-[1.15rem] font-semibold tracking-[-0.01em]">Nyheter</h2>
          </div>
          <div v-for="item in announcements" :key="item.date" class="px-6 py-4 border-b border-border last:border-0">
            <div class="text-[0.75rem] text-[#999] mb-1">{{ item.date }}</div>
            <div class="text-[0.88rem] leading-[1.5]">{{ item.text }}</div>
          </div>
        </div>

      </div>
    </div>

  </div>
</template>

<script setup lang="ts">
import { useAuthStore } from '~/stores/auth'
definePageMeta({ middleware: 'auth' })
const auth = useAuthStore()
const { get } = useApi()

// Real data
const upcomingBookings = ref([])
const pendingAttendance = ref([])
const todayRooms = ref([])
const announcements = ref([])

onMounted(async () => {
  try {
    const bookings = await get<any[]>('/api/bookings')
    // Filter upcoming — start_time in the future
    upcomingBookings.value = bookings
      .filter(b => new Date(b.start_time) > new Date())
      .slice(0, 5)
      .map(b => ({
        id: b.id,
        type: b.entity_type === 'room' ? 'room' : 'resource',
        day: new Date(b.start_time).getDate().toString(),
        month: new Date(b.start_time).toLocaleString('sv-SE', { month: 'short' }),
        weekday: new Date(b.start_time).toLocaleString('sv-SE', { weekday: 'long' }),
        title: b.title || b.entity_type,
        time: `${new Date(b.start_time).toLocaleTimeString('sv-SE', { hour: '2-digit', minute: '2-digit' })}–${new Date(b.end_time).toLocaleTimeString('sv-SE', { hour: '2-digit', minute: '2-digit' })}`,
        participants: null,
        resourceCount: 0,
        resources: [],
      }))
  } catch (e) {
    console.error('Failed to load bookings', e)
  }
})

</script>

<style>
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(12px); }
  to   { opacity: 1; transform: translateY(0); }
}
</style>