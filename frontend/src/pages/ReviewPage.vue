<script setup lang="ts">
import { computed, inject, onMounted, onUnmounted, ref, watch } from "vue"
import { PhArrowClockwise, PhCheck, PhFloppyDisk, PhMagnifyingGlass, PhX } from "@phosphor-icons/vue"
import { invoke, type BridgeError } from "../lib/bridge"
import { useReviewStore } from "../stores/review"
import { useJobsStore } from "../stores/jobs"
import BlockEditor from "../components/review/BlockEditor.vue"
import EvidencePanel from "../components/review/EvidencePanel.vue"
import LibraryPickerModal from "../components/review/LibraryPickerModal.vue"
import QuickReviewModal from "../components/review/QuickReviewModal.vue"
import CueLookup from "../components/review/CueLookup.vue"

const store = useReviewStore()
const jobs = useJobsStore()
const toast = inject<(message: string, tone?: "default" | "success" | "destructive") => void>("toast", () => {})
const openJobs = inject<() => void>("openJobs", () => {})

onMounted(() => { store.init().catch((error) => toast((error as BridgeError).message ?? String(error), "destructive")) })
watch(()=>store.detail, detail=>{
  if (detail && store.currentId) void invoke("review","mark_viewed",{question_pk:store.currentId}).catch(error=>toast(error.message,"destructive"))
},{flush:"post"})
watch(() => jobs.jobs.map((job) => `${job.id}:${job.status}`).join("|"), (current, previous) => {
  if (current === previous) return
  store.invalidate()
  const before = new Set((previous || "").split("|"))
  if (jobs.jobs.some(j => j.job_type === "answer_check" && ["completed","failed","cancelled"].includes(j.status)
    && !before.has(j.id + ":" + j.status)) && !store.dirty) {
    run(() => store.load(store.currentId))
    return
  }
  if (!previous) return
  if (jobs.jobs.some((job) => ["completed", "failed", "cancelled"].includes(job.status)
    && [...before].some((state) => state.startsWith(`${job.id}:`) && state !== `${job.id}:${job.status}`))) {
    run(async () => { if (!store.dirty) { await store.summary(); await store.load() } })
  }
})

const inputClass =
  "rounded-md border border-border bg-background px-2 py-1.5 text-sm outline-none focus:ring-2 focus:ring-primary"

const STATUS_OPTIONS = [
  { label: "匹配 / 生成异常", review: "", pipeline: "exceptions" },
  { label: "答案待核对", review: "", pipeline: "answer_doubt" },
  { label: "已更正答案", review: "", pipeline: "answer_changed" },
  { label: "答案一致或已保留", review: "", pipeline: "answer_agree" },
  { label: "已生成待审核", review: "pending", pipeline: "generated" },
  { label: "全部题目", review: "", pipeline: "" },
  { label: "等待生成", review: "pending", pipeline: "queued" },
  { label: "已批准", review: "approved", pipeline: "" },
  { label: "已驳回", review: "rejected", pipeline: "" },
  { label: "未匹配", review: "", pipeline: "unmatched" },
  { label: "缺少教材", review: "", pipeline: "no_library" },
  { label: "处理失败", review: "", pipeline: "error" },
  { label: "已匹配·生成失败", review: "", pipeline: "matched_generation_error" },
]
const statusLabel = computed({
  get: () => STATUS_OPTIONS.find(
    (option) => option.review === store.reviewStatus && option.pipeline === store.pipelineStatus,
  )?.label ?? "全部题目",
  set: (label: string) => {
    const option = STATUS_OPTIONS.find((item) => item.label === label) ?? STATUS_OPTIONS[1]
    store.reviewStatus = option.review
    store.pipelineStatus = option.pipeline
    onApplyFilters()
  },
})

const raw = computed(() => store.raw)
const canApprove = computed(() => store.currentId !== null && !store.acting && !store.saving)
const checking = ref(false)
const check = computed(() => store.detail?.answerCheck)
const checkLabels: Record<string,string> = {
  different: "答案不同", uncertain: "答案存疑", agree: "答案一致", changed: "已更正", kept: "已保留标答",
}
function checkAnswers(single = false) {
  confirmLeaveDirty(() => run(async () => {
    if (checking.value) return
    const ids = single ? [store.currentId] : store.selected.length ? [...store.selected] : null
    const scope = { set_id: single ? store.detail?.set_id : store.setId, question_ids: ids, single }
    checking.value = true
    try {
      const plan = await invoke<{count:number; skipped:number; token:string}>("review", "check_answers", scope)
      if (!plan.count) {
        toast("没有可校对的题目。批量会跳过已校对题和填空题，可打开选择题或判断题单独复查。")
        return
      }
      const label = single ? "当前题" : ids ? "勾选题目" : "整个题目集（不限筛选和分页）"
      if (!window.confirm(label + "：校对 " + plan.count + " 题，跳过 " + plan.skipped +
        " 题。\n将病例、题型、题干和选项发给当前生成模型，每题独立作答，产生 API 费用。不会发送标答字段或旧解析，不自动改答案。\n完成后筛选「答案待核对」查看差异。")) return
      await invoke("review", "check_answers", {...scope, token:plan.token, consent:true})
      toast("已提交校对，可在任务中心查看进度。", "success")
      openJobs()
    } finally { checking.value = false }
  }))
}

function decideAnswer(adopt: boolean) {
  const id = store.currentId
  const result = check.value
  if (!id || !result || checking.value || store.dirty) return
  if (adopt && !window.confirm("确认把标答 " + result.original + " 改为 " + result.suggested +
    "？\n旧解析、证据、知识点、口诀及记忆卡将归档，题目回到等待生成，不再按旧答案导出。不会自动发起收费生成。")) return
  run(async () => {
    checking.value = true
    try {
      await invoke("review", "decide_answer", {question_pk:id, token:result.token, adopt})
      toast(adopt ? "标答已更正，请重新生成解析。" : result.source ? "已保留标答，请检查解析或重新生成。" : "已保留标答。", "success")
      await store.load(id)
      if (!store.rows.length && store.page > 0) await store.changePage(-1)
    } finally { checking.value = false }
  })
}

function onApproveAll() {
  confirmLeaveDirty(() => run(async () => {
    const result = await store.approveAll()
    toast(`已全部通过 ${result.approved} 题；跳过未生成、失败或空解析 ${result.skipped} 题`, "success")
  }))
}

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

function confirmLeaveDirty(next: () => void) {
  if (!store.dirty) {
    next()
    return
  }
  if (window.confirm("当前题目的解析已修改。\n确定 = 保存修改后继续；取消 = 留在当前题。")) {
    run(async () => {
      await store.save()
      next()
    })
  }
}

function shortcut(e: KeyboardEvent) {
  if (e.repeat || store.saving || store.acting || (e.target as Element)?.closest?.("input,textarea,select,button,[contenteditable],[role=dialog]") || document.querySelector("[role=dialog],dialog[open]")) return
  const i = store.rows.findIndex(r=>r.id===store.currentId)
  if (i < 0) return
  if (e.ctrlKey && e.key === "Enter" && canApprove.value) run(()=>store.review("approved"))
  else if (e.ctrlKey && e.key.toLowerCase() === "s" && store.dirty) run(()=>store.save())
  else if (e.ctrlKey && e.key === "Delete") onReject()
  else if (["ArrowDown","ArrowUp"].includes(e.key)) {
    const row = store.rows[i+(e.key==="ArrowDown"?1:-1)]
    if (row) onOpen(row.id)
  } else return
  e.preventDefault()
}
onMounted(()=>window.addEventListener("keydown",shortcut))
onUnmounted(()=>{ window.removeEventListener("keydown",shortcut); store.invalidate(); store.openSeq++ })

function onOpen(id: number) {
  if (store.acting || store.saving) return
  if (id === store.currentId) return
  confirmLeaveDirty(() => run(() => store.open(id)))
}

function onApplyFilters() {
  confirmLeaveDirty(() => run(() => store.applyFilters()))
}

function onSetChange() {
  confirmLeaveDirty(() => run(async () => { await store.summary(); await store.applyFilters() }))
}

function onChangePage(delta: number) {
  confirmLeaveDirty(() => run(() => store.changePage(delta)))
}

function onReject() {
  if (!store.skipRejectConfirm && !window.confirm("确定驳回当前题目的解析并继续下一题吗？")) return
  run(() => store.review("rejected"))
}

function splitTags(value: string): string[] {
  return value.split(/[、,，;；|]+/).map((item) => item.trim()).filter(Boolean).slice(0, 3)
}

const tagsText = computed({
  get: () => store.fields.tags.join("、"),
  set: (value: string) => { store.fields.tags = splitTags(value); store.markDirty() },
})
const knowledgePointsText = computed({
  get: () => store.fields.knowledgePoints.join("\n"),
  set: (value: string) => { store.fields.knowledgePoints = value.split("\n").map(item => item.trim()).filter(Boolean).slice(0, 3); store.markDirty() },
})
const suggestedTagsText = computed({
  get: () => store.fields.suggestedTags.join("、"),
  set: (value: string) => { store.fields.suggestedTags = splitTags(value); store.markDirty() },
})

const pickerOpen = ref(false)
const batchSubject = ref("")

function onBatchSubject() {
  if (!batchSubject.value.trim()) {
    toast("请选择或填写学科名称", "destructive")
    return
  }
  run(async () => {
    await store.batchSetSubject(batchSubject.value)
    toast("已设置学科（题目已回到等待生成）", "success")
  })
}

function onPickerConfirm(libraryIds: number[]) {
  run(async () => {
    await store.batchRegenerate(libraryIds)
    toast("批量重新生成已加入队列", "success")
    openJobs()
  })
}

function onBatchGeneral() {
  run(async () => {
    const count = await store.batchGeneral()
    if (!count) {
      toast("当前选择中没有未匹配或缺少教材的题目。未选择题目时会处理当前题目集的全部未匹配题。", "default")
    } else {
      toast(`批量通识生成已加入队列（${count} 题）`, "success")
      openJobs()
    }
  })
}

function onBatchDelete() {
  if (!window.confirm(`确定永久删除所选 ${store.selected.length} 道题及其解析、证据和审核记录吗？此操作无法恢复。`)) return
  run(async () => {
    await invoke("questions", "delete", { question_pks: store.selected })
    store.clearSelection()
    await store.load()
    toast("已永久删除所选题目", "success")
  })
}

const quickReviewOpen = ref(false)
const backfillOpen = ref(false)
const backfillItems = [
  { kind: "tags", label: "补齐题目标签" },
  { kind: "study_points", label: "补齐复习考点" },
  { kind: "memory_cards", label: "生成背诵知识卡" },
]

const GENERAL_DISCLAIMER =
  "【声明：以下解析未在所选教材中找到达到阈值的直接依据，仅基于通用医学知识生成，请以权威教材复核。】"

const canAuthorizeGeneral = computed(() =>
  store.detail !== null && ["unmatched", "no_library"].includes(store.detail.pipeline_status))

function onQuickApproved(result: { approved: number; skipped: number }) {
  toast(
    `已快速批准 ${result.approved} 道题` +
      (result.skipped ? `；${result.skipped} 道因状态或内容变化未处理` : ""),
    "success",
  )
}

function onAuthorizeGeneral() {
  if (!window.confirm(`解析将基于通用医学知识，并强制保留以下声明：\n\n${GENERAL_DISCLAIMER}\n\n是否继续？`)) return
  run(async () => {
    await store.authorizeGeneral()
    toast("已加入生成队列", "success")
    openJobs()
  })
}

function onBackfill(kind: string, label: string) {
  backfillOpen.value = false
  run(async () => {
    const estimate = await store.backfillEstimate(kind)
    const total = Number(estimate.repairable ?? estimate.total ?? 0)
    if (!total) {
      toast("当前题目集没有可补齐的题目。", "default")
      return
    }
    const lines = [
      `将为 ${total} 道题执行「${label}」，其中已批准 ${estimate.approved ?? 0} 道。`,
      `预计至少 ${estimate.estimated_requests ?? 0} 次模型请求。`,
      "该操作不会重写解析、答案、教材证据或审核状态，执行前会自动备份数据库。是否继续？",
    ]
    if (!window.confirm(lines.join("\n"))) return
    await store.enqueueBackfill(kind, `${label}：${total} 题`)
    toast("补齐任务已加入队列", "success")
    openJobs()
  })
}
</script>

<template>
  <div>
    <div class="mb-4 flex flex-wrap items-center gap-2">
      <h1 class="text-xl font-semibold" title="↑↓ 切题 · Ctrl+S 保存 · Ctrl+Enter 批准 · Ctrl+Delete 驳回">审核工作台</h1>
      <span class="text-xs text-foreground-secondary">自动审核{{ store.automatic.enabled ? '已开启' : '已关闭' }} · 累计自动通过 {{ store.automatic.approved_total }} · 匹配／生成异常 {{ store.automatic.pending }} · 等待生成 {{ store.automatic.waiting }}</span>
      <span v-if="store.pipelineStatus === 'exceptions'" class="text-xs text-foreground-secondary">当前只显示异常题，查看成功题请切换到「全部题目」。</span>
      <button :class="inputClass" :disabled="store.automaticBusy" @click="run(async () => { await store.runAutomatic(!store.automatic.enabled); await store.load() })">{{ store.automatic.enabled ? '关闭自动审核' : '开启自动审核' }}</button>
      <button :class="inputClass" :disabled="store.automaticBusy" @click="run(async () => { await store.runAutomatic(); await store.load() })">重新检查</button>
      <span class="flex-1" />
      <button :class="inputClass" :disabled="!store.setId || checking"
        title="先选择题目集。批量仅校对尚未检查的选择题、判断题。" @click="checkAnswers()">
        {{ store.selected.length ? '校对勾选答案' : '整批校对答案' }}
      </button>
      <button
        class="rounded-md bg-primary px-3 py-1.5 text-sm text-onprimary hover:bg-primary-hover disabled:opacity-50"
        :disabled="!store.setId || store.approvingAll || store.saving"
        title="当前题目集全部已生成待审核解析，包含通识／未匹配题；不限当前分页或筛选，跳过未生成、失败和空解析。"
        @click="onApproveAll"
      >{{ store.approvingAll ? '正在全部通过…' : '一键全部通过' }}</button>
      <button
        class="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
        :disabled="!store.setId" @click="quickReviewOpen = true"
      >快速审核</button>
      <div class="relative">
        <button
          class="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
          :disabled="!store.setId" @click="backfillOpen = !backfillOpen"
        >补齐内容 ▾</button>
        <div v-if="backfillOpen" class="absolute right-0 top-full z-30 mt-1 w-44 rounded-md border border-border bg-background py-1 shadow-overlay">
          <button
            v-for="item in backfillItems" :key="item.kind"
            class="block w-full px-3 py-1.5 text-left text-sm hover:bg-muted"
            @click="onBackfill(item.kind, item.label)"
          >{{ item.label }}</button>
        </div>
      </div>
    </div>
    <div v-if="store.automatic.enabled" class="mb-3 text-xs text-foreground-secondary">
      本次检查 {{ store.automatic.checked }} 题，新通过 {{ store.automatic.approved }} 题。匹配且生成成功的 A / B 题自动通过，答案有疑点的题请筛选「答案待核对」。
      <details v-if="Object.keys(store.automatic.reasons).length" class="mt-1">
        <summary class="cursor-pointer">查看待复核原因</summary>
        <span v-for="(count, reason) in store.automatic.reasons" :key="reason" class="mr-3">{{ reason }}：{{ count }}</span>
      </details>
    </div>
    <div class="flex gap-4" style="height: calc(100vh - 190px); min-height: 500px">
      <!-- 左栏：题目队列 -->
      <div class="flex w-72 shrink-0 flex-col rounded-lg border border-border bg-background shadow-card">
        <div class="space-y-2 border-b border-border p-3">
          <select v-model="store.setId" :class="inputClass" class="w-full" @change="onSetChange()">
            <option value="">全部题目集</option>
            <option v-for="set in store.sets" :key="set.id" :value="set.id">
              {{ set.name }}（{{ set.question_count }}）
            </option>
          </select>
          <select v-model="statusLabel" :class="inputClass" class="w-full">
            <option v-for="option in STATUS_OPTIONS" :key="option.label" :value="option.label">{{ option.label }}</option>
          </select>
          <div class="flex gap-1">
            <input
              v-model="store.search" :class="inputClass" class="min-w-0 flex-1" placeholder="搜索 ID 或题干"
              @keyup.enter="onApplyFilters()"
            />
            <button class="rounded-md border border-border px-2 hover:bg-muted" @click="onApplyFilters()">
              <PhMagnifyingGlass :size="16" />
            </button>
          </div>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto">
          <button
            v-for="row in store.rows" :key="row.id"
            class="block w-full border-b border-border px-3 py-2 text-left text-sm transition-colors duration-fast hover:bg-muted"
            :class="row.id === store.currentId ? 'bg-primary-soft border-l-2 border-l-primary' : ''"
            @click="onOpen(row.id)"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="flex min-w-0 items-center gap-1.5">
                <input
                  type="checkbox" :checked="store.selected.includes(row.id)"
                  @click.stop @change="store.toggleSelected(row.id)"
                />
                <span class="truncate font-medium">{{ row.external_id }}</span>
              </span>
              <span class="shrink-0 text-xs text-foreground-secondary">{{ row.subject }}</span>
            </div>
            <div class="mt-0.5 truncate text-xs text-foreground-secondary">{{ row.prompt_text }}</div>
            <div v-if="row.answer_check" class="mt-1 text-xs"
              :class="['different','uncertain'].includes(row.answer_check) ? 'text-warning' : 'text-foreground-secondary'">
              {{ checkLabels[row.answer_check] }}
            </div>
            <div v-if="row.review_reason" class="mt-1 text-xs text-foreground-secondary">{{ row.review_reason }}</div>
          </button>
          <div v-if="!store.rows.length" class="p-4 text-center text-sm text-foreground-secondary">
            {{ store.listLoading ? "加载中…" : "当前筛选下没有题目。" }}
          </div>
        </div>
        <div class="border-t border-border p-2 text-sm">
          <div class="mb-1 flex items-center gap-2 text-xs text-foreground-secondary">
            <span>已选 {{ store.selected.length }}</span>
            <button class="rounded border border-border px-1.5 py-0.5 hover:bg-muted" @click="store.selectPageRows()">全选本页</button>
            <button class="rounded border border-border px-1.5 py-0.5 hover:bg-muted" :disabled="!store.selected.length" @click="store.clearSelection()">清除</button>
          </div>
          <div class="flex flex-wrap gap-1">
            <input v-model="batchSubject" :class="inputClass" class="w-24" placeholder="批量学科" list="review-batch-subjects" />
            <datalist id="review-batch-subjects">
              <option v-for="set in store.sets" :key="set.id" :value="set.name" />
            </datalist>
            <button class="rounded border border-border px-1.5 py-0.5 hover:bg-muted disabled:opacity-50" :disabled="!store.selected.length" @click="onBatchSubject">设学科</button>
            <button class="rounded border border-border px-1.5 py-0.5 hover:bg-muted disabled:opacity-50" :disabled="!store.selected.length || !store.setId" @click="pickerOpen = true">重新生成</button>
            <button class="rounded border border-border px-1.5 py-0.5 hover:bg-muted disabled:opacity-50" :disabled="!store.setId" @click="onBatchGeneral">批量通识</button>
            <button class="rounded border border-destructive/50 px-1.5 py-0.5 text-destructive hover:bg-destructive/5 disabled:opacity-50" :disabled="!store.selected.length" @click="onBatchDelete">永久删除</button>
          </div>
        </div>
        <div class="flex items-center justify-between border-t border-border px-3 py-2 text-xs text-foreground-secondary">
          <span>共 {{ store.total }} 题</span>
          <span>
            <button class="disabled:opacity-40" :disabled="store.page === 0" @click="onChangePage(-1)">‹</button>
            {{ store.page + 1 }} / {{ store.pageCount }}
            <button class="disabled:opacity-40" :disabled="store.page >= store.pageCount - 1" @click="onChangePage(1)">›</button>
          </span>
        </div>
      </div>

      <!-- 中栏：题目与解析编辑 -->
      <div class="min-w-0 flex-1 overflow-y-auto rounded-lg border border-border bg-background p-4 shadow-card">
        <template v-if="store.detail">
          <div class="mb-2 flex flex-wrap items-center gap-2 text-sm text-foreground-secondary">
            <span class="font-medium text-foreground">{{ store.detail.external_id }}</span>
            <span>题型：{{ store.detail.question_type }}</span>
            <label class="flex items-center gap-1">
              学科：
              <input v-model="store.subject" :class="inputClass" style="width: 110px" @change="store.markDirty()" />
            </label>
            <span v-if="store.dirty" class="text-warning">未保存修改</span>
          </div>
          <div v-if="raw.caseInfo" class="mb-3 rounded-md bg-surface p-3 text-sm">
            <div class="mb-1 text-xs text-foreground-secondary">病例背景</div>
            <p class="whitespace-pre-wrap">{{ raw.caseInfo }}</p>
          </div>
          <p class="mb-2 whitespace-pre-wrap text-sm">{{ raw.question }}</p>
          <ul v-if="Array.isArray(raw.options) && raw.options.length" class="mb-2 space-y-1 text-sm">
            <li v-for="(option, index) in raw.options" :key="index">{{ option }}</li>
          </ul>
          <div class="mb-4 rounded-lg border border-border p-3 text-sm">
            <div class="flex items-center gap-3">
              <strong>标答：{{ Array.isArray(raw.answer) ? raw.answer.join("、") : raw.answer }}</strong>
              <button v-if="raw.type !== 'fill'" :class="inputClass" :disabled="checking" @click="checkAnswers(true)">
                {{ check ? '重新校对' : '校对答案' }}
              </button>
              <span v-else>填空题暂不支持校对</span>
            </div>
            <template v-if="check">
              <p class="mt-2 font-medium" :class="['different','uncertain'].includes(check.status) ? 'text-warning' : ''">
                {{ checkLabels[check.status] }}
                <span v-if="check.status === 'changed'"> · 原标答 {{ check.original }} → {{ check.suggested }}</span>
                <span v-else-if="check.suggested"> · {{ check.source === 'generation' ? '生成判断' : '独立作答' }} {{ check.suggested }}</span>
              </p>
              <p class="mt-1 whitespace-pre-wrap">{{ check.reason }}</p>
              <p class="mt-1 text-xs text-foreground-secondary">模型判断，不是教材引文。{{ check.source ? '生成时发现分歧，请同时核对解析。' : '' }}{{ check.model }}</p>
              <div v-if="['different','uncertain'].includes(check.status)" class="mt-2 flex flex-wrap items-center gap-2">
                <button :class="inputClass" :disabled="checking || store.dirty" @click="decideAnswer(false)">保留标答</button>
                <button v-if="check.status === 'different'" :class="inputClass" :disabled="checking || store.dirty" @click="decideAnswer(true)">采用 {{ check.suggested }}</button>
                <span v-if="store.dirty" class="text-xs">请先保存编辑</span>
              </div>
            </template>
          </div>

          <div class="mb-3 grid grid-cols-2 gap-2 text-sm">
            <label class="flex items-center gap-1">标签
              <input v-model="tagsText" :class="inputClass" class="min-w-0 flex-1" placeholder="顿号分隔，最多 3 个" />
            </label>
            <label class="flex items-center gap-1">知识点
              <textarea v-model="knowledgePointsText" rows="2" placeholder="每行一条" :class="inputClass" class="min-w-0 flex-1" />
            </label>
            <label class="flex items-center gap-1">候选标签
              <input v-model="suggestedTagsText" :class="inputClass" class="min-w-0 flex-1" />
            </label>
            <label class="flex items-center gap-1">一句话简析
              <input
                :class="inputClass" class="min-w-0 flex-1" :value="store.fields.briefExplanation"
                @input="store.fields.briefExplanation = ($event.target as HTMLInputElement).value; store.markDirty()"
              />
            </label>
            <label class="col-span-2 flex items-center gap-1">记忆口诀
              <input
                :class="inputClass" class="min-w-0 flex-1" :value="store.fields.mnemonic"
                @input="store.fields.mnemonic = ($event.target as HTMLInputElement).value; store.markDirty()"
              />
            </label>
          </div>

          <section v-if="store.subject === store.detail?.subject && store.detail?.localCues?.length && !store.fields.mnemonic.trim() && !store.blocks.some(b => b.title === '记忆口诀')"
                   class="my-3 rounded-md border border-border p-3 text-sm">
            <strong>本地口诀建议</strong> · 请核对适用条件，填入后需保存修改
            <div v-for="cue in store.detail.localCues" :key="cue.id" class="mt-2">
              <div class="flex items-center justify-between gap-3">
                <b>{{ cue.cue }}</b>
                <button class="shrink-0 rounded-md border border-border px-2 py-1 hover:bg-muted"
                        :disabled="store.saving" @click="store.useLocalCue(cue.id)">填入口诀和释义</button>
              </div>
              <p>{{ cue.meaning }}</p>
              <small>题干与教材共同线索：{{ cue.clues.join('、') }}</small>
            </div>
          </section>
          <CueLookup v-if="store.currentId && store.subject === store.detail?.subject && !store.fields.mnemonic.trim() && !store.blocks.some(b => b.title === '记忆口诀')"
                     :key="store.currentId" :pk="store.currentId" />
          <BlockEditor v-model:blocks="store.blocks" @dirty="store.markDirty()" />

          <div class="sticky bottom-0 mt-4 flex flex-wrap items-center gap-2 border-t border-border bg-background pt-3">
            <button
              class="flex items-center gap-1 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
              :disabled="store.saving || !store.dirty" @click="run(() => store.save())"
            ><PhFloppyDisk :size="16" /> 保存修改</button>
            <button
              class="flex items-center gap-1 rounded-md bg-primary px-3 py-1.5 text-sm text-onprimary hover:bg-primary-hover disabled:opacity-50"
              :disabled="!canApprove" @click="run(() => store.review('approved'))"
            ><PhCheck :size="16" /> 批准并继续</button>
            <button
              class="flex items-center gap-1 rounded-md border border-destructive/50 px-3 py-1.5 text-sm text-destructive hover:bg-destructive/5"
              @click="onReject"
            ><PhX :size="16" /> 驳回并继续</button>
            <label class="flex items-center gap-1 text-xs text-foreground-secondary">
              <input type="checkbox" v-model="store.skipRejectConfirm" /> 本次会话不再询问
            </label>
            <span class="flex-1" />
            <button
              class="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
              :disabled="!canAuthorizeGeneral"
              title="只有未匹配或缺少教材的题目可以授权通识生成"
              @click="onAuthorizeGeneral"
            >授权通识生成</button>
            <button
              class="flex items-center gap-1 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted"
              @click="run(() => store.regenerate())"
            ><PhArrowClockwise :size="16" /> 重新生成</button>
          </div>
        </template>
        <div v-else class="flex h-full items-center justify-center text-sm text-foreground-secondary">
          从左侧队列选择一道题开始审核。
        </div>
      </div>

      <!-- 右栏：教材证据与 PDF 原页 -->
      <div class="flex w-96 shrink-0 flex-col overflow-hidden rounded-lg border border-border bg-background shadow-card">
        <EvidencePanel v-if="store.detail" />
        <div v-else class="flex h-full items-center justify-center text-sm text-foreground-secondary">
          打开题目后显示教材证据。
        </div>
      </div>
    </div>
    <LibraryPickerModal v-model:open="pickerOpen" @confirm="onPickerConfirm" />
    <QuickReviewModal v-model:open="quickReviewOpen" @approved="onQuickApproved" />
  </div>
</template>
