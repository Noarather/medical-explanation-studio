<script setup lang="ts">
import { inject, onMounted, onUnmounted, ref, watch } from "vue"
import { PhBookOpen, PhPlus, PhTrash } from "@phosphor-icons/vue"
import { invoke, type BridgeError } from "../lib/bridge"
import { useJobsStore } from "../stores/jobs"
import { useLibrariesStore } from "../stores/libraries"
import type { LibraryRow } from "../stores/libraries"
import LibraryDialog from "../components/LibraryDialog.vue"
import TextbookImportDialog from "../components/TextbookImportDialog.vue"
import OcrReviewDialog from "../components/OcrReviewDialog.vue"

const store = useLibrariesStore()
const jobs = useJobsStore()
const toast = inject<(message: string, tone?: "default" | "success" | "destructive") => void>("toast", () => {})
const openJobs = inject<() => void>("openJobs", () => {})

onMounted(() => {
  store.load().catch((error) => toast((error as BridgeError).message ?? String(error), "destructive"))
})

// Job snapshots arrive continuously; reload only when a scan changes state,
// not on every progress tick. The watcher is disposed when the page unmounts.
watch(() => jobs.jobs.filter(job => ["scan", "calibrate"].includes(job.job_type))
  .map(job => `${job.id}:${job.status}`).sort().join("|"), () => run(() => store.load()))

const cloudNoticeRow = ref<LibraryRow | null>(null)
const batchOpen = ref(false)
const reviewLibrary = ref<LibraryRow | null>(null)
const calibrating = ref<LibraryRow | null>(null)
function openBatch(row: LibraryRow | null = null) { calibrating.value = row; batchOpen.value = true }
const health = ref<{ ok: boolean; message: string } | null>(null)
const checkingHealth = ref(false)
type Audit = Record<string, { chunks:number; pages:number; invalid:number; short:number; cutRisk:number; duplicates:number; parents?:number; chapterPages?:number }>
const reports = ref<Audit>({})
const auditing = ref(false)
let disposed = false
onUnmounted(() => { disposed = true })
watch(() => store.libraries, () => { reports.value = {} })
async function checkIndexes() {
  auditing.value = true
  const current = store.libraries
  try {
    const {token} = await invoke<{token:string}>("library","audit_start")
    while (!disposed) {
      const task = await invoke<{status:string;result:Audit;message:string}>("library","audit_status",{token})
      if (task.status === "completed") {
        if (current === store.libraries) reports.value = task.result
        else toast("教材状态已更新，请重新体检")
        break
      }
      if (task.status !== "running") throw new Error(task.message)
      await new Promise(resolve => setTimeout(resolve,350))
    }
  } catch (e:any) { toast(e?.message ?? String(e), "destructive") }
  finally { auditing.value = false }
}
async function checkHealth() {
  checkingHealth.value = true
  try { health.value = await invoke("settings", "parser_health") }
  catch (e: any) { toast(e?.message ?? String(e), "destructive") }
  finally { checkingHealth.value = false }
}

const STATUS_LABELS: Record<string, string> = {
  ready: "可用", warning: "已建立（有解析降级／异常）", indexing: "未完成",
  error: "失败", missing: "文件丢失",
}
const INDEX_LABELS: Record<string, string> = {
  none: "未建立索引", unknown: "索引未就绪", compatible: "索引可用", stale: "需重建", partial: "索引有异常", error: "索引失败",
}
const SCAN_LABELS: Record<string, string> = { queued: "等待索引", running: "建立索引中", paused: "索引已暂停" }

function run(action: () => unknown) {
  try {
    const result = action()
    if (result instanceof Promise) {
      result.catch((error) => toast((error as BridgeError).message ?? String(error), "destructive"))
    }
  } catch (error) {
    toast((error as BridgeError).message ?? String(error), "destructive")
  }
}

function calibration(row: LibraryRow): string {
  const active = jobs.jobs.find(job => {
    if (job.job_type !== "calibrate" || !["queued", "running", "paused"].includes(job.status)) return false
    try { return JSON.parse(job.payload_json ?? "{}").library_ids?.includes(row.id) } catch { return false }
  })
  if (active) return active.status === "running" ? "页码自动校准中（见任务中心）" : active.status === "paused" ? "页码校准已暂停" : "等待自动校准页码"
  if (row.calibration?.failed_pages) return `页码校准待补齐 ${row.calibration.failed_pages} 页；已映射 ${row.calibration.mapped_pages} 页`
  if (row.calibration?.status) return row.calibration.status === "recognized"
    ? `自动分段校准 · ${row.calibration.mapped_pages} 页已映射` : "印刷页码待校准"
  return row.page_offset ? `课本页 = PDF页 - ${row.page_offset}` : "页码一致"
}

function scanJob(row: LibraryRow) {
  return jobs.jobs.find((job) => {
    if (job.job_type !== "scan" || !["queued", "running", "paused"].includes(job.status)) return false
    try {
      return JSON.parse(job.payload_json ?? "{}").library_id === row.id
    } catch {
      return false
    }
  }) ?? null
}

function scanPercent(row: LibraryRow): number {
  const job = scanJob(row)
  return job && job.progress_total > 0
    ? Math.round((job.progress_current / job.progress_total) * 100)
    : 0
}

function onCalibrate(row: LibraryRow) {
  run(async () => {
    await invoke("library", "calibrate", { library_id: row.id })
    toast("已加入自动校准队列；不重建正文向量", "success")
    openJobs()
  })
}

function onScan(row: LibraryRow) {
  run(async () => {
    const outcome = await store.startScan(row)
    if (outcome === "needs_confirm") {
      cloudNoticeRow.value = row
    } else {
      toast("索引任务已加入队列", "success")
      openJobs()
    }
  })
}

function onCloudNoticeConfirm() {
  const row = cloudNoticeRow.value
  cloudNoticeRow.value = null
  if (!row) return
  run(async () => {
    await store.confirmCloudNotice(row)
    toast("索引任务已加入队列", "success")
    openJobs()
  })
}

function onRemove(row: LibraryRow) {
  if (!window.confirm(`移除“${row.name}”？已有审核证据仍会保留。`)) return
  run(async () => {
    await store.remove(row)
    toast("教材已移除", "success")
  })
}

</script>

<template>
  <div>
    <p class="mb-3 rounded-md border border-border p-3 text-sm text-foreground-secondary">云端解析模式：扫描页、扫描书信息识别和页码校准会将页面图片发送至 DashScope／DeepSeek，产生 API 费用；导入后自动在后台校准全书页码；不再使用本地 AI 模型。已有兼容索引保留。</p>
    <p v-if="health" class="mb-3 rounded-md border border-border p-3 text-sm" :class="health.ok ? 'text-success' : 'text-destructive'">{{ health.message }}</p>
    <div class="mb-6 flex flex-wrap items-center gap-3">
      <h1 class="text-xl font-semibold">教材库</h1>
      <button class="rounded-md border border-border px-3 py-1.5 text-sm" :disabled="auditing || store.loading" @click="checkIndexes">{{ auditing ? '检查中…' : '本地索引体检' }}</button>
      <span class="flex-1" />
      <button class="rounded-md border border-border px-3 py-1.5 text-sm disabled:opacity-50" :disabled="store.loading" @click="run(() => store.load())">刷新状态</button>
      <button class="rounded-md border border-border px-3 py-1.5 text-sm" :disabled="checkingHealth" @click="checkHealth">{{ checkingHealth ? '检查中…' : '检查解析环境' }}</button>
      <label class="flex items-center gap-1 text-sm text-foreground-secondary">
        <input type="checkbox" v-model="store.forceOcr" /> 强制重新 OCR 全部页面
      </label>
      <button
        class="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted"
        @click="openBatch()"
      >批量导入教材</button>
      <button
        class="flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm text-onprimary hover:bg-primary-hover"
        @click="store.openAdd()"
      ><PhPlus :size="16" /> 添加教材</button>
    </div>

    <div v-if="!store.libraries.length" class="rounded-lg border border-border bg-background p-10 text-center text-sm text-foreground-secondary shadow-card">
      {{ store.loading ? "加载中…" : "还没有教材。点击“批量导入教材”选择 PDF 并自动识别信息，也可手动添加。" }}
    </div>

    <div class="grid grid-cols-1 gap-4 lg:grid-cols-2 2xl:grid-cols-3">
      <div
        v-for="row in store.libraries" :key="row.id"
        :data-library-id="row.id"
        class="rounded-lg border border-border bg-background p-4 shadow-card"
      >
        <div class="mb-1 flex items-start justify-between gap-2">
          <div class="flex min-w-0 items-center gap-2">
            <PhBookOpen :size="20" class="shrink-0 text-primary" />
            <span class="truncate text-base font-medium">{{ row.name }}</span>
          </div>
          <span
            class="shrink-0 rounded px-1.5 py-0.5 text-xs"
            :class="['stale', 'partial', 'error'].includes(row.index_state) ? 'bg-warning/10 text-warning'
              : row.index_state === 'compatible' ? 'bg-success/10 text-success'
              : 'bg-muted text-foreground-secondary'"
          >{{ scanJob(row) ? SCAN_LABELS[scanJob(row)!.status] : INDEX_LABELS[row.index_state] ?? row.index_state }}</span>
        </div>
        <div class="text-sm text-foreground-secondary">
          {{ row.subject }} · {{ row.version || "未填写版本" }}
        </div>
        <div class="mt-1 text-sm text-foreground-secondary">
          <template v-if="row.file_count">
            {{ row.page_count ?? 0 }} 页 · OCR {{ row.ocr_page_count ?? 0 }} 页 · {{ row.file_name }}
          </template>
          <template v-else-if="scanJob(row)">索引处理中，完成后自动刷新</template>
          <template v-else>尚未建立索引（导入／页码校准不等于索引）</template>
        </div>
        <div class="mt-1 text-sm">
          <span>{{ scanJob(row) ? SCAN_LABELS[scanJob(row)!.status] : STATUS_LABELS[row.file_status ?? ""] ?? "未建立" }}</span>
          <span class="text-foreground-secondary"> · {{ calibration(row) }}</span>
        </div>
        <p v-if="row.pending_build?.status === 'incomplete'" class="mt-2 text-sm text-warning">{{ row.pending_build.message }}；点击索引按钮只补齐未完成页，旧完整索引仍保留。</p>
        <div v-if="reports[row.id]" class="mt-2 rounded-md bg-muted p-2 text-sm">
          <template v-for="stat in [reports[row.id]!]" :key="row.id">
            <p>正文 {{ stat.pages }} 页 · {{ stat.chunks }} 块 · 向量缺失或长度异常 {{ stat.invalid }} 块</p>
            <p v-if="stat.parents">同页父块 {{ stat.parents }} 个 · 有标题线索 {{ stat.chapterPages }} 页</p>
            <p>短于 80 字 {{ stat.short }} 块 · 完全重复 {{ stat.duplicates }} 块</p>
            <p>500 字边界疑似断句 {{ stat.cutRisk }} 块，仅作提示，不代表原文缺失。</p>
          </template>
        </div>
        <div v-if="row.file_error" class="mt-1 rounded-md bg-destructive/5 p-2 text-xs text-destructive">
          <p>{{ row.file_error_summary || row.file_error }}</p>
          <details class="mt-1"><summary class="cursor-pointer">查看上次索引的技术详情</summary><p class="break-words">{{ row.file_error }}</p></details>
        </div>
        <div v-if="scanJob(row)" class="mt-2">
          <div class="h-1.5 overflow-hidden rounded bg-muted">
            <div class="h-full bg-primary transition-all duration-base" :style="{ width: `${scanPercent(row)}%` }" />
          </div>
          <div class="mt-0.5 text-xs text-foreground-secondary">{{ SCAN_LABELS[scanJob(row)!.status] }} · {{ scanPercent(row) }}% · {{ scanJob(row)!.message }}</div>
        </div>
        <div class="mt-3 flex flex-wrap gap-2 text-sm">
          <button
            class="rounded-md bg-primary px-2.5 py-1 text-onprimary hover:bg-primary-hover disabled:opacity-50"
            :disabled="!!scanJob(row)" @click="onScan(row)"
          >{{ ['partial', 'error'].includes(row.index_state) ? '重试异常索引' : row.file_count ? '建立 / 更新索引' : '建立索引' }}</button>
          <button class="rounded-md border border-border px-2.5 py-1 hover:bg-muted disabled:opacity-50" :disabled="!!scanJob(row)" @click="onCalibrate(row)">重新校准页码</button>
          <button class="rounded-md border border-border px-2.5 py-1 hover:bg-muted" @click="store.openEdit(row)">编辑</button>
          <button class="rounded-md border border-border px-2.5 py-1 hover:bg-muted" @click="reviewLibrary = row">高级 OCR 复核</button>
          <button
            class="flex items-center gap-1 rounded-md border border-destructive/50 px-2.5 py-1 text-destructive hover:bg-destructive/5"
            @click="onRemove(row)"
          ><PhTrash :size="14" /> 移除</button>
        </div>
      </div>
    </div>

    <LibraryDialog v-model:open="store.dialogOpen" :editing="store.editing" />
    <OcrReviewDialog :library="reviewLibrary" @close="reviewLibrary = null" />
    <TextbookImportDialog v-model:open="batchOpen" :calibrating="calibrating" @saved="run(() => store.load())" />

    <div v-if="cloudNoticeRow" class="fixed inset-0 z-40 bg-foreground/20" @click="cloudNoticeRow = null" />
    <div
      v-if="cloudNoticeRow"
      class="fixed left-1/2 top-1/2 z-50 w-[440px] -translate-x-1/2 -translate-y-1/2 rounded-lg border border-border bg-background p-5 shadow-overlay"
    >
      <h2 class="mb-2 text-base font-semibold">云端处理说明</h2>
      <p class="text-sm">
        教材文本将发送至 DashScope 生成向量；扫描页或强制 OCR 的页面图片将发送至 Qwen，并在失败时接力 DeepSeek 云端 OCR，可能产生费用。题目与教材证据会发送至设置中选中的模型服务。是否继续？
      </p>
      <div class="mt-4 flex justify-end gap-2">
        <button class="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted" @click="cloudNoticeRow = null">取消</button>
        <button class="rounded-md bg-primary px-3 py-1.5 text-sm text-onprimary hover:bg-primary-hover" @click="onCloudNoticeConfirm">继续</button>
      </div>
    </div>
  </div>
</template>
