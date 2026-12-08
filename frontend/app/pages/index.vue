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
        <h3 class="font-serif text-[1.2rem] mb-1.5">Länk skickad!</h3>
        <p class="text-[0.92rem] text-[#555] leading-[1.55]">
          Vi har skickat en inloggningslänk till<br>
          <span class="font-semibold text-[#1C1C1C]">{{ email }}</span>
        </p>
        <button class="inline-block mt-4 text-[0.88rem] text-rjl-red font-medium hover:underline" @click="resetState">
          ← Tillbaka
        </button>
      </div>

      <!-- Password login state -->
      <div v-else-if="state === 'password'" style="animation: fadeIn 0.3s ease-out both">
        <div class="text-center mb-7">
          <h1 class="font-serif text-[1.7rem] font-bold tracking-[-0.02em] mb-2.5 leading-[1.25]">Logga in</h1>
          <p class="text-[0.95rem] leading-[1.6] text-[#555] max-w-[380px] mx-auto">Ange ditt lösenord för att fortsätta.</p>
        </div>
        <div class="mb-4">
          <label class="block text-[0.85rem] font-semibold mb-1.5">E-postadress</label>
          <input
            :value="email"
            type="email"
            class="w-full px-[14px] py-3 text-base font-sans border-[1.5px] border-border rounded-[8px] bg-surface text-[#1C1C1C] outline-none transition-all duration-200 focus:border-rjl-red focus:shadow-[0_0_0_3px_rgba(200,16,46,0.07)] focus:bg-white"
            readonly
          />
        </div>
        <div class="mb-4">
          <label class="block text-[0.85rem] font-semibold mb-1.5">Lösenord</label>
          <input
            v-model="password"
            type="password"
            placeholder="Ditt lösenord"
            autocomplete="current-password"
            class="w-full px-[14px] py-3 text-base font-sans border-[1.5px] border-border rounded-[8px] bg-surface text-[#1C1C1C] outline-none transition-all duration-200 focus:border-rjl-red focus:shadow-[0_0_0_3px_rgba(200,16,46,0.07)] focus:bg-white"
            :class="{ 'border-[#B42318] shadow-[0_0_0_3px_rgba(180,35,24,0.1)]': passwordError }"
            :aria-invalid="passwordError"
            :aria-describedby="passwordError ? 'password-error' : undefined"
            @keydown.enter="loginWithPassword"
            @input="passwordError = false"
          />
          <p v-if="passwordError" id="password-error" role="alert" class="text-[0.78rem] text-[#B42318] mt-1.5">Fel lösenord. Försök igen.</p>
        </div>
        <button
          class="w-full py-[13px] text-base font-semibold font-sans text-white bg-rjl-red border-none rounded-[8px] cursor-pointer transition-all duration-150 mt-1 hover:bg-rjl-red-dark active:scale-[0.985]"
          :disabled="loading"
          @click="loginWithPassword"
        >
          {{ loading ? 'Loggar in…' : 'Logga in' }}
        </button>
        <button class="w-full mt-3 text-[0.88rem] text-[#999] hover:text-[#555] transition-colors bg-none border-none cursor-pointer" @click="resetState">
          ← Tillbaka
        </button>
      </div>

      <!-- Default: magic link form -->
      <div v-else>
        <div class="text-center mb-7">
          <h1 ref="heading" tabindex="-1" class="font-serif text-[1.7rem] font-bold tracking-[-0.02em] mb-2.5 leading-[1.25]">Välkommen till Metodikum</h1>
          <p class="text-[0.95rem] leading-[1.6] text-[#555] max-w-[380px] mx-auto">Logga in för att boka lokaler och utrustning för simuleringsträning, färdighetsträning och utbildning.</p>
        </div>

        <div class="mb-4">
          <label class="block text-[0.85rem] font-semibold mb-1.5" for="email">E-postadress</label>
          <input
            id="email"
            v-model="email"
            type="email"
            placeholder="namn@rjl.se"
            autocomplete="email"
            spellcheck="false"
            class="w-full px-[14px] py-3 text-base font-sans border-[1.5px] border-border rounded-[8px] bg-surface text-[#1C1C1C] outline-none transition-all duration-200 focus:border-rjl-red focus:shadow-[0_0_0_3px_rgba(200,16,46,0.07)] focus:bg-white placeholder:text-[#bbb]"
            :class="{ 'border-[#B42318] shadow-[0_0_0_3px_rgba(180,35,24,0.1)]': emailError }"
            :aria-describedby="rateLimited ? 'email-rate-limited' : undefined"
            @keydown.enter="sendMagicLink"
            @input="emailError = false"
          />
          <p v-if="rateLimited" id="email-rate-limited" role="alert" class="text-[0.78rem] text-[#B42318] mt-1.5">{{ t('auth.tooManyAttempts') }}</p>
        </div>

        <button
          class="w-full py-[13px] text-base font-semibold font-sans text-white bg-rjl-red border-none rounded-[8px] cursor-pointer transition-all duration-150 mt-1 hover:bg-rjl-red-dark active:scale-[0.985]"
          :disabled="loading"
          @click="sendMagicLink"
        >
          {{ loading ? 'Skickar…' : 'Skicka inloggningslänk' }}
        </button>

        <div class="flex items-center gap-3 my-5 text-[#999] text-[0.8rem] tracking-[0.04em] before:content-[''] before:flex-1 before:h-px before:bg-border after:content-[''] after:flex-1 after:h-px after:bg-border">
          eller
        </div>

        <button
          class="w-full py-3 text-[0.95rem] font-medium font-sans text-[#1C1C1C] bg-white border-[1.5px] border-border rounded-[8px] cursor-pointer transition-all duration-150 hover:bg-surface hover:border-[#ccc]"
          @click="state = 'password'"
        >
          Logga in med lösenord
        </button>

        <div class="mt-5 text-center text-[0.85rem] text-[#999] leading-[1.6]">
          Saknar du konto? <NuxtLink to="/auth/register" class="text-rjl-red no-underline font-medium hover:underline">Skapa ett konto</NuxtLink>
        </div>
      </div>
    </div>

    <!-- SimSupport link -->
    <a href="/simsupport" class="flex items-center justify-between mt-4 px-6 py-5 bg-white border border-border rounded-[12px] no-underline text-[#1C1C1C] transition-all duration-150 hover:border-rjl-red hover:shadow-[0_2px_12px_rgba(200,16,46,0.08)] cursor-pointer group">
      <div class="flex items-center gap-[14px]">
        <div class="w-[46px] h-[46px] bg-rjl-red-pale rounded-[10px] flex items-center justify-center flex-shrink-0">
          <svg class="w-[23px] h-[23px] text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z"/>
          </svg>
        </div>
        <h3 class="text-[1.05rem] font-semibold">SimSupport</h3>
      </div>
      <span class="text-rjl-red text-[1.4rem] font-semibold flex-shrink-0 transition-transform duration-150 group-hover:translate-x-[3px]">→</span>
    </a>

  </div>
</template>

<script setup lang="ts">
definePageMeta({ layout: 'auth' })

type AuthState = 'magic' | 'password' | 'success'

const state = ref<AuthState>('magic')
const email = ref('')
const password = ref('')
const loading = ref(false)
const emailError = ref(false)
const passwordError = ref(false)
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

async function loginWithPassword() {
  if (!password.value) return
  loading.value = true
  passwordError.value = false
  try {
    await navigateTo('/dashboard')
  } catch {
    passwordError.value = true
  } finally {
    loading.value = false
  }
}

function resetState() {
  state.value = 'magic'
  password.value = ''
  passwordError.value = false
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