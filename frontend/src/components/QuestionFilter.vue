<script setup lang="ts">
import {computed, nextTick, onUnmounted, ref} from "vue"

const props=defineProps<{label:string; modelValue:string; items:{label:string;value:string}[]}>()
const emit=defineEmits<{(event:"update:modelValue",value:string):void; (event:"change"):void}>()
const button=ref<HTMLButtonElement>()
const menu=ref<HTMLElement>()
const visible=ref(false)
const active=ref(0)
const style=ref({})
const options=computed(()=>[{label:props.label,value:""},...props.items])
const current=computed(()=>Math.max(0,options.value.findIndex(x=>x.value===props.modelValue)))
function close(){
  visible.value=false
  window.removeEventListener("resize", close)
  document.removeEventListener("scroll", outside, true)
  document.removeEventListener("pointerdown", outside, true)
}
function outside(e:Event){
  if(!menu.value?.contains(e.target as Node) && !button.value?.contains(e.target as Node)) close()
}
function reveal(){
  nextTick(()=>menu.value?.children[active.value]?.scrollIntoView?.({block:"nearest"}))
}
function show(){
  if(visible.value) return
  const r=button.value!.getBoundingClientRect()
  const width=Math.min(innerWidth-16,Math.max(r.width,220))
  const up=innerHeight-r.bottom<230 && r.top>innerHeight-r.bottom
  style.value={left:Math.max(8,Math.min(r.left,innerWidth-width-8))+"px",width:width+"px",
    [up?"bottom":"top"]:(up?innerHeight-r.top+4:r.bottom+4)+"px",
    maxHeight:Math.min(320,(up?r.top:innerHeight-r.bottom)-12)+"px"}
  active.value=current.value
  visible.value=true
  window.addEventListener("resize", close)
  document.addEventListener("scroll",outside,true)
  document.addEventListener("pointerdown",outside,true)
  reveal()
}
function choose(i:number){
  const value=options.value[i]?.value
  close()
  button.value?.focus({preventScroll:true})
  if(value!==undefined && value!==props.modelValue){
    emit("update:modelValue",value)
    emit("change")
  }
}
function key(e:KeyboardEvent){
  if(e.key==="Tab" || e.key==="Escape"){close();return}
  if(!["ArrowDown","ArrowUp","Enter"," ","Home","End"].includes(e.key))return
  e.preventDefault()
  if(!visible.value){show();return}
  const last=options.value.length-1
  if(e.key==="Enter"||e.key===" ") return choose(active.value)
  active.value=e.key==="Home"?0:e.key==="End"?last:Math.max(0,Math.min(last,active.value+(e.key==="ArrowDown"?1:-1)))
  reveal()
}
onUnmounted(close)
</script>
<template>
  <button ref="button" type="button" role="combobox" :aria-label="label" :aria-expanded="visible"
    :aria-controls="label+'列表'" :aria-activedescendant="visible ? label+active : undefined"
    class="flex min-w-32 max-w-full items-center justify-between gap-3 rounded-md border border-border bg-background px-3 py-2 text-sm focus:ring-2 focus:ring-primary"
    @keydown="key" @blur="close" @click="visible?close():show()">
    <span class="truncate">{{ options[current].label }}</span><span aria-hidden="true">▾</span>
  </button>
  <Teleport to="body">
    <div v-if="visible" :id="label+'列表'" ref="menu" role="listbox" :aria-label="label" :style="style"
      class="fixed z-[100] overflow-y-auto rounded-md border border-border bg-background p-1 shadow-lg" @mousedown.prevent>
      <div v-for="(item,i) in options" :id="label+i" :key="item.value" role="option" :aria-selected="i===current"
        class="cursor-pointer break-words rounded px-3 py-2 text-sm text-foreground hover:bg-muted"
        :class="{'bg-primary-soft':i===active,'font-semibold text-primary':i===current}"
        @click="choose(i)">{{item.label}}</div>
    </div>
  </Teleport>
</template>
