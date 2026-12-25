<script setup lang="ts">
import { inject, onMounted, ref } from 'vue'
import { invoke } from '../lib/bridge'

interface Catalog {
  total: number; eligible: number; needsReview: number; enabled: boolean
  subjects: Record<string, number>; sources: {fileName:string;sourceHash:string}[]
}
const toast = inject<(message:string,type?:'success'|'destructive')=>void>('toast',()=>{})
const catalog = ref<Catalog | null>(null)
const busy = ref(false)
async function load() {
  try {catalog.value=await invoke<Catalog>('settings','mnemonic_status')}
  catch(e:any) {toast(e.message || String(e),'destructive')}
}
async function importFile(replaceActive=false) {
  if (busy.value) return
  busy.value=true
  try {
    const result=await invoke<Catalog & {cancelled?:boolean}>('settings','import_mnemonics',{replace_active:replaceActive})
    if (!result.cancelled) {catalog.value=result;toast(`已${replaceActive ? '替换' : '导入'}，共 ${result.total} 条；${result.needsReview} 条暂缓核对`,'success')}
  } catch(e:any) {toast(e.message || String(e),'destructive')}
  finally {busy.value=false}
}
async function toggle(enabled:boolean) {
  busy.value=true
  try {catalog.value=await invoke<Catalog>('settings','mnemonic_enabled',{enabled})}
  catch(e:any) {toast(e.message || String(e),'destructive')}
  finally {busy.value=false}
}
onMounted(load)
</script>

<template>
  <section class="space-y-4 text-sm" aria-label="私人口诀库">
    <div class="rounded-md border border-border p-3 leading-relaxed">
      <p>导入 Markdown 或 Word（DOCX）口诀后，只在题目所属学科内匹配考点和适用场景。学科不明时不推荐。生成时由解析模型确认是否采用。</p>
      <p class="mt-2 text-foreground-secondary">题目解析显示“口诀＋基础拆字理解”，说明每个字、谐音或缩写对应什么；不显示来源页码，也不重复大段解析。后台保留适用性确认记录。口诀不是已匹配教材证据，不改变 A/B/C 等级或审核状态。</p>
    </div>
    <p v-if="catalog">共 {{catalog.total}} 条 · 候选可用 {{catalog.eligible}} 条 · 暂缓核对 {{catalog.needsReview}} 条</p>
    <ul v-if="catalog" class="space-y-1">
      <li v-for="(count,subject) in catalog.subjects" :key="subject">{{subject}}：{{count}} 条</li>
      <li v-for="source in catalog.sources" :key="source.sourceHash" class="break-all text-foreground-secondary">来源：{{source.fileName}}</li>
    </ul>
    <label v-if="catalog" class="flex items-center gap-2">
      <input type="checkbox" :checked="catalog.enabled" :disabled="busy" @change="toggle(($event.target as HTMLInputElement).checked)" />
      后续生成时自动匹配私人口诀
    </label>
    <div class="flex flex-wrap gap-2">
      <button class="rounded-md bg-primary px-3 py-2 text-onprimary disabled:opacity-40" :disabled="busy" @click="importFile(false)">{{busy ? '处理中…' : '导入口诀库（MD / Word）'}}</button>
      <button class="rounded-md border border-border px-3 py-2 disabled:opacity-40" :disabled="busy" @click="importFile(true)">替换当前口诀库</button>
    </div>
    <p class="text-xs leading-relaxed text-foreground-secondary">短说明和纯数值不会仅因字数不足被停用；明确标注原图/图表需核对、明显残片或异常格式的条目仍暂缓。替换会原子切换当前库，保留旧来源记录，不删除旧题解析。Word格式为学科/章节标题、编号口诀和PDF页码、对应考点；Markdown沿用原格式。</p>
    <p class="text-xs leading-relaxed text-foreground-secondary">导入与开关立即生效，底部“取消”不会撤销。资料只存本机业务数据库，不随安装包或公开源码发布；启用后，少量候选片段会随正常解析请求发送至你选择的模型服务或中转站，增加少量输入 token，但不另开口诀匹配请求。已有解析不会自动改写或收费补充。</p>
  </section>
</template>
