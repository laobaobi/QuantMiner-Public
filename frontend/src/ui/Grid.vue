<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {ArrowUpDown,ChevronLeft,ChevronRight,Download} from 'lucide-vue-next'
import {num,csv} from '../client'
const props=withDefaults(defineProps<{
 rows:any[],cols?:Record<string,string>,format?:Record<string,(v:any,r:any)=>any>,
 tone?:Record<string,(v:any,r:any)=>any>,size?:number,selectable?:boolean,
 exportName?:string,empty?:string,active?:string,primary?:string
}>(),{size:15})
const emit=defineEmits(['choose'])
const sortKey=ref(''),desc=ref(true),page=ref(1)
const columns=computed(()=>props.cols||Object.fromEntries(Object.keys(props.rows?.[0]||{}).map(k=>[k,k])))
const sorted=computed(()=>{
 const k=sortKey.value
 if (!k) return props.rows||[]
 return [...props.rows].sort((a,b)=>{
   const x=a[k],y=b[k]
   if (x==null||y==null) return x==null?1:-1
   return (typeof x==='number'?x-y:String(x).localeCompare(String(y),'zh-CN'))*(desc.value?-1:1)
 })
})
watch(()=>props.rows?.length,()=>{page.value=1})
watch(()=>JSON.stringify(props.cols),()=>{sortKey.value='';page.value=1})
const chunk=computed(()=>sorted.value.slice((page.value-1)*props.size,page.value*props.size))
const pages=computed(()=>Math.ceil(sorted.value.length/props.size))
function sort(k:string){
 desc.value=k===sortKey.value?!desc.value:true
 sortKey.value=k
 page.value=1
}
function show(v:any,k:string,r:any){
 const format=props.format?.[k]
 if(format)return format(v,r)
 if(v==null||v==='')return '—'
 if(typeof v==='number')return Number.isInteger(v)?num(v,0):num(v,4)
 return typeof v==='object'?JSON.stringify(v):String(v)
}
function download(){
 const keys=Object.keys(columns.value)
 csv(Object.values(columns.value),sorted.value.map(r=>keys.map(k=>r[k]??'')),props.exportName||'table')
}
</script>
<template>
<div class="gridBox">
 <div class="tableScroll" v-if="chunk.length">
  <table>
   <thead><tr><th v-for="(s,k) in columns" :key="k" @click="sort(k)">{{s}}
   <span v-if="k===sortKey">{{desc?' ↓':' ↑'}}</span><ArrowUpDown v-else :size="11"/></th>
   <th v-if="$slots.actions">操作</th></tr></thead>
   <tbody><tr v-for="(r,i) in chunk" :key="i" :class="{selectable,current:active&&primary&&r[primary]===active}" @click="selectable&&emit('choose',r)">
    <td v-for="(_,k) in columns" :key="k" :class="tone?.[k]?.(r[k],r)" :title="String(show(r[k],k,r))">
       <slot :name="k" :row="r" :value="r[k]">{{show(r[k],k,r)}}</slot>
    </td>
    <td v-if="$slots.actions" @click.stop><div class="row"><slot name="actions" :row="r"/></div></td>
   </tr></tbody>
  </table>
 </div>
 <Blank v-else :title="empty"/>
 <div class="footline" v-if="pages>1||exportName&&chunk.length">
  <span>{{num(sorted.length,0)}} 条</span><span class="grow"/>
  <button class="link" v-if="exportName" @click="download"><Download :size="13"/>导出 CSV</button>
  <template v-if="pages>1"><button class="icon sm" :disabled="page<=1" @click="page--" aria-label="上一页"><ChevronLeft/></button>
  <span>{{page}} / {{pages}}</span>
  <button class="icon sm" :disabled="page>=pages" @click="page++" aria-label="下一页"><ChevronRight/></button></template>
 </div>
</div>
</template>
