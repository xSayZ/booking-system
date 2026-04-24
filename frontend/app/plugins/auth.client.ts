export default defineNuxtPlugin(async () => {
  const auth = useAuthStore()
  auth.loadFromStorage()
  if (auth.token) {
    await auth.fetchUser()
  }
})