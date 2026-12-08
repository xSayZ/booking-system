interface RequestOptions {
  /** On 401, clear the signed-in user and go to the login page (default: true). */
  redirectOn401?: boolean
}

// Every API call is same-origin (ADR 0001): the browser attaches the httpOnly session cookie
// itself (`credentials: 'same-origin'`). Unsafe methods need the X-Requested-With header, the
// backend's CSRF check (ADR 0003); it is sent on every call.
export function useApi() {
  const config = useRuntimeConfig()

  async function request<T>(
    path: string,
    init: { method?: 'GET' | 'POST' | 'PATCH' | 'DELETE', body?: Record<string, unknown> },
    { redirectOn401 = true }: RequestOptions = {},
  ): Promise<T> {
    try {
      return await $fetch<T>(path, {
        baseURL: config.public.apiBase,
        credentials: 'same-origin',
        headers: { 'X-Requested-With': 'XMLHttpRequest' },
        ...init,
      })
    } catch (error) {
      if (redirectOn401 && (error as { response?: { status?: number } }).response?.status === 401) {
        useAuthStore().clearSession()
        await navigateTo('/')
      }
      throw error
    }
  }

  function get<T>(path: string, options?: RequestOptions): Promise<T> {
    return request<T>(path, {}, options)
  }

  function post<T>(path: string, body: Record<string, unknown>, options?: RequestOptions): Promise<T> {
    return request<T>(path, { method: 'POST', body }, options)
  }

  function patch<T>(path: string, body: Record<string, unknown>, options?: RequestOptions): Promise<T> {
    return request<T>(path, { method: 'PATCH', body }, options)
  }

  function del<T>(path: string, options?: RequestOptions): Promise<T> {
    return request<T>(path, { method: 'DELETE' }, options)
  }

  return { get, post, patch, del }
}
