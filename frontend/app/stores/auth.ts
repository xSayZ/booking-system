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

/** The user as the API returns it (`/api/users/me`, magic-link exchange). */
export interface ApiUser {
  id: string
  name: string
  email: string
  locale: string
  department: string | null
  verksamhet: string | null
  phone: string | null
  is_admin: boolean
  is_super_admin: boolean
  default_location_id: string | null
}

// The session is an httpOnly cookie the browser sends by itself (ADR 0003). This store only
// mirrors who is signed in; it never sees or stores a credential.
export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const loading = ref(false)

  const isAuthenticated = computed(() => !!user.value)
  const initials = computed(() => {
    if (!user.value) return ''
    return user.value.name
      .split(' ')
      .map(n => n[0])
      .join('')
      .toUpperCase()
      .slice(0, 2)
  })

  function setUser(data: ApiUser) {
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
  }

  /** Load the signed-in user from the session cookie. No session (401): signed out. */
  async function fetchUser() {
    loading.value = true
    try {
      setUser(await useApi().get<ApiUser>('/api/users/me', { redirectOn401: false }))
    } catch {
      user.value = null
    } finally {
      loading.value = false
    }
  }

  /** Forget the user locally (the server already considers the session gone). */
  function clearSession() {
    user.value = null
  }

  /**
   * End the session. Clears locally only once the server confirms it (2xx) or says there is
   * no session any more (401). On a 5xx or network error the server session may still be
   * alive, so the user stays signed in here and the caller shows an error with a retry
   * (a shared ward computer must not look signed out while it isn't). Returns success.
   */
  async function logout(): Promise<boolean> {
    try {
      await useApi().post('/api/auth/logout', {}, { redirectOn401: false })
    } catch (error) {
      if ((error as { response?: { status?: number } }).response?.status !== 401) {
        return false
      }
    }
    clearSession()
    await navigateTo('/')
    return true
  }

  return {
    user,
    loading,
    isAuthenticated,
    initials,
    setUser,
    fetchUser,
    clearSession,
    logout,
  }
})
