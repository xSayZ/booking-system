<template>
  <!-- Spec: docs/design/specs/P0-8-dashboard.md. Only real data; no links to missing pages. -->
  <div class="max-w-[1120px] mx-auto px-8 py-8 pb-16">

    <!-- Greeting -->
    <div class="mb-6">
      <h1 class="font-serif text-[1.65rem] font-bold tracking-[-0.02em] mb-1">{{ greeting }}</h1>
      <p class="text-[0.92rem] text-[#555]">{{ todayLine }}</p>
    </div>

    <!-- Admin panel (admins only) -->
    <div v-if="auth.user?.isAdmin" class="flex mb-6">
      <NuxtLink
        to="/admin"
        class="flex items-center gap-[10px] px-5 py-[14px] bg-[#0F1117] border border-[#0F1117] rounded-[12px] no-underline text-white text-[0.88rem] font-semibold transition-all duration-150 hover:bg-[#1C1F26] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1A1D1F]"
      >
        <svg class="w-[19px] h-[19px]" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/>
        </svg>
        {{ t('dashboard.adminPanel') }}
      </NuxtLink>
    </div>

    <!-- Upcoming bookings -->
    <section class="bg-white border border-border rounded-[12px] overflow-hidden" aria-labelledby="upcoming-title">
      <div class="px-6 py-5 border-b border-border">
        <h2 id="upcoming-title" class="font-serif text-[1.15rem] font-semibold tracking-[-0.01em]">{{ t('dashboard.upcoming.title') }}</h2>
      </div>

      <p v-if="state === 'loading'" role="status" class="px-6 py-4 text-[0.92rem] text-[#555]">
        {{ t('dashboard.upcoming.loading') }}
      </p>

      <div v-else-if="state === 'error'" role="alert" class="px-6 py-4">
        <p class="text-[0.92rem] text-[#555]">{{ t('dashboard.upcoming.error') }}</p>
        <button
          type="button"
          class="mt-3 min-h-[44px] sm:min-h-0 text-[0.88rem] font-medium text-[#555] bg-white px-[14px] py-[7px] rounded-[8px] border border-border transition-colors duration-150 ease-out motion-reduce:transition-none hover:bg-surface hover:text-[#1C1C1C] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#1A1D1F]"
          @click="loadBookings"
        >
          {{ t('dashboard.upcoming.retry') }}
        </button>
      </div>

      <p v-else-if="rows.length === 0" class="px-6 py-4 text-[0.92rem] text-[#555]">
        {{ t('dashboard.upcoming.empty') }}
      </p>

      <template v-else>
        <!-- role="list": Safari drops list semantics when list-style is none (Tailwind preflight). -->
        <ul role="list">
          <li v-for="row in rows" :key="row.id" class="flex items-center gap-4 px-6 py-4 border-b border-border last:border-0">
            <div class="text-center w-10 flex-shrink-0">
              <span class="sr-only">{{ row.fullDate }}</span>
              <div aria-hidden="true">
                <div class="text-[1.4rem] font-bold leading-none tabular-nums">{{ row.day }}</div>
                <div class="text-[0.7rem] font-semibold text-[#999] uppercase">{{ row.month }}</div>
                <div class="text-[0.65rem] text-[#999]">{{ row.weekday }}</div>
              </div>
            </div>
            <div class="flex-1 min-w-0">
              <div class="text-[0.95rem] font-semibold mb-1">{{ row.title }}</div>
              <div class="text-[0.8rem] text-[#999] tabular-nums">{{ row.time }}</div>
            </div>
            <span
              class="text-[0.72rem] font-bold px-2.5 py-1 rounded-full"
              :class="row.type === 'room' ? 'bg-[#E6F5ED] text-[#1A7D5A]' : 'bg-[#EFF6FF] text-[#2563EB]'"
            >
              {{ row.typeLabel }}
            </span>
          </li>
        </ul>
        <p v-if="upcoming.length > rows.length" class="px-6 py-4 border-t border-border text-[0.85rem] text-[#555]">
          {{ t('dashboard.upcoming.showing', { shown: rows.length, total: upcoming.length }) }}
        </p>
      </template>
    </section>

  </div>
</template>

<script setup lang="ts">
import { useAuthStore } from '~/stores/auth'

definePageMeta({ middleware: 'auth' })

/** `BookingResponse` from GET /api/bookings (the signed-in user's confirmed bookings). */
interface Booking {
  id: string
  entity_id: string
  entity_type: 'room' | 'resource'
  location_id: string
  booked_by: string
  start_time: string
  end_time: string
  title: string | null
  notes: string | null
  status: string
  admin_status: string
  created_at: string
}

/** `LocationResponse` from GET /api/locations. */
interface Location {
  id: string
  name: string
  address: string | null
  timezone: string | null
  active: boolean
}

interface BookingRow {
  id: string
  type: Booking['entity_type']
  typeLabel: string
  title: string
  day: string
  month: string
  weekday: string
  fullDate: string
  time: string
}

const MAX_ROWS = 5

const auth = useAuthStore()
const { get } = useApi()
const { t, locale } = useI18n()

const state = ref<'loading' | 'ready' | 'error'>('loading')
const upcoming = ref<Booking[]>([])
const locations = ref<Location[]>([])

// i18n locale code → BCP 47 tag for Intl.
const intlLocale = computed(() => (locale.value === 'en' ? 'en-GB' : 'sv-SE'))

const greeting = computed(() => {
  const firstName = auth.user?.name?.trim().split(/\s+/)[0]
  return firstName ? t('dashboard.greeting', { name: firstName }) : t('dashboard.greetingNoName')
})

const todayLine = computed(() => {
  const date = format(new Date(), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
  const home = locations.value.find(l => l.id === auth.user?.defaultLocationId)
  return home ? `${date} · ${home.name}` : date
})

const rows = computed<BookingRow[]>(() =>
  upcoming.value.slice(0, MAX_ROWS).map((b) => {
    // Show times in the location's zone (slots are built there, P0-5); else the browser's.
    const timeZone = locations.value.find(l => l.id === b.location_id)?.timezone ?? undefined
    const start = new Date(b.start_time)
    const end = new Date(b.end_time)
    const hm: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit' }
    const typeLabel = t(b.entity_type === 'room' ? 'dashboard.type.room' : 'dashboard.type.resource')
    return {
      id: b.id,
      type: b.entity_type,
      typeLabel,
      title: b.title?.trim() || typeLabel,
      day: format(start, { day: 'numeric' }, timeZone),
      month: format(start, { month: 'short' }, timeZone),
      weekday: format(start, { weekday: 'short' }, timeZone),
      fullDate: format(start, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }, timeZone),
      time: `${format(start, hm, timeZone)}–${format(end, hm, timeZone)}`,
    }
  }),
)

function format(date: Date, options: Intl.DateTimeFormatOptions, timeZone?: string): string {
  try {
    return new Intl.DateTimeFormat(intlLocale.value, { ...options, timeZone }).format(date)
  } catch {
    // Unknown zone name: fall back to the browser's zone rather than breaking the page.
    return new Intl.DateTimeFormat(intlLocale.value, options).format(date)
  }
}

async function loadBookings() {
  state.value = 'loading'
  try {
    const bookings = await get<Booking[]>('/api/bookings')
    const now = Date.now()
    upcoming.value = bookings
      .filter(b => new Date(b.start_time).getTime() > now)
      .sort((a, b) => new Date(a.start_time).getTime() - new Date(b.start_time).getTime())
    state.value = 'ready'
  } catch {
    // No logging: the response could carry booking data (no personal data in logs).
    state.value = 'error'
  }
}

async function loadLocations() {
  try {
    locations.value = await get<Location[]>('/api/locations')
  } catch {
    // Optional context only: show the date without a location, times in the browser's zone.
  }
}

onMounted(() => {
  loadLocations()
  loadBookings()
})
</script>
