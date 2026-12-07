<template>
  <div class="w-full max-w-[480px] mx-auto" style="animation: fadeIn 0.5s ease-out both">

    <!-- Photo slot -->
    <div class="w-full h-[200px] rounded-t-[12px] overflow-hidden relative bg-gradient-to-br from-[#D6D1C9] via-[#C8C1B7] to-[#BEB6AA]">
      <span class="absolute bottom-[14px] left-4 bg-white/75 px-3 py-1 rounded-[6px] text-[0.78rem] font-medium text-[#777]">
        Ert foto här — simuleringsmiljö eller lokalen
      </span>
    </div>

    <!-- Card -->
    <div class="bg-white border border-border border-t-0 rounded-b-[12px] px-8 py-9">

      <!-- Magic link sent state -->
      <div v-if="state === 'success'" class="text-center py-2" style="animation: fadeIn 0.3s ease-out both">
        <div class="w-12 h-12 bg-rjl-red-pale rounded-full flex items-center justify-center mx-auto mb-4">
          <svg class="w-[22px] h-[22px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <path d="M20 6L9 17l-5-5"/>
          </svg>
        </div>
        <h3 class="font-serif text-[1.2rem] mb-1.5">{{ t('auth.login.sentTitle') }}</h3>
        <p class="text-[0.92rem] text-[#555] leading-[1.55]">
          {{ t('auth.login.sentTo') }}<br>
          <span class="font-semibold text-[#1C1C1C]">{{ email }}</span>
        </p>
        <button class="inline-block mt-4 text-[0.88rem] text-rjl-red font-medium hover:underline" @click="resetState">
          {{ t('auth.login.back') }}
        </button>
      </div>

      <!-- Default: magic link form -->
      <div v-else>
        <div class="text-center mb-7">
          <h1 ref="heading" tabindex="-1" class="font-serif text-[1.7rem] font-bold tracking-[-0.02em] mb-2.5 leading-[1.25]">Välkommen till Metodikum</h1>
          <p class="text-[0.95rem] leading-[1.6] text-[#555] max-w-[380px] mx-auto">Logga in för att boka lokaler och utrustning för simuleringsträning, färdighetsträning och utbildning.</p>
        </div>

        <div class="mb-4">
          <label class="block text-[0.85rem] font-semibold mb-1.5" for="email">{{ t('auth.login.emailLabel') }}</label>
          <input
            id="email"
            v-model="email"
            type="email"
            :placeholder="t('auth.login.emailPlaceholder')"
            autocomplete="email"
            spellcheck="false"
            class="w-full px-[14px] py-3 text-base font-sans border-[1.5px] border-border rounded-[8px] bg-surface text-[#1C1C1C] outline-none transition-all duration-200 focus:border-rjl-red focus:shadow-[0_0_0_3px_rgba(200,16,46,0.07)] focus:bg-white placeholder:text-[#bbb]"
            :class="{ 'border-[#B42318] shadow-[0_0_0_3px_rgba(180,35,24,0.1)]': emailError }"
            :aria-invalid="emailError"
            :aria-describedby="emailError ? 'email-invalid' : rateLimited ? 'email-rate-limited' : undefined"
            @keydown.enter="sendMagicLink"
            @input="emailError = false"
          />
          <p v-if="emailError" id="email-invalid" role="alert" class="text-[0.78rem] text-[#B42318] mt-1.5">{{ t('auth.login.emailInvalid') }}</p>
          <p v-if="rateLimited" id="email-rate-limited" role="alert" class="text-[0.78rem] text-[#B42318] mt-1.5">{{ t('auth.tooManyAttempts') }}</p>
        </div>

        <button
          class="w-full py-[13px] text-base font-semibold font-sans text-white bg-rjl-red border-none rounded-[8px] cursor-pointer transition-all duration-150 mt-1 hover:bg-rjl-red-dark active:scale-[0.985]"
          :disabled="loading"
          @click="sendMagicLink"
        >
          {{ loading ? t('auth.login.sending') : t('auth.login.send') }}
        </button>
      </div>
    </div>

  </div>
</template>

<script setup lang="ts">
definePageMeta({ layout: 'auth' })

// Magic link only: password login has no backend (it may come back with P1-4).
type AuthState = 'magic' | 'success'

const state = ref<AuthState>('magic')
const email = ref('')
const loading = ref(false)
const emailError = ref(false)
const rateLimited = ref(false)
const { t } = useI18n()
const heading = ref<HTMLHeadingElement | null>(null)

// After a route change (e.g. signing out) focus stays on <body>: move it to the page
// heading so screen reader users hear where they are (spec P0-7-sign-out).
onMounted(() => heading.value?.focus())

async function sendMagicLink() {
  const val = email.value.trim()
  if (!val || !val.includes('@')) {
    emailError.value = true
    return
  }
  loading.value = true
  rateLimited.value = false
  try {
    await useApi().post('/api/auth/magic-link', { email: val }, { redirectOn401: false })
  } catch (error) {
    // Too many requests (per address or per network): say so, and let them retry later.
    if ((error as { response?: { status?: number } }).response?.status === 429) {
      rateLimited.value = true
      return
    }
    // Any other error: still show success, so the page never reveals if an address exists.
  } finally {
    loading.value = false
  }
  state.value = 'success'
}

function resetState() {
  state.value = 'magic'
  emailError.value = false
  rateLimited.value = false
}
</script>

<style>
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(12px); }
  to   { opacity: 1; transform: translateY(0); }
}
</style>