<script setup lang="ts">
import { computed, inject, onMounted, onUnmounted, watch } from "vue"
import { PhWarning } from "@phosphor-icons/vue"
import type { BridgeError } from "../lib/bridge"
import { useDashboardStore } from "../stores/dashboard"
import { useJobsStore } from "../stores/jobs"
import StatCard from "../components/StatCard.vue"

const dashboard = useDashboardStore()
const jobs = useJobsStore()
const toast = inject<(message: string, tone?: "default" | "success" | "destructive") => void>("toast", () => {})
const openSettings = inject<() => void>("openSettings", () => {})
const openJobs = inject<() => void>("openJobs", () => {})

let timer: ReturnType<typeof setTimeout> | undefined
watch(()=>jobs.jobs,()=>{
  if (!timer && !document.hidden) timer=setTimeout(()=>{
    timer=undefined
    if (!document.hidden) void dashboard.refresh().catch(()=>{})
  },2000)
})
onUnmounted(()=>clearTimeout(timer))
onMounted(() => {
  dashboard.refresh().catch((error) => toast((error as BridgeError).message ?? String(error), "destructive"))
})

const needsSetup = computed(
  () => dashboard.apiStatus !== null && !(dashboard.apiStatus.llm ?? dashboard.apiStatus.deepseek) && !dashboard.apiStatus.dashscope,
)

function n(key: string): number | null {
  return dashboard.counts ? dashboard.counts[key] ?? 0 : null
}
</script>

<template>
  <div>
    <h1 class="mb-6 text-xl font-semibold">工作台 <button class="text-sm text-primary" @click="dashboard.refresh(true)">刷新统计</button></h1>
    <button v-if="jobs.runningJob" class="mb-4 w-full rounded border p-3 text-left" @click="openJobs()">{{jobs.runningJob.title}} · {{jobs.progressPercent}}% · {{jobs.runningJob.message}}</button>

    <div
      v-if="needsSetup"
      class="mb-6 flex items-center justify-between rounded-lg border border-border border-l-[3px] border-l-warning bg-background p-4 shadow-card"
    >
      <div class="flex items-center gap-2 text-sm">
        <PhWarning :size="18" class="text-warning" />
        尚未配置 API 密钥，请先完成设置
      </div>
      <button
        class="rounded-md bg-primary px-3 py-1.5 text-sm text-onprimary transition-colors duration-fast hover:bg-primary-hover"
        @click="openSettings()"
      >
        前往设置
      </button>
    </div>

    <div class="grid grid-cols-2 gap-4 lg:grid-cols-3 2xl:grid-cols-6">
      <StatCard label="教材" :value="n('libraries')" to="/library" />
      <StatCard label="题目总数" :value="n('questions')" />
      <StatCard label="已生成" :value="n('generated')" />
      <StatCard label="答案存疑" :value="n('doubt')" to="/review?filter=answer_doubt" />
      <StatCard label="已批准" :value="n('approved')" to="/export" />
      <StatCard label="待生成" :value="n('waiting')" />
      <StatCard label="待人工审核" :value="n('pending')" tone="warning" to="/review?filter=pending" />
      <StatCard label="生成异常" :value="n('generation_failed')" tone="destructive" to="/review" />
      <StatCard label="未匹配" :value="n('unmatched')" tone="warning" to="/questions" />
      <div class="cursor-pointer" @click="openJobs()">
        <StatCard label="失败任务" :value="n('failed')" tone="destructive" />
      </div>
    </div>
  </div>
</template>
