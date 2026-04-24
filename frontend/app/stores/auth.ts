import { defineStore } from 'pinia'

interface User {
  id: string
  name: string
  email: string
  locale: string
  department: string | null
  verksamhet: string | null
  phone: string | null
  isAdmin: boolean
  isSuperAdmin: boolean
  defaultLocationId: string | null
}

export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const token = ref<string | null>(null)
  const loading = ref(false)

  const isAuthenticated = computed(() => !!token.value && !!user.value)
  const initials = computed(() => {
    if (!user.value) return ''
    return user.value.name
      .split(' ')
      .map(n => n[0])
      .join('')
      .toUpperCase()
      .slice(0, 2)
  })

  function setToken(t: string) {
    token.value = t
    if (import.meta.client) {
      localStorage.setItem('auth_token', t)
    }
  }

  function loadFromStorage() {
    if (import.meta.client) {
      const stored = localStorage.getItem('auth_token')
      if (stored) token.value = stored
    }
  }

    async function fetchUser() {
      if (!token.value) return
      loading.value = true
      try {
        const config = useRuntimeConfig()
        const data = await $fetch<any>('/api/users/me', {
          baseURL: config.public.apiBase,
          headers: { Authorization: `Bearer ${token.value}` }
        })
        user.value = {
          id: data.id,
          name: data.name,
          email: data.email,
          locale: data.locale,
          department: data.department,
          verksamhet: data.verksamhet,
          phone: data.phone,
          isAdmin: data.is_admin,
          isSuperAdmin: data.is_super_admin,
          defaultLocationId: data.default_location_id,
        }
      } catch {
        logout()
      } finally {
        loading.value = false
      }
    }

  function logout() {
    user.value = null
    token.value = null
    if (import.meta.client) {
      localStorage.removeItem('auth_token')
    }
    navigateTo('/')
  }

  return {
    user,
    token,
    loading,
    isAuthenticated,
    initials,
    setToken,
    loadFromStorage,
    fetchUser,
    logout,
  }
})