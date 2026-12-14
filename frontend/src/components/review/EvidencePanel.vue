<script setup lang="ts">
import { useReviewStore } from "../../stores/review"
import { defineAsyncComponent } from "vue"
import EvidenceContext from "../EvidenceContext.vue"
const PdfViewer = defineAsyncComponent(async () => (await import("./PdfViewer.vue")).default)

const store = useReviewStore()

function pageLabel(item: Record<string, any>): string {
  const page = item.source_page ?? item.sourcePage
  return page ? `课本第 ${page} 页` : ""
}
</script>

<template>
  <div class="flex h-full flex-col">
    <div class="border-b border-border px-3 py-2 text-sm font-medium">
      教材证据（{{ store.evidence.length }} 条）
    </div>
    <div class="max-h-72 overflow-y-auto">
      <div v-for="(item, index) in store.evidence" :key="index">
      <button
        data-test="evidence-item"
        :aria-pressed="index === store.selectedEvidenceIndex"
        class="block w-full border-b border-border px-3 py-2 text-left text-sm hover:bg-muted"
        :class="index === store.selectedEvidenceIndex ? 'bg-primary-soft border-l-2 border-l-primary' : ''"
        @click="store.selectedEvidenceIndex = index"
      >
        <div class="flex items-center justify-between gap-2">
          <span class="truncate font-medium">{{ item.textbook || item.source_file || "教材" }}</span>
          <span v-if="item.score != null" class="shrink-0 text-xs text-foreground-secondary">
            {{ Number(item.score).toFixed(3) }}
          </span>
        </div>
        <div class="text-xs text-foreground-secondary">
          {{ [item.textbook_version || item.version, pageLabel(item),
            (item.pdf_page || item.pdfPage) ? `PDF 第 ${item.pdf_page || item.pdfPage} 页` : "页码未确认"].filter(Boolean).join(" · ") }}
        </div>
        <p class="mt-1 line-clamp-3 text-xs">{{ item.excerpt || item.text || item.quote }}</p>
        <p v-if="item.supportedClues?.length" class="mt-1 text-xs text-foreground-secondary">
          支持判断：{{ item.supportedClues.join("、") }}
        </p>
      </button>
      <EvidenceContext :item="item" class="px-3" />
      </div>
      <div v-if="!store.evidence.length" class="p-4 text-center text-sm text-foreground-secondary">
        没有教材证据。
      </div>
    </div>
    <div class="min-h-0 flex-1">
      <details v-if="store.raw.extensions?.visualEvidence?.length" class="border-b border-border p-3 text-xs">
        <summary>原页视觉补充（模型观察，非教材逐字引文）</summary>
        <div v-for="(item, index) in store.raw.extensions.visualEvidence" :key="index" class="mt-2">
          <p>{{ item.textbook }} · PDF {{ item.pdf_page }} 页 · {{ item.model }} · {{ item.cache }}</p>
          <template v-if="item.ok">
            <p v-for="line in item.visualSupplement?.observations" :key="line">{{ line }}</p>
            <p v-for="line in item.visualSupplement?.transcription_differences" :key="line">转写差异：{{ line }}</p>
            <p v-for="line in item.visualSupplement?.limitations" :key="line">限制：{{ line }}</p>
          </template>
          <p v-else>{{ item.warning }}</p>
        </div>
      </details>
      <PdfViewer
        :key="store.selectedEvidence?.source_path"
        v-if="store.selectedEvidence?.source_path"
        :src="store.selectedEvidence.source_path"
        :page="store.selectedEvidence.pdf_page ?? store.selectedEvidence.pdfPage ?? 1"
      />
      <div v-else class="flex h-full items-center justify-center text-sm text-foreground-secondary">
        选择一条证据查看 PDF 原页。
      </div>
    </div>
  </div>
</template>
