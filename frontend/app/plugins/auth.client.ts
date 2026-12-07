export default defineNuxtPlugin(async () => {
  // Auth state comes from the server on load: the httpOnly session cookie isn't readable here.
  const auth = useAuthStore()
  await auth.fetchUser()
})
