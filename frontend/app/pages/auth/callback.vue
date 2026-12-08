<template>
  <div class="w-full max-w-[480px] mx-auto text-center" style="animation: fadeIn 0.5s ease-out both">
    <div class="bg-white border border-border rounded-[12px] px-8 py-12">

      <!-- Loading -->
      <div v-if="state === 'loading'">
        <div class="w-12 h-12 border-[3px] border-border border-t-rjl-red rounded-full animate-spin mx-auto mb-6" />
        <h3 class="font-serif text-[1.2rem] mb-2">Verifierar länk…</h3>
        <p class="text-[0.88rem] text-[#999]">Du omdirigeras strax.</p>
      </div>

      <!-- Success -->
      <div v-else-if="state === 'success'">
        <div class="w-12 h-12 bg-rjl-red-pale rounded-full flex items-center justify-center mx-auto mb-4">
          <svg class="w-[22px] h-[22px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
            <path d="M20 6L9 17l-5-5"/>
          </svg>
        </div>
        <h3 class="font-serif text-[1.2rem] mb-2">Inloggad!</h3>
        <p class="text-[0.88rem] text-[#999]">Omdirigerar till din sida…</p>
      </div>

      <!-- Error -->
      <div v-else>
        <div class="w-12 h-12 bg-[#FDF0F2] rounded-full flex items-center justify-center mx-auto mb-4">
          <svg class="w-[22px] h-[22px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5">
            <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
          </svg>
        </div>
        <h3 class="font-serif text-[1.2rem] mb-2">Länken är ogiltig</h3>
        <p class="text-[0.88rem] text-[#999] mb-6">Länken har redan använts eller har gått ut. Begär en ny.</p>
        <NuxtLink to="/" class="inline-block px-6 py-3 bg-rjl-red text-white text-[0.88rem] font-semibold rounded-[8px] no-underline hover:bg-rjl-red-dark transition-colors">
          Tillbaka till inloggning
        </NuxtLink>
      </div>

    </div>
  </div>
</template>

<script setup lang="ts">
import type { ApiUser } from '~/stores/auth'

definePageMeta({ layout: 'auth' })

type CallbackState = 'loading' | 'success' | 'error'

const state = ref<CallbackState>('loading')
const route = useRoute()
const auth = useAuthStore()
const api = useApi()

onMounted(async () => {
  const token = route.query.token as string

  if (!token) {
    state.value = 'error'
    return
  }

  try {
    // Sets the httpOnly session cookie and returns the signed-in user (ADR 0003). A POST
    // (with useApi's X-Requested-With header), never a GET: no login CSRF.
    const data = await api.post<ApiUser>(
      '/api/auth/magic-link/exchange',
      { token },
      { redirectOn401: false },
    )
    auth.setUser(data)

    state.value = 'success'
    await new Promise(r => setTimeout(r, 800))
    await navigateTo('/dashboard')
  } catch {
    state.value = 'error'
  }
})
</script>

<style>
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(12px); }
  to   { opacity: 1; transform: translateY(0); }
}
</style>