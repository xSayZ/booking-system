export function useApi() {
  const config = useRuntimeConfig()
  const auth = useAuthStore()

  async function get<T>(path: string): Promise<T> {
    return $fetch<T>(path, {
      baseURL: config.public.apiBase,
      headers: auth.token
        ? { Authorization: `Bearer ${auth.token}` }
        : {},
    })
  }

  async function post<T>(path: string, body: Record<string, unknown>): Promise<T> {
    return $fetch<T>(path, {
      baseURL: config.public.apiBase,
      method: 'POST',
      body,
      headers: auth.token
        ? { Authorization: `Bearer ${auth.token}` }
        : {},
    })
  }

  async function patch<T>(path: string, body: Record<string, unknown>): Promise<T> {
    return $fetch<T>(path, {
      baseURL: config.public.apiBase,
      method: 'PATCH',
      body,
      headers: auth.token
        ? { Authorization: `Bearer ${auth.token}` }
        : {},
    })
  }

  async function del<T>(path: string): Promise<T> {
    return $fetch<T>(path, {
      baseURL: config.public.apiBase,
      method: 'DELETE',
      headers: auth.token
        ? { Authorization: `Bearer ${auth.token}` }
        : {},
    })
  }

  return { get, post, patch, del }
}