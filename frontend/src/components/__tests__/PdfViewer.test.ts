import { expect, it, vi } from "vitest"
import { flushPromises, mount } from "@vue/test-utils"
import PdfViewer from "../review/PdfViewer.vue"

const { getDocument, getPage } = vi.hoisted(() => ({ getDocument: vi.fn(), getPage: vi.fn() }))
vi.mock("pdfjs-dist", () => ({ getDocument, GlobalWorkerOptions: {} }))

it("翻到同一教材的另一页不重新打开文档", async () => {
  const ctx = vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null)
  const destroy = vi.fn(async () => {})
  getPage.mockResolvedValue({ getViewport: () => ({ width: 100, height: 100 }),
    render: () => ({ promise: Promise.resolve(), cancel: vi.fn() }) })
  getDocument.mockReturnValue({ promise: Promise.resolve({ numPages: 20, getPage, destroy }) })
  const panel = mount(PdfViewer, { props: { src: "test.pdf", page: 2 } })
  try {
    await flushPromises()
    await panel.setProps({ page: 8 })
    await flushPromises()
    expect(getDocument).toHaveBeenCalledTimes(1)
    expect(getPage.mock.calls.map(([page]) => page)).toEqual([2, 8])
  } finally { panel.unmount(); ctx.mockRestore() }
  expect(destroy).toHaveBeenCalledTimes(1)
})
