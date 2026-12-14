<script setup lang="ts">
import { computed } from "vue"
const props = defineProps<{ item: Record<string, unknown> }>()
const blocks = computed(() => Array.isArray(props.item.pageBlocks) ? props.item.pageBlocks.map(String) : [])
const quote = computed(() => String(props.item.quote || props.item.text || ""))
</script>

<template>
  <details v-if="quote || blocks.length" :key="quote" class="mt-1 text-xs">
    <summary class="cursor-pointer py-1 text-primary">{{ blocks.length ? "展开同页原文" : "展开已保存片段" }}</summary>
    <div class="max-h-56 overflow-y-auto whitespace-pre-wrap break-words bg-muted p-2 leading-6">
      <template v-if="blocks.length">
        <p v-for="(block,i) in blocks" :key="i" class="mb-2">{{ block }}</p>
        <p class="text-foreground-secondary">仅显示本页已索引文字，跨页内容请查看 PDF。</p>
      </template>
      <template v-else>{{ quote }}</template>
    </div>
  </details>
</template>
