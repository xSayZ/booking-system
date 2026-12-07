<template>
  <div class="w-full max-w-[480px] mx-auto" style="animation: fadeIn 0.5s ease-out both">
    <div class="bg-white border border-border rounded-[12px] px-8 py-10">

      <!-- Success state -->
      <div v-if="success" class="text-center py-2" style="animation: fadeIn 0.3s ease-out both">
        <div class="w-[52px] h-[52px] bg-rjl-red-pale rounded-full flex items-center justify-center mx-auto mb-[18px]">
          <svg class="w-6 h-6 text-rjl-red" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <path d="M20 6L9 17l-5-5"/>
          </svg>
        </div>
        <h3 class="font-serif text-[1.25rem] mb-2">Konto skapat!</h3>
        <p class="text-[0.92rem] text-[#555] leading-[1.6]">
          Välkommen, <span class="font-semibold text-[#1C1C1C]">{{ firstName }}</span>.<br>
          Ditt konto är redo att användas.
        </p>
        <NuxtLink
          to="/dashboard"
          class="inline-block mt-5 px-7 py-3 text-[0.95rem] font-semibold text-white bg-rjl-red rounded-[8px] no-underline transition-colors hover:bg-rjl-red-dark"
        >
          Börja boka
        </NuxtLink>
      </div>

      <!-- Registration form -->
      <div v-else>
        <div class="text-center mb-8">
          <h1 class="font-serif text-[1.7rem] font-bold tracking-[-0.02em] mb-2.5 leading-[1.25]">Välkommen ombord!</h1>
          <p class="text-[0.95rem] leading-[1.6] text-[#555] max-w-[380px] mx-auto">Skapa ditt konto för att börja boka lokaler och utrustning på Metodikum.</p>
        </div>

        <!-- Step indicator -->
        <div class="flex items-center justify-center gap-2 mb-7">
          <div class="w-[10px] h-[10px] rounded-full transition-all duration-300" :class="step === 1 ? 'bg-rjl-red scale-[1.15]' : 'bg-border'" />
          <div class="w-10 h-[2px] transition-colors duration-300" :class="step === 2 ? 'bg-rjl-red' : 'bg-border'" />
          <div class="w-[10px] h-[10px] rounded-full transition-all duration-300" :class="step === 2 ? 'bg-rjl-red scale-[1.15]' : 'bg-border'" />
        </div>

        <!-- Step 1 -->
        <div v-if="step === 1" style="animation: fadeIn 0.35s ease-out both">
          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">Ditt namn</label>
            <input
              v-model="form.name"
              type="text"
              placeholder="Förnamn Efternamn"
              autocomplete="name"
              spellcheck="false"
              class="input-field"
              :class="{ 'input-error': errors.name }"
              @input="errors.name = false"
              @keydown.enter="passwordInput?.focus()"
            />
          </div>

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">E-postadress</label>
            <input
              :value="form.email"
              type="email"
              readonly
              class="input-field bg-[#F0EEEA] text-[#555] cursor-default focus:border-border focus:shadow-none"
            />
            <p class="text-[0.78rem] text-[#999] mt-1.5">Kopplad till din inbjudan.</p>
          </div>

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">Välj lösenord</label>
            <input
              ref="passwordInput"
              v-model="form.password"
              type="password"
              placeholder="Minst 8 tecken"
              autocomplete="new-password"
              class="input-field"
              :class="{ 'input-error': errors.password }"
              @input="errors.password = false"
              @keydown.enter="nextStep"
            />
            <p v-if="errors.password" class="text-[0.78rem] text-[#B42318] mt-1.5">Lösenordet måste vara minst 8 tecken.</p>
          </div>

          <button class="btn-primary" @click="nextStep">Fortsätt</button>

          <div class="mt-6 text-center text-[0.88rem] text-[#555] leading-[1.6]">
            Redan ett konto? <NuxtLink to="/" class="text-rjl-red no-underline font-semibold hover:underline">Logga in</NuxtLink>
          </div>
        </div>

        <!-- Step 2 -->
        <div v-else style="animation: fadeIn 0.35s ease-out both">

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">Verksamhet</label>
            <select v-model="form.verksamhet" class="input-field select-field" :class="{ 'input-error': errors.verksamhet }" @change="errors.verksamhet = false; form.department = ''">
              <option value="">Välj verksamhet</option>
              <option>Medicinkliniken</option>
              <option>Kirurgkliniken</option>
              <option>Ortopedkliniken</option>
              <option>Anästesi & intensivvård</option>
              <option>Primärvård</option>
              <option>Ambulanssjukvården</option>
              <option>Psykiatri</option>
              <option>Rehabilitering</option>
            </select>
          </div>

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">Avd / Mott / V.C</label>
            <select v-model="form.department" class="input-field select-field" :class="{ 'input-error': errors.department }" @change="errors.department = false">
              <option value="">Välj avdelning, mottagning eller vårdcentral</option>
              <option>Avd 32</option>
              <option>Avd 34</option>
              <option>Akutmottagningen</option>
              <option>Kardiologmottagningen</option>
              <option>BB & förlossning</option>
              <option>Vårdcentral Ryhov</option>
              <option>Vårdcentral Öxnehöga</option>
              <option>Vårdcentral Huskvarna</option>
            </select>
            <p class="text-[0.78rem] text-[#999] mt-1.5">Filtreras automatiskt utifrån vald verksamhet.</p>
          </div>

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">Tjänstgöringsort</label>
            <select v-model="form.location" class="input-field select-field" :class="{ 'input-error': errors.location }" @change="errors.location = false">
              <option value="">Välj tjänstgöringsort</option>
              <option>Länssjukhuset Ryhov, Jönköping</option>
              <option>Höglandssjukhuset, Eksjö</option>
              <option>Värnamo sjukhus</option>
            </select>
          </div>

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">
              Roller Instruktör <span class="font-normal text-[#999]">(valfritt)</span>
            </label>
            <select v-model="form.role" class="input-field select-field">
              <option value="">Ingen instruktörsroll</option>
              <option>HLR-instruktör</option>
              <option>Klinisk tränare</option>
              <option>Simuleringshandledare</option>
              <option>AMLS-instruktör</option>
            </select>
          </div>

          <div class="mb-[18px]">
            <label class="block text-[0.85rem] font-semibold mb-1.5">
              Telefon arbete <span class="font-normal text-[#999]">(valfritt)</span>
            </label>
            <input v-model="form.phone" type="tel" placeholder="010-242 00 00" autocomplete="tel" class="input-field" />
          </div>

          <p class="text-[0.82rem] text-[#999] leading-[1.55] text-center mb-1.5">
            Saknas något i listorna? <a href="mailto:metodikum@rjl.se" class="text-rjl-red font-medium no-underline hover:underline">Kontakta oss</a> så lägger vi till det.
          </p>

          <button class="btn-primary" :disabled="loading" @click="submitForm">
            {{ loading ? 'Skapar konto…' : 'Skapa konto' }}
          </button>
          <button class="w-full mt-2.5 py-3 text-[0.95rem] font-medium text-[#555] bg-transparent border-none rounded-[8px] cursor-pointer transition-colors hover:text-[#1C1C1C]" @click="step = 1">
            ← Tillbaka
          </button>
        </div>
      </div>

    </div>
  </div>
</template>

<script setup lang="ts">
definePageMeta({ layout: 'auth' })

const route = useRoute()
const passwordInput = ref<HTMLInputElement | null>(null)
const step = ref(1)
const success = ref(false)
const loading = ref(false)

const form = reactive({
  name: '',
  email: (route.query.email as string) || '',
  password: '',
  verksamhet: '',
  department: '',
  location: '',
  role: '',
  phone: '',
})

const errors = reactive({
  name: false,
  password: false,
  verksamhet: false,
  department: false,
  location: false,
})

const firstName = computed(() => form.name.trim().split(' ')[0])

function nextStep() {
  let valid = true
  if (!form.name.trim()) { errors.name = true; valid = false }
  if (form.password.length > 0 && form.password.length < 8) { errors.password = true; valid = false }
  if (valid) step.value = 2
}

async function submitForm() {
  let valid = true
  if (!form.verksamhet) { errors.verksamhet = true; valid = false }
  if (!form.department) { errors.department = true; valid = false }
  if (!form.location) { errors.location = true; valid = false }
  if (!valid) return

  loading.value = true
  try {
    // No backend endpoint exists yet (this page goes with the password UI in P0-9). Go
    // through useApi so the call at least carries the CSRF header and same-origin cookie.
    await useApi().post('/api/auth/register', {
      name: form.name,
      email: form.email,
      password: form.password || undefined,
      verksamhet: form.verksamhet,
      department: form.department,
      location: form.location,
      role: form.role || undefined,
      phone: form.phone || undefined,
    }, { redirectOn401: false })
    success.value = true
  } catch {
    // Not logged: the error could echo the submitted name, e-mail or phone number.
  } finally {
    loading.value = false
  }
}
</script>

<style>
.input-field {
  @apply w-full px-[14px] py-3 text-base font-sans border-[1.5px] border-border rounded-[8px] bg-surface text-[#1C1C1C] outline-none transition-all duration-200;
  @apply focus:border-rjl-red focus:shadow-[0_0_0_3px_rgba(200,16,46,0.07)] focus:bg-white;
}
.input-field::placeholder { color: #bbb; }
.input-error {
  @apply border-[#B42318] shadow-[0_0_0_3px_rgba(180,35,24,0.1)];
}
.select-field {
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='%23999' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'%3E%3C/polyline%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: right 14px center;
  @apply pr-10 cursor-pointer appearance-none;
}
.btn-primary {
  @apply w-full py-[13px] text-base font-semibold font-sans text-white bg-rjl-red border-none rounded-[8px] cursor-pointer transition-all duration-150 mt-2;
  @apply hover:bg-rjl-red-dark active:scale-[0.985] disabled:opacity-60 disabled:cursor-not-allowed;
}
</style>
