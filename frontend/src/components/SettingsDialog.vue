<script setup lang="ts">
import MnemonicLibraryPanel from './MnemonicLibraryPanel.vue'
import { computed, inject, onMounted, reactive, ref, watch } from "vue"
import { PhX } from "@phosphor-icons/vue"
import { useSettingsStore } from "../stores/settings"
import { invoke, onApiTestResult } from "../lib/bridge"
import { SETTINGS_HELP } from "../lib/settingsHelp"

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: "update:open", v: boolean): void }>()

const settings = useSettingsStore()
const toast = inject<(message: string, tone?: "default" | "success" | "destructive") => void>("toast", () => {})

const cacheInfo = ref("")
async function cacheAction(clear=false) {
  if (clear && !window.confirm("清除向量与重排缓存？不删除题目、教材或索引。再次检索可能收费。")) return
  try {
    const info=await invoke<{entries:number;bytes:number}>("settings",clear?"cache_clear":"cache_stats")
    cacheInfo.value=info.entries+" 条 · 有效数据 "+(info.bytes/1048576).toFixed(2)+" MB"
  } catch(e) {toast((e as Error).message,"destructive")}
}

type FieldType = "text" | "number" | "checkbox" | "textarea"
interface FieldDef { key: string; label: string; type: FieldType }

const GROUPS: { id: string; label: string; fields: FieldDef[] }[] = [
  { id: "api", label: "模型服务 / API", fields: [] },
  { id: "mnemonics", label: "私人口诀", fields: [] },
  { id: "advanced", label: "高级自定义", fields: [
    {key:"llm_temperature",label:"温度",type:"number"},
    {key:"llm_output_limit",label:"输出 token 上限（0 = 任务默认）",type:"number"},
    {key:"llm_timeout_seconds",label:"模型请求超时（秒）",type:"number"},
    {key:"llm_proxy_url",label:"HTTP 代理（可选）",type:"text"},
    {key:"llm_extra_body",label:"扩展请求参数 JSON（OpenAI 兼容）",type:"textarea"},
  ]},
  {
    id: "model",
    label: "向量 / OCR",
    fields: [
      { key: "embedding_model", label: "Embedding 模型", type: "text" },
        { key: "ocr_model", label: "云端 OCR 模型（推荐 qwen3.5-ocr）", type: "text" },
      { key: "dashscope_base_url", label: "DashScope Base URL", type: "text" },
    ],
  },
  {
    id: "retrieval",
    label: "检索",
    fields: [
      { key: "similarity_threshold", label: "相似度阈值", type: "number" },
      { key: "rerank_enabled", label: "启用 Rerank", type: "checkbox" },
      { key: "rerank_model", label: "Rerank 模型", type: "text" },
      { key: "rerank_candidate_count", label: "Rerank 候选数", type: "number" },
      { key: "rerank_dynamic", label: "动态重排候选（实验）", type: "checkbox" },
      { key: "request_cache", label: "跨任务复用向量、重排及核验过的选证", type: "checkbox" },
      { key: "rewrite_first", label: "二次检索先改写再合并选证（实验）", type: "checkbox" },
      { key: "second_search", label: "未匹配时二次检索（Flash，额外计费）", type: "checkbox" },
      { key: "dense_books", label: "全书向量补充召回（实验）", type: "checkbox" },
      { key: "resolve_conflicts", label: "评分冲突时检查后续候选（实验）", type: "checkbox" },
      { key: "parent_child", label: "短片段重排、完整段落解析（实验）", type: "checkbox" },
      { key: "rerank_timeout_seconds", label: "Rerank 超时(秒)", type: "number" },
      { key: "batch_process_size", label: "批处理大小", type: "number" },
    ],
  },
  {
    id: "generation",
    label: "生成",
    fields: [
      { key:"generation_lean_prompt",label:"精简教学提示（实验）",type:"checkbox" },
      { key:"generation_economy_prompt",label:"压缩重复说明（实验）",type:"checkbox" },
      { key:"generation_shared_prefix",label:"教材解析共享固定提示前缀（实验）",type:"checkbox" },
      { key:"generation_unique_evidence",label:"相同证据正文只发送一次（实验）",type:"checkbox" },
      { key:"generation_token_budget",label:"本轮教材生成 Token 预算",type:"number" },
      { key:"generation_cost_budget",label:"本轮教材生成费用预算（元）",type:"number" },
      { key:"generation_input_price",label:"输入单价（元/百万 Token）",type:"number" },
      { key:"generation_output_price",label:"输出单价（元/百万 Token）",type:"number" },
      { key:"generation_rank_price",label:"重排单价（元/百万 Token）",type:"number" },
      { key: "generation_concurrency", label: "生成并发", type: "number" },
      { key: "generation_adaptive_concurrency", label: "自适应并发", type: "checkbox" },
      { key: "generation_smart_routing", label: "智能路由", type: "checkbox" },
      { key: "generation_compact_output", label: "精简输出结构并同步校对", type: "checkbox" },
      { key: "generation_verify_conflicts", label: "答案冲突时独立复核", type: "checkbox" },
      { key: "generation_economy_routing", label: "简单题减少思考（实验）", type: "checkbox" },
      { key: "generation_hard_use_pro", label: "难题使用备用模型", type: "checkbox" },
      { key: "generation_force_flash", label: "仅使用主模型", type: "checkbox" },
      { key: "generation_pro_concurrency", label: "备用模型并发", type: "number" },
      { key: "automatic_general_fallback", label: "自动通识兜底", type: "checkbox" },
    ],
  },
]

const PROVIDERS = [
  { id: "deepseek", label: "DeepSeek", protocol: "OpenAI 兼容" },
  { id: "claude", label: "Claude", protocol: "Anthropic Messages" },
  { id: "gemini", label: "Gemini", protocol: "Gemini generateContent" },
  { id: "custom", label: "自定义服务", protocol: "" },
]
const activeTab = ref("api")
const draft = reactive<Record<string, string>>({ llm_provider: "deepseek" })
const providerId = computed(() => draft.llm_provider || "deepseek")
const provider = computed(() => PROVIDERS.find(p => p.id === providerId.value) || PROVIDERS[0]!)
const hardModelKey = computed(() => providerId.value + "_hard_model")
const officialFlash = computed(() => providerId.value === "deepseek" && /^https:\/\/api\.deepseek\.com(?::443)?(?:\/|$)/i.test(draft.deepseek_base_url || ""))
const secondaryFields = new Set(["generation_hard_use_pro", "generation_force_flash", "generation_pro_concurrency"])
const credentialDraft = reactive<Record<string, string>>({})
const saving = ref(false)
const testing = reactive<Record<string, boolean>>({})
const testResults = reactive<Record<string, { ok: boolean; message: string; elapsed_ms?: number } | null>>({})
const pending = new Map<string, string>()
const build = ref<{version?:string;buildId?:string;builtAt?:string}>({})
const modelOptions = ref<string[]>([])
const presets = ref<{name:string;settings:Record<string,string>}[]>([])
const presetIndex = ref("")
const presetName = ref("")
const openaiCompatible = computed(() => providerId.value === "deepseek" || (providerId.value === "custom" && draft.custom_protocol === "openai"))

function applyPreset() {
  if (presetIndex.value === "") return
  const preset=presets.value[Number(presetIndex.value)]
  if (!preset) return
  Object.assign(draft,preset.settings)
  for (const key of Object.keys(credentialDraft)) credentialDraft[key]=""
  presetName.value=preset.name
  modelOptions.value=[]
}
function savePreset() {
  const name=presetName.value.trim()
  if (!name) {toast("请填写配置方案名称", "destructive");return}
  const fields=Object.fromEntries(Object.entries(draft).filter(([key]) => key.startsWith("llm_") || key.startsWith(`${providerId.value}_`)))
  const item={name,settings:fields}
  const index=presets.value.findIndex(p=>p.name===name)
  if (index>=0) presets.value[index]=item
  else if (presets.value.length<30) presets.value.push(item)
  else {toast("最多保存 30 个方案", "destructive");return}
  draft.model_presets_json=JSON.stringify(presets.value)
  presetIndex.value=String(presets.value.findIndex(p=>p.name===name))
  toast("方案已加入草稿，请点击保存使其生效")
}
function deletePreset() {
  if (presetIndex.value === "") return
  presets.value.splice(Number(presetIndex.value),1)
  draft.model_presets_json=JSON.stringify(presets.value)
  presetIndex.value=""
}
async function fetchModels() {
  const id=providerId.value
  if (testing[id]) return
  const requestId=`models-${Date.now()}`
  pending.set(id,requestId); testing[id]=true; modelOptions.value=[]
  try {await invoke("settings","models",{provider:id,settings:{...draft},api_key:credentialDraft[id]?.trim() || "",request_id:requestId})}
  catch(e:any) { testing[id]=false;pending.delete(id);toast(e.message || String(e),"destructive") }
}

function invalidateTests() {
  pending.clear()
  for (const key of Object.keys(testing)) testing[key] = false
  for (const key of Object.keys(testResults)) testResults[key] = null
}
watch([draft, credentialDraft], invalidateTests, { deep: true, flush: "sync" })
watch([providerId,()=>draft[`${providerId.value}_base_url`],()=>draft.custom_protocol,()=>credentialDraft[providerId.value]],()=>{modelOptions.value=[]})
watch(() => props.open, async (open) => {
  invalidateTests()
  for (const key of Object.keys(credentialDraft)) credentialDraft[key] = ""
  if (!open) return
  activeTab.value = "api"
  try {
    await settings.load()
    for (const key of Object.keys(draft)) delete draft[key]
    Object.assign(draft, settings.settings)
    try {presets.value=JSON.parse(draft.model_presets_json || "[]")} catch {presets.value=[]}
    presetIndex.value="";presetName.value="";modelOptions.value=[]
  } catch { toast("设置加载失败", "destructive") }
}, { immediate: true })

onMounted(() => {
  invoke<typeof build.value>("settings", "build_info").then(value => { build.value = value }).catch(() => {})
  onApiTestResult((result) => {
    if (!props.open || !result.request_id || pending.get(result.provider) !== result.request_id) return
    pending.delete(result.provider)
    testing[result.provider] = false
    testResults[result.provider] = result
    if (result.kind === "models" && result.ok) modelOptions.value=result.models || []
  }).catch(() => {})
})

async function save() {
  if (saving.value) return
  saving.value = true
  try {
    const payload = Object.fromEntries(Object.entries(draft).map(([key, value]) => [key, String(value)]))
    const keys = Object.fromEntries(Object.entries(credentialDraft).filter(([, value]) => value.trim()).map(([key, value]) => [key, value.trim()]))
    await settings.save(payload, keys)
    toast("设置已保存，新任务将使用所选模型服务", "success")
    emit("update:open", false)
  } catch (e: any) { toast(`保存失败：${e?.message ?? e}`, "destructive") }
  finally { saving.value = false }
}

async function testConnection(id: string) {
  if (testing[id]) return
  const requestId = `${Date.now()}-${Math.random().toString(36).slice(2)}`
  pending.set(id, requestId)
  testing[id] = true
  testResults[id] = null
  try { await settings.test(id, { ...draft }, credentialDraft[id]?.trim() || "", requestId) }
  catch (e: any) {
    if (pending.get(id) !== requestId) return
    pending.delete(id)
    testing[id] = false
    testResults[id] = { ok: false, message: e?.message ?? String(e) }
  }
}

const inputClass =
  "h-9 w-full rounded-md border border-border bg-background px-3 text-sm outline-none transition-colors duration-fast focus:border-primary"
</script>

<template>
  <div v-if="open" class="fixed inset-0 z-50 flex items-center justify-center">
    <div class="absolute inset-0 bg-black/45" @click="emit('update:open', false)"></div>

    <div class="relative flex h-[760px] max-h-[92vh] w-[820px] max-w-[calc(100vw-4rem)] flex-col rounded-lg bg-background shadow-overlay">
      <div class="flex h-14 shrink-0 items-center justify-between border-b border-border px-4">
        <span class="text-base font-semibold">设置</span>
        <button
          class="flex h-8 w-8 items-center justify-center rounded-md text-foreground-secondary transition-colors duration-fast hover:bg-muted"
          @click="emit('update:open', false)"
        >
          <PhX :size="18" />
        </button>
      </div>

      <div class="flex shrink-0 gap-1 overflow-x-auto border-b border-border px-4 pt-2">
        <button
          v-for="group in GROUPS"
          :key="group.id"
          class="rounded-t-md px-3 py-2 text-sm transition-colors duration-fast"
          :class="activeTab === group.id
            ? 'bg-primary-soft font-medium text-primary'
            : 'text-foreground-secondary hover:bg-muted'"
          @click="activeTab = group.id"
        >
          {{ group.label }}
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto p-4">
        <div v-if="activeTab === 'api'" class="space-y-4">
          <details class="rounded-md border border-border p-3 text-sm" open>
            <summary class="cursor-pointer font-medium">如何选择模型、协议和中转站</summary>
            <div class="mt-2 space-y-2 text-xs text-foreground-secondary">
              <p>官方服务可直接选择 DeepSeek、Claude 或 Gemini；中转站／本地服务选择“自定义服务”，并按服务商文档选择实际协议。模型品牌不等于接口协议：代理提供 OpenAI 兼容接口时，应选 OpenAI 兼容。</p>
              <p>填写 API 基础地址，例如 https://你的中转站/v1 或 Gemini 的 /v1beta，保留服务商指定的路径前缀；程序自动补全请求路径。不要在地址内填写密钥、查询参数或账号密码。</p>
              <p>模型名称必须是该服务实际接受的 API ID，大小写以服务商为准，不能填宣传名称。DeepSeek 官方调用名使用 deepseek-flash；不要因为底层版本升级改成展示名称。</p>
              <p>主模型用于普通题和整理；备用模型应在同一地址／密钥下可调用。需要始终使用一种模型时，在“生成”页启用“仅使用主模型”。</p>
              <p>保存只影响新启动的任务，进行中的任务使用原配置。解析、向量、OCR、重排服务分别配置；更换解析中转站不会自动切换教材云服务。</p>
              <p>教材原页视觉补充和 OCR 接力沿用各自的 Qwen／DeepSeek 配置；这里的主模型选择针对题目整理和解析生成。中转提供文本模型不代表它支持图片输入。</p>
            </div>
          </details>
          <div class="rounded-md border border-border p-3 space-y-2">
            <label class="block text-sm">已保存配置方案（不包含密钥）
              <select v-model="presetIndex" :class="inputClass" aria-label="配置方案" @change="applyPreset">
                <option value="">选择方案</option><option v-for="(p,index) in presets" :key="index" :value="String(index)">{{p.name}}</option>
              </select>
            </label>
            <div class="flex gap-2"><input v-model="presetName" :class="inputClass" aria-label="方案名称" maxlength="80" placeholder="方案名称，例如日常中转／本地服务" />
              <button class="shrink-0 text-sm" @click="savePreset">保存为方案</button><button class="shrink-0 text-sm" :disabled="presetIndex === ''" @click="deletePreset">移除方案</button></div>
            <p class="text-xs text-foreground-secondary">方案保存地址、协议、模型及高级参数；点击底部保存才写入。密钥独立存储，更换地址需重新填写对应密钥，避免向新地址误发旧密钥。</p>
          </div>
          <label class="block text-sm">用于题目整理与解析的服务
            <select v-model="draft.llm_provider" :class="inputClass" aria-label="模型服务">
              <option v-for="item in PROVIDERS" :key="item.id" :value="item.id">{{ item.label }}</option>
            </select>
          </label>
          <label v-if="providerId === 'custom'" class="block text-sm">接口协议
            <select v-model="draft.custom_protocol" :class="inputClass" aria-label="接口协议">
              <option value="openai">OpenAI 兼容（Chat Completions）</option>
              <option value="anthropic">Claude 原生（Messages）</option>
              <option value="gemini">Gemini 原生（generateContent）</option>
            </select>
          </label>
          <p v-else class="text-xs text-foreground-secondary">{{ provider.protocol }}；使用中转服务时，可选择“自定义服务”并指定对应协议。</p>
          <label class="block text-sm">API URL
            <input v-model="draft[`${providerId}_base_url`]" :class="inputClass" aria-label="API URL" placeholder="https://服务地址/v1" spellcheck="false" />
          </label>
          <p v-if="officialFlash" class="text-sm">deepseek-flash · 自动使用官方最新 Flash，难题也使用此模型。智能路由只调整思考模式。</p>
          <label v-else class="block text-sm">模型名称
            <input v-model="draft[`${providerId}_model`]" list="llm-model-options" :class="inputClass" aria-label="模型名称" placeholder="填写服务商提供的模型 ID" spellcheck="false" />
            <datalist id="llm-model-options"><option v-for="model in modelOptions" :key="model" :value="model" /></datalist>
          </label>
          <button v-if="openaiCompatible && !officialFlash" class="text-sm text-primary" :disabled="testing[providerId]" @click="fetchModels">读取服务提供的模型列表（也可直接手填）</button>
          <label class="block text-sm">{{ provider.label }} API Key
            <span class="text-xs text-foreground-secondary">{{ settings.credentials[providerId] ? '（已保存，留空沿用；更换地址需重填）' : '（未配置）' }}</span>
            <input v-model="credentialDraft[providerId]" type="password" :class="inputClass" aria-label="模型 API Key" autocomplete="off" placeholder="请输入 API Key" />
          </label>
          <button class="h-9 rounded-md border border-border px-3 text-sm disabled:opacity-40" :disabled="testing[providerId]" @click="testConnection(providerId)">
            {{ testing[providerId] ? '测试中…' : '测试模型连通性' }}
          </button>
          <p v-if="testResults[providerId]" class="break-words text-xs" :class="testResults[providerId]!.ok ? 'text-success' : 'text-destructive'" role="status">
            {{ testResults[providerId]!.message }} <span v-if="testResults[providerId]!.elapsed_ms !== undefined">（{{ testResults[providerId]!.elapsed_ms }} ms）</span>
          </p>
          <p class="text-xs text-foreground-secondary">测试使用当前填写内容，实际请求一次模型，会产生少量 API 用量。测试不会保存配置；保存后对新任务生效。密钥存入 Windows 凭据管理器。</p>
          <details v-if="providerId !== 'deepseek'" class="text-sm"><summary class="cursor-pointer">可选：难题备用模型</summary>
            <input v-model="draft[hardModelKey]" :class="inputClass" aria-label="难题备用模型" placeholder="同一服务下的备用模型 ID，留空使用主模型" />
            <p class="mt-1 text-xs text-foreground-secondary">备用模型与主模型共用地址、协议和密钥；复杂题路由在“生成”页配置。自定义中转可以填任意受支持模型 ID。</p>
          </details>
          <div class="border-t border-border pt-3">
            <label class="block text-sm">DashScope API Key（教材向量、Rerank 和云端 OCR）
              <input v-model="credentialDraft.dashscope" type="password" :class="inputClass" autocomplete="off" :placeholder="settings.credentials.dashscope ? '已保存，输入以更换' : '请输入 DashScope API Key'" />
            </label>
            <button class="mt-2 h-9 rounded-md border border-border px-3 text-sm" :disabled="testing.dashscope" @click="testConnection('dashscope')">{{ testing.dashscope ? '测试中…' : '测试向量模型' }}</button>
            <p v-if="testResults.dashscope" class="mt-1 break-words text-xs" :class="testResults.dashscope.ok ? 'text-success' : 'text-destructive'">{{ testResults.dashscope.message }}</p>
            <p class="mt-1 text-xs text-foreground-secondary">地址与模型在“向量 / OCR”中配置；测试使用该页当前填写内容。</p>
          </div>
        </div>

        <MnemonicLibraryPanel v-else-if="activeTab === 'mnemonics'" />
        <div v-else class="space-y-4">
          <div v-if="activeTab==='retrieval'" class="flex gap-4 text-sm"><button @click="cacheAction()">查看本地缓存</button><button @click="cacheAction(true)">清除缓存</button>{{cacheInfo}}</div>
          <template v-for="group in GROUPS" :key="group.id">
            <template v-if="activeTab === group.id">
              <div v-for="field in group.fields.filter(f => providerId !== 'deepseek' || !secondaryFields.has(f.key))" :key="field.key">
                <label v-if="field.type === 'checkbox'" class="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    class="h-4 w-4 accent-primary"
                    :checked="draft[field.key] === 'true'"
                    @change="draft[field.key] = ($event.target as HTMLInputElement).checked ? 'true' : 'false'"
                  />
                  {{ field.label }}
                </label>
                <template v-else>
                  <label class="mb-1 block text-xs text-foreground-secondary">{{ field.label }}</label>
                  <textarea v-if="field.type === 'textarea'" v-model="draft[field.key]" class="w-full min-h-24 rounded-md border border-border bg-background p-2 text-sm font-mono" :aria-label="field.label" />
                  <input v-else
                    v-model="draft[field.key]"
                    :type="field.type"
                    :class="inputClass"
                  />
                </template>
                <p v-if="SETTINGS_HELP[field.key]" class="mt-1 text-xs leading-relaxed text-foreground-secondary">{{SETTINGS_HELP[field.key]}}</p>
              </div>
            </template>
          </template>
          <div v-if="activeTab === 'advanced'" class="space-y-3 text-sm">
            <label class="block">思考参数发送方式（OpenAI 兼容）<select v-model="draft.llm_thinking_mode" :class="inputClass" aria-label="思考模式"><option value="auto">自动：仅 DeepSeek 按任务发送</option><option value="enabled">明确启用 thinking</option><option value="disabled">明确关闭 thinking</option><option value="omit">完全不发送 thinking 参数</option></select></label>
            <p class="text-xs text-foreground-secondary">中转不接受 DeepSeek 思考参数时可选择“不发送”；不同模型的专用开关可在扩展 JSON 按服务文档填写。原生协议沿用服务默认思考行为。</p>
            <label class="block">JSON 输出模式（OpenAI 兼容）<select v-model="draft.llm_json_mode" :class="inputClass" aria-label="JSON 输出模式"><option value="auto">自动：DeepSeek 结构化任务启用</option><option value="on">强制请求 JSON Object</option><option value="off">不发送 response_format</option></select></label>
            <p class="text-xs text-foreground-secondary">部分中转不支持 response_format，可关闭。无论是否发送该参数，解析入库前仍需通过结构校验。</p>
          </div>
        </div>
      </div>

      <div class="flex shrink-0 items-center justify-end gap-2 border-t border-border p-4">
        <p class="mr-auto text-xs text-foreground-secondary" aria-label="程序构建信息">版本 {{build.version || '未知'}} · {{build.buildId || '未知构建'}}<br />{{build.builtAt}}</p>
        <button
          class="h-9 rounded-md border border-border px-4 text-sm text-foreground-secondary transition-colors duration-fast hover:bg-muted"
          @click="emit('update:open', false)"
        >
          取消
        </button>
        <button
          class="h-9 rounded-md bg-primary px-4 text-sm text-onprimary transition-colors duration-fast hover:bg-primary-hover disabled:opacity-40"
          :disabled="saving"
          @click="save"
        >
          {{ saving ? "保存中…" : "保存" }}
        </button>
      </div>
    </div>
  </div>
</template>
