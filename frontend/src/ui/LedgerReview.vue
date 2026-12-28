<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {api,go,short} from '../client'

type Issue={date:string,code:string,reason:string,leg?:string}
const props=defineProps<{
  issues:Issue[],run?:string,version?:string,account?:any,statements?:any[],shadow?:boolean
}>()
const groups:Record<string,string>={
 event:'权益缺口',factor:'复权因子缺失',close:'缺少收盘价',delist:'退市待清算',
 ex_rights:'除权参考价',other:'其他待核',suspension:'停牌无报价'
}
const chosen=ref(''),code=ref(''),year=ref(''),group=ref('all')
const proof=ref<any>(),busy=ref(false),error=ref('')
const receipt=computed(()=>new Map(props.statements?.map(x=>[x.trade_day,x.version])||[]))
const partitions=computed(()=>{
 const byVersion=new Map<string,Issue[]>()
 for(const row of props.issues){
   const key=(props.run?props.version:receipt.value.get(row.date))||''
   if(!byVersion.has(key))byVersion.set(key,[])
   byVersion.get(key)!.push(row)
 }
 return byVersion
})
const version=computed(()=>partitions.value.has(chosen.value)?chosen.value:[...partitions.value.keys()].at(-1)||'')
const active=computed(()=>partitions.value.get(version.value)||[])
const years=computed(()=>[...new Set(active.value.map(x=>x.date.slice(0,4)))].sort())
const url=computed(()=>{
 if(!version.value)return ''
 if(props.run)return 'research/valuation?id='+encodeURIComponent(props.run)
 const a=props.account
 if(!a)return ''
 return 'research/paper-valuation?'+new URLSearchParams({id:a.id,revision:String(a.revision),version:version.value,shadow:String(!!props.shadow)})
})
const retry=ref(0)
watch([url,retry],async([path],_,cleanup)=>{
 let closed=false
 cleanup(()=>{closed=true})
 proof.value=undefined;group.value='all';code.value='';year.value='';busy.value=false;error.value=''
 if(!path){error.value='未找到对应的日结版本，保留原始提示。';return}
 busy.value=true
 try{
   const res=await api(path as string)
   if(closed)return
   if(res.version!==version.value||res.labels.length!==active.value.length||
      (props.account&&res.revision!==props.account.revision))throw Error('核对期间账本发生变化，请刷新。')
   proof.value=res
   group.value=res.unresolved&&res.groups.suspension?
      Object.keys(res.groups).length>2?'pending':Object.keys(res.groups).find(k=>k!=='suspension')||'all':'all'
 }catch(e:any){if(!closed)error.value=e.message}
 finally{if(!closed)busy.value=false}
},{immediate:true})
const buttons=computed(()=>{
 const p=proof.value
 if(!p)return {}
 const items:Record<string,string>={all:'全部 '+p.total}
 if(p.unresolved&&p.groups.suspension&&Object.keys(p.groups).length>2)items.pending='待核 '+p.unresolved
 for(const [k,label] of Object.entries(groups)){
   const x=p.groups[k]
   if(x)items[k]=label+' '+x.count+' 条 · '+x.symbols+' 只'
 }
 return items
})
const rows=computed(()=>{
 const filter=code.value.trim().toUpperCase()
 return active.value.flatMap((r,i)=>{
   const k=proof.value?.labels[i]
   if(group.value==='pending'?k==='suspension':group.value!=='all'&&group.value!==k)return []
   if(!r.date.startsWith(year.value)||!r.code.includes(filter))return []
   return [{...r,category:groups[k]||'原始记录'}]
 })
})
const cols=computed(()=>{
 const base:Record<string,string>={date:'发生日',code:'证券',category:'核对结果',reason:'原始估值说明'}
 if(active.value.some(x=>x.leg))base.leg='子策略任务编号'
 return base
})
</script>
<template>
<Panel :title="shadow?'无观点账本核对':'持仓估值与权益核对'"
 :hint="'记录 '+issues.length+' 条 · 仅解释异常来源，保留原账本与所有提示。核清前请谨慎解释收益。'">
 <template #tools>
  <select v-if="partitions.size>1" aria-label="按日结数据版本核对" :value="version" @change="chosen=($event.target as HTMLSelectElement).value">
    <option v-for="[k,values] in partitions" :value="k">{{k?short(k,10):'无日结凭证'}} · {{values.length}} 条</option>
  </select>
  <small v-else>研究版 {{short(version)}}</small>
 </template>
 <p v-if="busy" class="sub mb">正在对照该版交易状态与日线…</p>
 <p v-if="error" class="callout caution mb">{{error}} <button v-if="url" class="sm" @click="retry++">重新核对</button></p>
 <div v-if="proof" class="mb">
  <p class="sub mb">本版涉及 {{proof.symbols}} 只证券，仍需核对 {{proof.unresolved}} 条。
   <span v-if="proof.groups.suspension">仅把明确停牌、不可交易且缺当日日线的记录归为停牌无报价。沿用估值不代表能按该价成交。</span>
   <span v-if="proof.groups.event">权益缺口表示复权系数变化超过 5 个基点，但账本未找到相应事件，须核对除权日期和每股权益。</span>
  </p>
  <div class="filters">
   <button v-for="(label,k) in buttons" :class="['sm',{primary:group===k}]" :aria-pressed="group===k" @click="group=String(k)">{{label}}</button>
  </div>
 </div>
 <div class="row wrap mb">
   <input v-model="code" aria-label="按证券代码筛选提示" placeholder="筛选证券代码" maxlength="10" class="issue-code">
   <select v-if="years.length>1" v-model="year" aria-label="按提示年份筛选">
    <option value="">全部年份</option><option v-for="y in years">{{y}}</option>
   </select>
   <small>显示 {{rows.length}} 条</small>
 </div>
 <Grid :rows="rows" :cols="cols" :size="6" empty="筛选范围内没有提示" exportName="估值核对"
       selectable @choose="r=>go('market',r.code)"/>
 <small>选择一行可查看该证券当前研究版行情。原实验的核对仍使用上面标注的版本。</small>
</Panel>
</template>
<style scoped>
.filters{display:flex;gap:6px;flex-wrap:wrap}
.filters button{height:auto;white-space:normal;padding:.38rem .65rem}
.issue-code{max-width:155px}
</style>
