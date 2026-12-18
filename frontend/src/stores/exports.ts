import { defineStore } from "pinia"
import { invoke } from "../lib/bridge"

export interface ExportRecord {
  id: number; set_id: string; export_type: string
  output_path: string; item_count: number; created_at: string
}

export const TYPE_LABELS: Record<string, string> = {
  json_v2: "JSON v2", xlsx_v2: "XLSX v2", mapping: "解析映射",
  full: "完整题库", issues: "问题报告",
}

export const useExportsStore = defineStore("exports", {
  state: () => ({
    sets: [] as { id: string; name: string; question_count: number; approved_count?: number }[],
    setId: "",
    outputDir: "",
    split: false,
    exporting: false, token:"", cancellable:false,
    progress: { stage: "", current: 0, total: 0 },
    resultLines: [] as string[],
    history: [] as ExportRecord[],
  }),
  actions: {
    async cancel() {
      if (!this.token || !this.cancellable) return
      await invoke("exports","cancel",{token:this.token})
      this.cancellable=false
      this.progress.stage="正在取消"
    },
    async runExport(mode: "full" | "incremental" | "issues") {
      if (this.exporting) throw { code: "export_busy", message: "导出正在进行，请等待完成" }
      this.exporting = true
      this.progress = { stage: "准备导出", current: 0, total: 0 }
      try {
        const { token } = await invoke<{token:string}>("exports", "start", {
          mode, set_id: this.setId, output_dir: this.outputDir, split_by_subject: this.split,
        })
        this.token=token
        for (;;) {
          const task = await invoke<{status:string;cancellable:boolean;stage:string;current:number;total:number;message?:string;result?:Record<string,any>}>("exports", "status", { token })
          this.cancellable=task.cancellable
          this.progress = { stage: task.stage, current: task.current, total: task.total }
          if (task.status === "completed") { this.progress.stage = "导出完成"; return task.result! }
          if (task.status === "failed" || task.status === "cancelled") throw {code:"export_failed",message:task.message || "导出失败"}
          await new Promise(resolve => setTimeout(resolve, 400))
        }
      } finally { this.exporting = false; this.token=""; this.cancellable=false }
    },
    async exportIncremental() {
        const result = await this.runExport("incremental")
        this.resultLines = [`已导出 ${result.ready} 道变更题；待审核 ${result.pending} 道；导出异常 ${result.issues.length} 道`, ...result.files, `检查报告：${result.report}`]
        await this.loadHistory()
    },
    async init() {
      const options = await invoke<{ sets: { id: string; name: string; question_count: number; approved_count?: number }[] }>("imports", "list_sets")
      this.sets = options.sets
      if (this.sets.length && !this.setId) this.setId = this.sets[0].id
      if (!this.outputDir) this.outputDir = (await invoke<{ path: string }>("exports", "default_dir")).path
      await this.loadHistory()
    },
    async loadHistory() {
      const response = await invoke<{ records: ExportRecord[] }>(
        "exports", "history", { set_id: "", limit: 30 })
      this.history = response.records
    },
    async pickDirectory() {
      const { path } = await invoke<{ path: string }>(
        "exports", "pick_directory", { current: this.outputDir })
      if (path) this.outputDir = path
    },
    async exportData() {
        const result = await this.runExport("full")
        if (Array.isArray(result.files)) {
          this.resultLines = [
            ...(result.files as string[]).map((path) => `拆分文件：${path}`),
            `兼容解析映射：${result.mapping}`,
          ]
        } else {
          this.resultLines = [
            `JSON v2：${result.json}`,
            `XLSX v2：${result.xlsx}`,
            `兼容解析映射：${result.mapping}`,
          ]
        }
        await this.loadHistory()
    },
    async exportIssues() {
      const result = await this.runExport("issues")
      this.resultLines = [`问题报告：${result.path}`]
    },
    async openFolder() {
      await invoke("exports", "open_folder", { path: this.outputDir })
    },
  },
})
