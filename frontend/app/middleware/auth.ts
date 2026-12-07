export default defineNuxtRouteMiddleware(() => {
  // The auth plugin has already asked the server who is signed in (session cookie).
  const auth = useAuthStore()

  if (!auth.isAuthenticated) {
    return navigateTo('/')
  }
})
