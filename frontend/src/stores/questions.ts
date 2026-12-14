import { defineStore } from "pinia"
import { invoke } from "../lib/bridge"

export interface QuestionRow {
  id: number; set_id: string; external_id: string; subject: string; question_type: string
  prompt_text: string; pipeline_status: string; review_status: string
  generation_mode: string | null; match_score: number | null; error_message: string | null
  updated_at: string; question_source: string; tags: string[]; evidence_grade: string
}

export interface QuestionFilters {
  set_id: string; review_status: string; pipeline_status: string
  subject: string; tag: string; question_source: string; search: string
}

export interface TrashRow {
  id: number; external_id: string; subject: string; prompt_text: string
  set_name: string; deleted_at: string | null; purge_after: string | null
}

export interface StatusOption { label: string; review_status: string; pipeline_status: string }

export const STATUS_OPTIONS: StatusOption[] = [
  { label: "全部状态", review_status: "", pipeline_status: "" },
  { label: "等待生成", review_status: "pending", pipeline_status: "queued" },
  { label: "已生成待审核", review_status: "pending", pipeline_status: "generated" },
  { label: "已批准", review_status: "approved", pipeline_status: "" },
  { label: "已驳回", review_status: "rejected", pipeline_status: "" },
  { label: "未匹配", review_status: "", pipeline_status: "unmatched" },
  { label: "缺少教材", review_status: "", pipeline_status: "no_library" },
  { label: "处理失败", review_status: "", pipeline_status: "error" },
  { label: "已匹配·生成失败", review_status: "", pipeline_status: "matched_generation_error" },
]

export const EMPTY_FILTERS: QuestionFilters = {
  set_id: "", review_status: "", pipeline_status: "",
  subject: "", tag: "", question_source: "", search: "",
}

export const useQuestionsStore = defineStore("questions", {
  state: () => ({
    tab: "questions" as "questions" | "trash",
    filters: { ...EMPTY_FILTERS } as QuestionFilters,
    filterOptions: { sets: [] as { id: string; name: string; question_count: number }[],
      subjects: [] as string[], sources: [] as string[], tags: [] as string[] },
    rows: [] as QuestionRow[],
    total: 0,
    page: 0,
    pageSize: 200,
    selected: [] as number[],
    loading: false,
    listRequest: 0,
    selectionRequest: 0,
    filtersRequest: 0,
    detailRequest: 0,
    trashRequest: 0,
    trashLoading: false,
    detail: null as Record<string, unknown> | null,
    detailOpen: false,
    lastExportCount: 0,
    // trash tab
    trashRows: [] as TrashRow[],
    trashTotal: 0,
    trashPage: 0,
    trashSearch: "",
    trashSelected: [] as number[],
  }),
  getters: {
    pageCount(): number { return Math.max(1, Math.ceil(this.total / this.pageSize)) },
    trashPageCount(): number { return Math.max(1, Math.ceil(this.trashTotal / this.pageSize)) },
  },
  actions: {
    async init(): Promise<void> {
      if (this.tab === "trash") return this.loadTrash()
      await Promise.all([this.loadFilters(), this.load()])
    },
    async loadFilters() {
      const request = ++this.filtersRequest
      const options = await invoke<typeof this.filterOptions>("questions", "filters")
      if (request === this.filtersRequest) this.filterOptions = options
    },
    async load(): Promise<void> {
      const request = ++this.listRequest
      this.loading = true
      try {
        const response = await invoke<{ rows: QuestionRow[]; total: number }>(
          "questions", "list", { ...this.filters, limit: this.pageSize, offset: this.page * this.pageSize })
        if (request !== this.listRequest) return
        this.total = response.total
        if (!response.rows.length && this.page >= this.pageCount) {
          this.page = this.pageCount - 1
          return this.load()
        }
        this.rows = response.rows
      } catch (error) {
        if (request !== this.listRequest) return
        this.rows = []
        this.total = 0
        this.clearSelection()
        throw error
      } finally {
        if (request === this.listRequest) this.loading = false
      }
    },
    async applyStatusOption(option: StatusOption) {
      this.filters.review_status = option.review_status
      this.filters.pipeline_status = option.pipeline_status
      await this.applyFilters()
    },
    async applyFilters() {
      this.clearSelection()
      this.closeDetail()
      this.page = 0
      await this.load()
    },
    async resetFilters() {
      this.filters = { ...EMPTY_FILTERS }
      await this.applyFilters()
    },
    async changePage(delta: number) {
      this.page = Math.min(this.pageCount - 1, Math.max(0, this.page + delta))
      await this.load()
    },
    toggleSelected(id: number) {
      ++this.selectionRequest
      this.selected = this.selected.includes(id)
        ? this.selected.filter((item) => item !== id)
        : [...this.selected, id]
    },
    selectPage() {
      ++this.selectionRequest
      this.selected = [...new Set([...this.selected, ...this.rows.map((row) => row.id)])]
    },
    async selectAllFiltered() {
      const request = ++this.selectionRequest
      const response = await invoke<{ ids: number[] }>("questions", "ids", { ...this.filters })
      if (request === this.selectionRequest) this.selected = response.ids
    },
    clearSelection() {
      ++this.selectionRequest
      this.selected = []
    },
    async bulkSetSubject(subject: string) {
      const response = await invoke<{ updated: number }>(
        "questions", "bulk_set_subject", { question_pks: this.selected, subject })
      this.clearSelection()
      await this.load()
      return response.updated
    },
    async moveSelectedToTrash() {
      await invoke("questions", "move_to_trash", { question_pks: this.selected })
      this.clearSelection()
      await this.load()
    },
    async deleteSelected() {
      await invoke("questions", "delete", { question_pks: this.selected })
      this.clearSelection()
      await this.load()
    },
    async exportSelected() {
      const { path } = await invoke<{ path: string }>("imports", "pick_save_path", {
        default_name: "选中题目.json", file_filter: "JSON 文件 (*.json)",
      })
      if (!path) return
      const saved = await invoke<{ path: string; count: number }>(
        "questions", "export_selected", { question_pks: this.selected, path })
      this.lastExportCount = saved.count
    },
    closeDetail() {
      ++this.detailRequest
      this.detailOpen = false
      this.detail = null
    },
    async openDetail(id: number) {
      const request = ++this.detailRequest
      const detail = await invoke<Record<string, unknown>>("questions", "detail", { question_pk: id })
      if (request !== this.detailRequest) return
      this.detail = detail
      this.detailOpen = true
    },
    // --- trash tab ---
    async loadTrash(): Promise<void> {
      const request = ++this.trashRequest
      this.trashLoading = true
      try {
        const response = await invoke<{ rows: TrashRow[]; total: number }>(
          "questions", "trash_list",
          { search: this.trashSearch, limit: this.pageSize, offset: this.trashPage * this.pageSize })
        if (request !== this.trashRequest) return
        this.trashTotal = response.total
        if (!response.rows.length && this.trashPage >= this.trashPageCount) {
          this.trashPage = this.trashPageCount - 1
          return this.loadTrash()
        }
        this.trashRows = response.rows
      } catch (error) {
        if (request !== this.trashRequest) return
        this.trashRows = []
        this.trashTotal = 0
        this.trashSelected = []
        throw error
      } finally {
        if (request === this.trashRequest) this.trashLoading = false
      }
    },
    toggleTrashSelected(id: number) {
      this.trashSelected = this.trashSelected.includes(id)
        ? this.trashSelected.filter((item) => item !== id)
        : [...this.trashSelected, id]
    },
    async restoreSelected() {
      const result = await invoke<{ restored: number; conflicts: string[] }>(
        "questions", "trash_restore", { trash_ids: this.trashSelected })
      this.trashSelected = []
      await this.loadTrash()
      return result
    },
    async purgeSelected() {
      await invoke("questions", "trash_purge", { trash_ids: this.trashSelected })
      this.trashSelected = []
      await this.loadTrash()
    },
  },
})
