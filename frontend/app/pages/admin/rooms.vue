<template>
  <div class="p-6">

    <!-- Page header -->
    <div class="flex items-end justify-between mb-6">
      <div>
        <h1 class="font-serif text-[1.3rem] font-bold tracking-[-0.02em] mb-0.5">Lokaler</h1>
        <p class="text-[0.78rem] text-[#4B5563]">Hantera bokningsbara lokaler per plats</p>
      </div>
      <button
        class="flex items-center gap-2 px-4 py-2 bg-rjl-red text-white text-[0.82rem] font-semibold rounded-[6px] transition-colors hover:bg-rjl-red-dark"
        @click="openAddModal"
      >
        <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
        Lägg till lokal
      </button>
    </div>

    <!-- Location tabs -->
    <div class="flex gap-1 mb-5 border-b border-[#E5E7EB]">
      <button
        v-for="loc in locations"
        :key="loc.id"
        class="px-4 py-2 text-[0.82rem] font-medium transition-all border-b-2 -mb-px"
        :class="activeLocationId === loc.id
          ? 'border-rjl-red text-rjl-red font-semibold'
          : 'border-transparent text-[#6B7280] hover:text-[#1C1C1C]'"
        @click="activeLocationId = loc.id"
      >
        {{ loc.name }}
      </button>
    </div>

    <!-- Loading -->
    <div v-if="loading" class="flex items-center justify-center py-20 text-[#9CA3AF] text-[0.82rem]">
      Laddar lokaler…
    </div>

    <!-- Empty state -->
    <div v-else-if="rooms.length === 0" class="text-center py-20">
      <div class="w-12 h-12 bg-[#F3F4F6] rounded-full flex items-center justify-center mx-auto mb-3">
        <svg class="w-5 h-5 text-[#9CA3AF]" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 21h18M3 9l9-7 9 7v11a2 2 0 01-2 2H5a2 2 0 01-2-2z"/></svg>
      </div>
      <p class="text-[0.88rem] font-medium text-[#4B5563] mb-1">Inga lokaler ännu</p>
      <p class="text-[0.78rem] text-[#9CA3AF]">Lägg till den första lokalen för denna plats.</p>
    </div>

    <!-- Rooms table -->
    <div v-else class="bg-white border border-[#E5E7EB] rounded-[10px] overflow-hidden">
      <table class="w-full">
        <thead>
          <tr class="border-b border-[#E5E7EB] bg-[#F9FAFB]">
            <th class="text-left px-4 py-3 text-[0.72rem] font-semibold text-[#6B7280] uppercase tracking-[0.05em]">Namn</th>
            <th class="text-left px-4 py-3 text-[0.72rem] font-semibold text-[#6B7280] uppercase tracking-[0.05em]">Kapacitet</th>
            <th class="text-left px-4 py-3 text-[0.72rem] font-semibold text-[#6B7280] uppercase tracking-[0.05em]">Våning</th>
            <th class="text-left px-4 py-3 text-[0.72rem] font-semibold text-[#6B7280] uppercase tracking-[0.05em]">Närvaro krävs</th>
            <th class="text-left px-4 py-3 text-[0.72rem] font-semibold text-[#6B7280] uppercase tracking-[0.05em]">Status</th>
            <th class="px-4 py-3" />
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="room in rooms"
            :key="room.id"
            class="border-b border-[#F3F4F6] last:border-0 hover:bg-[#F9FAFB] transition-colors"
          >
            <td class="px-4 py-3 text-[0.85rem] font-semibold">{{ room.name }}</td>
            <td class="px-4 py-3 text-[0.82rem] text-[#4B5563]">{{ room.capacity ? `${room.capacity} pers` : '—' }}</td>
            <td class="px-4 py-3 text-[0.82rem] text-[#4B5563]">{{ room.floor || '—' }}</td>
            <td class="px-4 py-3">
              <span
                class="text-[0.72rem] font-semibold px-2 py-0.5 rounded-full"
                :class="room.attendance_required ? 'bg-[#EFF6FF] text-[#2563EB]' : 'bg-[#F3F4F6] text-[#6B7280]'"
              >
                {{ room.attendance_required ? 'Ja' : 'Nej' }}
              </span>
            </td>
            <td class="px-4 py-3">
              <span class="text-[0.72rem] font-semibold px-2 py-0.5 rounded-full bg-[#E6F5ED] text-[#1B8C5A]">Aktiv</span>
            </td>
            <td class="px-4 py-3 text-right">
              <button
                class="text-[0.75rem] font-medium text-[#6B7280] border border-[#E5E7EB] px-3 py-1 rounded-[5px] hover:border-rjl-red hover:text-rjl-red transition-all"
                @click="editRoom(room)"
              >
                Redigera
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Add/Edit Modal -->
    <div v-if="modalOpen" class="fixed inset-0 bg-black/50 z-50 flex items-center justify-center p-4">
      <div class="bg-white rounded-[10px] w-full max-w-[480px] shadow-xl" style="animation: fadeIn 0.2s ease-out both">
        <div class="flex items-center justify-between px-6 py-4 border-b border-[#E5E7EB]">
          <h2 class="font-serif text-[1.05rem] font-semibold">{{ editingRoom ? 'Redigera lokal' : 'Lägg till lokal' }}</h2>
          <button class="text-[#9CA3AF] hover:text-[#1C1C1C] transition-colors" @click="closeModal">
            <svg class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
          </button>
        </div>

        <div class="px-6 py-5 space-y-4">
          <div>
            <label class="block text-[0.8rem] font-semibold mb-1.5">Namn <span class="text-rjl-red">*</span></label>
            <input v-model="form.name" type="text" placeholder="t.ex. Konferens L" class="admin-input" :class="{ 'border-[#D94F4F]': errors.name }" />
          </div>
          <div class="grid grid-cols-2 gap-3">
            <div>
              <label class="block text-[0.8rem] font-semibold mb-1.5">Kapacitet</label>
              <input v-model.number="form.capacity" type="number" min="1" placeholder="t.ex. 20" class="admin-input" />
            </div>
            <div>
              <label class="block text-[0.8rem] font-semibold mb-1.5">Våning</label>
              <input v-model="form.floor" type="text" placeholder="t.ex. Plan 2" class="admin-input" />
            </div>
          </div>
          <div>
            <label class="block text-[0.8rem] font-semibold mb-1.5">Adressdetalj</label>
            <input v-model="form.address_detail" type="text" placeholder="t.ex. Ingång B, hiss till vänster" class="admin-input" />
          </div>
          <div class="flex items-center gap-3">
            <input id="attendance" v-model="form.attendance_required" type="checkbox" class="w-4 h-4 accent-rjl-red" />
            <label for="attendance" class="text-[0.82rem] font-medium cursor-pointer">Närvaro krävs för denna lokal</label>
          </div>
        </div>

        <div class="flex items-center justify-end gap-2 px-6 py-4 border-t border-[#E5E7EB]">
          <button class="px-4 py-2 text-[0.82rem] font-medium text-[#6B7280] hover:text-[#1C1C1C] transition-colors" @click="closeModal">Avbryt</button>
          <button
            class="px-4 py-2 bg-rjl-red text-white text-[0.82rem] font-semibold rounded-[6px] transition-colors hover:bg-rjl-red-dark disabled:opacity-50"
            :disabled="saving"
            @click="saveRoom"
          >
            {{ saving ? 'Sparar…' : editingRoom ? 'Spara ändringar' : 'Lägg till lokal' }}
          </button>
        </div>
      </div>
    </div>

  </div>
</template>

<script setup lang="ts">
import { useAuthStore } from '~/stores/auth'

definePageMeta({ layout: 'admin', middleware: 'auth' })

const auth = useAuthStore()
const { get, post } = useApi()

const INSTANCE_ID = 'b0eebc99-9c0b-4ef8-bb6d-6bb9bd380a11'

interface Location { id: string; name: string }
interface Room {
  id: string
  name: string
  location_id: string
  capacity: number | null
  floor: string | null
  address_detail: string | null
  attendance_required: boolean
  active: boolean
}

const locations = ref<Location[]>([])
const rooms = ref<Room[]>([])
const activeLocationId = ref('')
const loading = ref(false)
const modalOpen = ref(false)
const saving = ref(false)
const editingRoom = ref<Room | null>(null)

const form = reactive({
  name: '',
  capacity: null as number | null,
  floor: '',
  address_detail: '',
  attendance_required: false,
})

const errors = reactive({ name: false })

async function loadLocations() {
  try {
    const data = await get<Location[]>('/api/locations')
    locations.value = data
    if (data.length > 0) activeLocationId.value = data[0].id
  } catch (e) {
    console.error('Failed to load locations', e)
  }
}

async function loadRooms() {
  if (!activeLocationId.value) return
  loading.value = true
  try {
    const data = await get<Room[]>(`/api/rooms?location_id=${activeLocationId.value}`)
    rooms.value = data
  } finally {
    loading.value = false
  }
}

watch(activeLocationId, loadRooms)

onMounted(async () => {
  if (!auth.token) return
  await loadLocations()
  await loadRooms()
})

function openAddModal() {
  editingRoom.value = null
  form.name = ''
  form.capacity = null
  form.floor = ''
  form.address_detail = ''
  form.attendance_required = false
  errors.name = false
  modalOpen.value = true
}

function editRoom(room: Room) {
  editingRoom.value = room
  form.name = room.name
  form.capacity = room.capacity
  form.floor = room.floor || ''
  form.address_detail = room.address_detail || ''
  form.attendance_required = room.attendance_required
  modalOpen.value = true
}

function closeModal() {
  modalOpen.value = false
  editingRoom.value = null
}

async function saveRoom() {
  if (!form.name.trim()) { errors.name = true; return }
  saving.value = true
  try {
    await post('/api/admin/rooms', {
      name: form.name.trim(),
      location_id: activeLocationId.value,
      instance_id: INSTANCE_ID,
      capacity: form.capacity || null,
      floor: form.floor || null,
      address_detail: form.address_detail || null,
      attendance_required: form.attendance_required,
    })
    await loadRooms()
    closeModal()
  } catch (e) {
    console.error(e)
  } finally {
    saving.value = false
  }
}
</script>

<style>
.admin-input {
  @apply w-full px-3 py-2 text-[0.85rem] border border-[#E5E7EB] rounded-[6px] outline-none transition-all bg-white;
  @apply focus:border-rjl-red focus:shadow-[0_0_0_3px_rgba(200,16,46,0.07)];
}
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}
</style>