import { beforeEach, describe, expect, it, vi } from "vitest"
import { createPinia, setActivePinia } from "pinia"
import { mount } from "@vue/test-utils"

vi.mock("../../lib/bridge", () => ({ invoke: vi.fn() }))
// jsdom 无法真实渲染 PDF；桩掉 PdfViewer 避免加载 pdfjs-dist
vi.mock("../review/PdfViewer.vue", () => ({ default: { template: "<div data-test=pdf-viewer />" } }))

import EvidencePanel from "../review/EvidencePanel.vue"
import { useReviewStore } from "../../stores/review"

const EVIDENCE = [
  { textbook: "外科学", textbook_version: "第10版", source_file: "book.pdf",
    source_page: 508, pdf_page: 547, score: 0.82, text: "教材原文摘录……",
    source_path: "C:/textbooks/book.pdf" },
  { textbook: "病理学", source_file: "patho.pdf", source_page: null, pdf_page: 12,
    score: 0.61, text: "另一条摘录", source_path: "C:/textbooks/patho.pdf" },
]

describe("EvidencePanel", () => {
  beforeEach(() => { setActivePinia(createPinia()) })

  it("展开同页文字不改变原页定位，旧数据保留已保存片段", async () => {
    const store = useReviewStore()
    store.detail = { evidence: [{ ...EVIDENCE[0], pageBlocks: ["同页起始", "同页结束"] }, EVIDENCE[1]] }
    const wrapper = mount(EvidencePanel)
    const summaries = wrapper.findAll("summary")
    expect(summaries[0].text()).toContain("展开同页原文")
    await summaries[0].trigger("click")
    expect(wrapper.text()).toContain("同页结束")
    expect(summaries[1].text()).toContain("已保存片段")
    expect(store.selectedEvidenceIndex).toBe(0)
  })

  it("渲染证据列表并默认选中第一条", async () => {
    const store = useReviewStore()
    store.detail = { evidence: EVIDENCE }
    const wrapper = mount(EvidencePanel)
    expect(wrapper.text()).toContain("外科学")
    expect(wrapper.text()).toContain("第10版")
    expect(wrapper.text()).toContain("课本第 508 页")
    expect(wrapper.text()).toContain("0.820")
    expect(store.selectedEvidenceIndex).toBe(0)
  })

  it("印刷页缺失时只显示物理页，不猜测", () => {
    const store = useReviewStore()
    store.detail = { evidence: EVIDENCE }
    const wrapper = mount(EvidencePanel)
    const citation = wrapper.findAll("[data-test=evidence-item]")[1]
    expect(citation.text()).toContain("PDF 第 12 页")
    expect(citation.text()).not.toContain("课本第")
  })

  it("同书候选各自显示短引与支持项，点击定位对应物理页", async () => {
    const store = useReviewStore()
    store.detail = { evidence: [EVIDENCE[0], {...EVIDENCE[0], source_page: 509, pdf_page: 548,
      excerpt: "第二页的短引", supportedClues: ["选项 C"]}] }
    const wrapper = mount(EvidencePanel)
    const row = wrapper.findAll("[data-test=evidence-item]")[1]
    expect(row.text()).toContain("课本第 509 页")
    expect(row.text()).toContain("第二页的短引")
    expect(row.text()).toContain("选项 C")
    await row.trigger("click")
    const { flushPromises } = await import("@vue/test-utils")
    await flushPromises()
    expect(wrapper.get("[data-test=pdf-viewer]").attributes("page")).toBe("548")
  })

  it("点击证据更新选中索引", async () => {
    const store = useReviewStore()
    store.detail = { evidence: EVIDENCE }
    const wrapper = mount(EvidencePanel)
    await wrapper.findAll("[data-test=evidence-item]")[1].trigger("click")
    expect(store.selectedEvidenceIndex).toBe(1)
  })

  it("无证据时显示空态", () => {
    const store = useReviewStore()
    store.detail = { evidence: [] }
    const wrapper = mount(EvidencePanel)
    expect(wrapper.text()).toContain("没有教材证据")
  })
})
