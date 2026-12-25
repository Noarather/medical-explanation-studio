import { nextTick } from "vue"
import { defineStore } from "pinia"
import { invoke } from "../lib/bridge"
import type { EditorBlock } from "../lib/blocks"

export interface ReviewListRow {
  id: number; external_id: string; subject: string; question_type: string
  prompt_text: string; pipeline_status: string; review_status: string
  match_score: number | null; evidence_grade: string; updated_at: string
  review_reason?: string
  answer_check?: string
}

export interface ReviewFields {
  tags: string[]; knowledgePoints: string[]; suggestedTags: string[]
  mnemonic: string; briefExplanation: string
}

export const useReviewStore = defineStore("review", {
  state: () => ({
    sets: [] as { id: string; name: string; question_count: number }[],
    setId: "",
    reviewStatus: "",
    pipelineStatus: "exceptions",
    search: "",
    rows: [] as ReviewListRow[],
    total: 0,
    page: 0,
    pageSize: 200,
    listLoading: false,
    listSeq: 0, openSeq: 0, cacheSeq: 0, summarySeq: 0, acting: false,
    previews: {} as Record<number,string>,
    currentId: null as number | null,
    detail: null as Record<string, any> | null,
    blocks: [] as EditorBlock[],
    fields: { tags: [], knowledgePoints: [], suggestedTags: [], mnemonic: "", briefExplanation: "" } as ReviewFields,
    subject: "",
    dirty: false,
    saving: false,
    approvingAll: false,
    skipRejectConfirm: false,
    selectedEvidenceIndex: 0,
    selected: [] as number[],
    automatic: {enabled: true, checked: 0, approved: 0, approved_total: 0, pending: 0, waiting: 0, reasons: {} as Record<string, number>},
    automaticBusy: false,
  }),
  getters: {
    pageCount(): number { return Math.max(1, Math.ceil(this.total / this.pageSize)) },
    raw(): Record<string, any> { return this.detail?.raw ?? {} },
    evidence(): Record<string, any>[] { return this.detail?.evidence ?? [] },
    selectedEvidence(): Record<string, any> | null {
      return this.evidence[this.selectedEvidenceIndex] ?? this.evidence[0] ?? null
    },
  },
  actions: {
    async init() {
      const filter = new URLSearchParams(window.location.hash.split("?")[1] || window.location.search).get("filter")
      if (!this.dirty && (filter==="answer_doubt" || filter==="pending")) {
        this.reviewStatus = filter==="pending" ? "pending" : ""
        this.pipelineStatus = filter==="pending" ? "generated" : "answer_doubt"
        this.setId = ""; this.search = ""; this.page = 0; this.clearSelection()
      }
      const options = await invoke<{ sets: { id: string; name: string; question_count: number }[] }>(
        "imports", "list_sets")
      this.sets = options.sets
      await Promise.all([this.summary(), this.load(this.dirty ? null : this.currentId)])
    },
    async summary() {
      const seq = ++this.summarySeq
      const value = await invoke<typeof this.automatic>("review", "summary", {set_id:this.setId})
      if (seq === this.summarySeq && value?.enabled !== undefined) this.automatic = value
    },
    invalidate() {
      this.cacheSeq++
      this.previews = {}
    },
    async preload(id: number, seq: number) {
      const i = this.rows.findIndex(r => r.id === id)
      if (i < 0 || seq !== this.cacheSeq || id !== this.currentId) return
      const ids = [i+1,i+2,i-1].map(n=>this.rows[n]?.id).filter(n=>n && !this.previews[n])
      if (!ids.length) return
      const result = await invoke<{rows:Record<string,any>[]}>("review","prefetch",{question_pks:ids})
      if (seq !== this.cacheSeq || id !== this.currentId) return
      for (const row of result.rows) this.previews[row.id] = JSON.stringify(row)
      const keep = this.rows.slice(Math.max(i-3,0),i+7).map(r=>r.id)
      let size = 0
      for (const key of Object.keys(this.previews).map(Number)) {
        if (!keep.includes(key) || (size += this.previews[key].length*2) > 20*1024*1024) delete this.previews[key]
      }
    },
    async runAutomatic(enabled?: boolean) {
      if (this.automaticBusy) return
      this.summarySeq++
      this.automaticBusy = true
      try {
        this.automatic = await invoke("review", "auto_review", {
          set_id: this.setId, ...(enabled === undefined ? {} : {enabled}),
        })
      } finally { this.automaticBusy = false }
    },
    async load(preferredId: number | null = null) {
      this.invalidate()
      const seq = ++this.listSeq
      this.openSeq++
      this.listLoading = true
      try {
        const response = await invoke<{ rows: ReviewListRow[]; total: number }>("review", "list", {
          set_id: this.setId, review_status: this.reviewStatus,
          pipeline_status: this.pipelineStatus, search: this.search,
          limit: this.pageSize, offset: this.page * this.pageSize,
        })
        if (seq !== this.listSeq) return
        this.rows = response.rows
        this.total = response.total
        if (this.dirty) return
        if (preferredId !== null && this.rows.some((row) => row.id === preferredId)) {
          await this.open(preferredId)
        } else if (this.currentId !== null && !this.rows.some((row) => row.id === this.currentId)) {
          this.clearCurrent()
        }
      } finally {
        if (seq === this.listSeq) this.listLoading = false
      }
    },
    async applyFilters() {
      this.page = 0
      // 筛选/切换题目集后列表内容变化，清空选择避免跨集合批量操作误伤其他题目集的题
      this.clearSelection()
      await this.load()
    },
    async changePage(delta: number) {
      this.page = Math.min(this.pageCount - 1, Math.max(0, this.page + delta))
      await this.load()
    },
    clearCurrent() {
      this.openSeq++
      this.currentId = null
      this.detail = null
      this.blocks = []
      this.fields = { tags: [], knowledgePoints: [], suggestedTags: [], mnemonic: "", briefExplanation: "" }
      this.subject = ""
      this.dirty = false
      this.selectedEvidenceIndex = 0
    },
    async open(questionPk: number) {
      if (this.saving) return
      const seq = ++this.openSeq
      const preview = this.previews[questionPk]
      const detail = preview ? JSON.parse(preview) : await invoke<Record<string, any>>("review", "open", { question_pk: questionPk, readonly:true })
      if (seq !== this.openSeq || this.dirty) return
      this.currentId = questionPk
      this.detail = detail
      const raw = detail.raw ?? {}
      this.blocks = (raw.explanationBlocks ?? []).map((block: Record<string, any>) => ({ ...block }))
      if (!this.blocks.length) {
        this.blocks = [{ blockId: "b01-init", section: "analysis", type: "paragraph", title: "考点解析", text: "" }]
      }
      this.fields = {
        tags: [...(raw.tags ?? [])],
        knowledgePoints: [...(raw.knowledgePoints ?? [])],
        suggestedTags: [...(raw.suggestedTags ?? [])],
        mnemonic: raw.mnemonic ?? "",
        briefExplanation: raw.briefExplanation ?? "",
      }
      this.subject = detail.subject ?? ""
      this.dirty = false
      this.selectedEvidenceIndex = 0
      await nextTick()
      if (seq !== this.openSeq) return
      const epoch = this.cacheSeq
      setTimeout(() => {
        if (seq !== this.openSeq) return
        void this.preload(questionPk,epoch).catch(()=>{})
      }, 0)
    },
    markDirty() {
      this.dirty = true
    },
    useLocalCue(id: string, selected?: {id:string;cue:string;meaning:string}) {
      const item = selected ?? this.detail?.localCues?.find((v: {id:string}) => v.id === id)
      if (!item?.cue || !item.meaning || this.saving || this.fields.mnemonic.trim()
          || this.blocks.some(b => b.title === "记忆口诀")) return
      this.fields.mnemonic = item.cue
      this.blocks.push({ blockId: "cue-" + this.currentId, section: "clinicalNotes",
        type: "table", title: "记忆口诀", columns: ["口诀", "释义"], rows: [[item.cue, item.meaning]] })
      this.markDirty()
    },
    async save() {
      if (this.currentId === null) return
      this.saving = true
      try {
        const response = await invoke<{ saved: boolean; question: Record<string, any> }>("review", "save", {
          question_pk: this.currentId,
          explanation_blocks: this.blocks,
          knowledge_points: this.fields.knowledgePoints,
          tags: this.fields.tags,
          suggested_tags: this.fields.suggestedTags,
          mnemonic: this.fields.mnemonic,
          brief_explanation: this.fields.briefExplanation,
          subject: this.subject,
        })
        this.dirty = false
        // 保存后解析 markdown 已重建，就地同步，供 review() 提交给 review_question
        if (this.detail && response.question?.explanation != null) {
          this.detail.explanation = response.question.explanation
        }
        await this.load()
      } finally {
        this.saving = false
      }
    },
    currentExplanation(): string {
      return String(this.detail?.explanation ?? "")
    },
    async review(action: "approved" | "rejected") {
      if (this.currentId === null) return
      if (this.acting || this.saving) return
      this.acting = true
      try {
      const finishedId = this.currentId
      if (this.dirty) await this.save()
      if (this.currentId !== finishedId) return
      await invoke("review", "review", {
        question_pk: finishedId, action, explanation: this.currentExplanation(),
      })
      await this.advanceAfterAction(finishedId)
      await this.summary()
      } finally { this.acting = false }
    },
    async advanceAfterAction(finishedId: number) {
      const index = this.rows.findIndex((row) => row.id === finishedId)
      const next = this.rows[index + 1] ?? this.rows[index - 1] ?? null
      this.clearCurrent()
      if (next && this.previews[next.id]) {
        await this.open(next.id)
        await this.load()
        if (this.currentId) {
          void this.preload(this.currentId,this.cacheSeq).catch(()=>{})
          return
        }
      } else await this.load()
      if (next && this.rows.some((row) => row.id === next.id)) {
        await this.open(next.id)
      } else if (this.rows.length) {
        await this.open(this.rows[0].id)
      }
    },
    async approveAll() {
      if (!this.setId || this.approvingAll) return { approved: 0, skipped: 0 }
      this.approvingAll = true
      try {
        const result = await invoke<{ approved: number; skipped: number }>("review", "approve_all", { set_id: this.setId })
        this.page = 0
        this.clearSelection()
        this.clearCurrent()
        await this.summary()
        await this.load()
        return result
      } finally { this.approvingAll = false }
    },
    async regenerate() {
      if (this.currentId === null) return
      await invoke("review", "regenerate", { question_pk: this.currentId })
      this.clearCurrent()
      await this.load()
    },
    toggleSelected(id: number) {
      this.selected = this.selected.includes(id)
        ? this.selected.filter((item) => item !== id)
        : [...this.selected, id]
    },
    selectPageRows() {
      this.selected = [...new Set([...this.selected, ...this.rows.map((row) => row.id)])]
    },
    clearSelection() {
      this.selected = []
    },
    async batchSetSubject(subject: string) {
      await invoke("questions", "bulk_set_subject", { question_pks: this.selected, subject })
      this.clearSelection()
      await this.load()
    },
    async batchRegenerate(libraryIds: number[]) {
      await invoke("review", "regenerate_batch", {
        set_id: this.setId, question_ids: this.selected, library_ids: libraryIds,
      })
      this.clearSelection()
      this.clearCurrent()
      await this.load()
    },
    async batchGeneral(): Promise<number> {
      const preview = await invoke<{ count: number }>("review", "general_batch_preview", {
        set_id: this.setId, question_ids: this.selected.length ? this.selected : null,
      })
      if (!preview.count) return 0
      await invoke("jobs", "enqueue", {
        job_type: "general_batch",
        title: `批量通识生成：${preview.count} 题`,
        payload: { set_id: this.setId, question_ids: this.selected.length ? this.selected : null },
      })
      this.clearSelection()
      return preview.count
    },
    async quickPreview(minimumScore: number) {
      return await invoke("review", "quick_review_preview", {
        set_id: this.setId, minimum_score: minimumScore,
      })
    },
    async quickApprove(minimumScore: number, expectedIds: number[]) {
      const result = await invoke<{ approved: number; skipped: number }>(
        "review", "quick_review_approve", {
          set_id: this.setId, minimum_score: minimumScore, expected_ids: expectedIds,
        })
      this.clearCurrent()
      await this.load()
      return result
    },
    async authorizeGeneral() {
      if (this.currentId === null) return
      await invoke("review", "general_authorize", { question_pk: this.currentId })
      this.clearCurrent()
      await this.load()
    },
    async backfillEstimate(kind: string) {
      return await invoke<Record<string, number>>("review", "backfill_estimate", {
        kind, set_id: this.setId,
      })
    },
    async enqueueBackfill(kind: string, title: string) {
      await invoke("jobs", "enqueue", {
        job_type: `${kind === "tags" ? "tag" : kind === "study_points" ? "study_point" : "memory_card"}_backfill`,
        title,
        payload: { set_id: this.setId, include_approved: true },
      })
    },
  },
})
