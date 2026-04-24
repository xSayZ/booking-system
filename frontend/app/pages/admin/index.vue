<template>
  <div class="p-6">
    <h1 class="font-serif text-[1.3rem] font-bold mb-1">Översikt</h1>
    <p class="text-[0.78rem] text-[#4B5563]">Adminpanel — Metodikum</p>
  </div>
</template>

<script setup lang="ts">
definePageMeta({
  layout: 'admin',
  middleware: 'auth'
})
</script>