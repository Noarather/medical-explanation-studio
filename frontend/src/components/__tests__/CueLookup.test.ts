import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { useReviewStore } from '../../stores/review'
import CueLookup from '../review/CueLookup.vue'

const { invoke } = vi.hoisted(()=>({invoke:vi.fn()}))
vi.mock('../../lib/bridge',()=>({invoke}))
it('按题和按词独立查找，切题后不允许写入旧结果',async()=>{
  setActivePinia(createPinia())
  const store = useReviewStore()
  store.currentId = 8
  invoke.mockResolvedValue([{id:'a',cue:'甲乙',meaning:'甲指A'}])
  const w = mount(CueLookup,{props:{pk:8}})
  expect(invoke).not.toHaveBeenCalled()
  await w.find('button').trigger('click')
  await flushPromises()
  expect(invoke).toHaveBeenCalledWith('review','find_cues',{query:'',question_pk:8})
  await w.find('input').setValue('甲')
  await w.findAll('button')[1].trigger('click')
  await flushPromises()
  expect(invoke).toHaveBeenLastCalledWith('review','find_cues',{query:'甲',question_pk:8})
  store.currentId = 9
  await flushPromises()
  expect(w.findAll('button')[2].attributes('disabled')).toBeDefined()
  expect(store.dirty).toBe(false)
})
