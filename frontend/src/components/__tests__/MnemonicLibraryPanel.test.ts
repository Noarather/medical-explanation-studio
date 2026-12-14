import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MnemonicLibraryPanel from '../MnemonicLibraryPanel.vue'

const { invoke } = vi.hoisted(()=>({invoke:vi.fn()}))
vi.mock('../../lib/bridge',()=>({invoke}))
const sample={total:3,eligible:2,needsReview:1,enabled:true,subjects:{生理学:3},sources:[{fileName:'synthetic.md',sourceHash:'synthetic'}]}
describe('private mnemonic catalog',()=>{
  beforeEach(()=>{invoke.mockReset();invoke.mockImplementation(async (_domain:string, method:string, args?:any)=>{
    if(method==='mnemonic_enabled') return {...sample,enabled:args.enabled}
    return sample
  })})
  it('loads catalog and explains cue-only presentation with basic decoding and costs',async()=>{
    const wrapper=mount(MnemonicLibraryPanel)
    await flushPromises()
    expect(wrapper.text()).toContain('共 3 条')
    expect(wrapper.text()).toContain('基础拆字理解')
    expect(wrapper.text()).toContain('不显示来源页码')
    expect(wrapper.text()).toContain('不另开口诀匹配请求')
    expect(wrapper.text()).toContain('已有解析不会自动改写')
  })
  it('imports only after explicit click',async()=>{
    const wrapper=mount(MnemonicLibraryPanel)
    await flushPromises()
    expect(invoke).not.toHaveBeenCalledWith('settings','import_mnemonics')
    await wrapper.findAll('button')[0]!.trigger('click')
    await flushPromises()
    expect(invoke).toHaveBeenCalledWith('settings','import_mnemonics',{replace_active:false})
  })
  it('replaces only when the explicit replace button is clicked',async()=>{
    const wrapper=mount(MnemonicLibraryPanel)
    await flushPromises()
    await wrapper.findAll('button')[1]!.trigger('click')
    await flushPromises()
    expect(invoke).toHaveBeenCalledWith('settings','import_mnemonics',{replace_active:true})
    expect(wrapper.text()).toContain('不会仅因字数不足被停用')
  })
  it('can disable matching for subsequent requests',async()=>{
    const wrapper=mount(MnemonicLibraryPanel)
    await flushPromises()
    await wrapper.get('input[type=checkbox]').setValue(false)
    await flushPromises()
    expect(invoke).toHaveBeenCalledWith('settings','mnemonic_enabled',{enabled:false})
    expect((wrapper.get('input').element as HTMLInputElement).checked).toBe(false)
  })
})
