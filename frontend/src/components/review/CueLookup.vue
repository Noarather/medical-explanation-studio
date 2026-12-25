<script setup lang="ts">
import { ref } from "vue"
import { invoke } from "../../lib/bridge"
import { useReviewStore } from "../../stores/review"

const props = defineProps<{pk:number}>()
const store = useReviewStore()
type Cue = {id:string; cue:string; meaning:string; subject:string; chapter:string; clues?:string[]}
const query = ref("")
const results = ref<Cue[]>([])
const message = ref("")
const busy = ref(false)
async function find(text:string) {
  if (busy.value) return
  busy.value = true
  message.value = ""
  results.value = []
  try {
    results.value = await invoke<Cue[]>("review","find_cues",{query:text.trim(),question_pk:props.pk})
    message.value = results.value.length ? "仅供查找，请核对适用条件。填入后需保存修改。"
      : "未找到。试试更短的关键词，或在设置中确认口诀库已启用。"
  } catch {
    message.value = "读取本地口诀库失败，请重试。"
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="my-3 text-sm">
    <div class="flex flex-wrap items-center gap-2">
      <button class="rounded-md border border-border px-3 py-1.5 hover:bg-muted" :disabled="busy"
              @click="find('')">按本题查找口诀</button>
      <input v-model="query" maxlength="100" placeholder="仅搜本科目口诀、释义或章节"
             class="min-w-0 flex-1 rounded-md border border-border bg-background px-2 py-1.5"
             @keydown.enter.prevent.stop="query.trim() && find(query)" />
      <button class="rounded-md border border-border px-3 py-1.5 hover:bg-muted"
              :disabled="busy || !query.trim()" @click="find(query)">搜本地库</button>
    </div>
    <p role="status" class="mt-1 text-xs text-foreground-secondary">{{ busy ? '查找中…' : message }}</p>
    <div v-if="results.length" class="max-h-72 overflow-auto">
      <div v-for="row in results" :key="row.id" class="border-b border-border py-2">
        <small>{{ row.subject }} · {{ row.chapter }} {{ row.clues?.join('、') }}</small>
        <div class="flex items-center justify-between gap-2">
          <b>{{ row.cue }}</b>
          <button class="shrink-0 rounded-md border border-border px-2 py-1 hover:bg-muted"
                  :disabled="store.saving || store.currentId !== pk"
                  @click="store.useLocalCue(row.id,row)">填入口诀和释义</button>
        </div>
        <p>{{ row.meaning }}</p>
      </div>
    </div>
  </div>
</template>
