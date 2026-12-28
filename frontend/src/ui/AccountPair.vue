<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {api,num,pct,money,short,root,toned} from '../client'
import {line} from '../charts'
import {pairedHistory} from '../pairedHistory'
import LedgerReview from './LedgerReview.vue'
const props=defineProps<{current:any,statements:any[]}>()
const key=ref(''),loading=ref(false),remote=ref<any>(),message=ref('')
const candidates=computed(()=>root.accounts.filter(a=>a.id!==props.current.id))
const hasBase=computed(()=>!!props.current.book.shadow)
const version=computed(()=>candidates.value.find(a=>a.id===key.value)?.revision)
watch(()=>props.current.id,()=>{key.value=hasBase.value?'base':candidates.value[0]?.id||''},{immediate:true})
watch([key,version],async ([id],_,cleanup)=>{
 let closed=false
 cleanup(()=>{closed=true})
 loading.value=false
 remote.value=undefined
 message.value=''
 if(!id||id==='base')return
 loading.value=true
 try{
   const response=await api('paper/'+id)
   if(!closed&&response.account.id===id)remote.value=response
 }catch(e:any){if(!closed)message.value=e.message}
 finally{if(!closed)loading.value=false}
},{immediate:true})
function marks(rows:any[],base=false){
 return rows.map(x=>({...((base?x.journal.shadow:x.journal)?.day||{}),version:x.version}))
}
const result=computed(()=>{
 const left=marks(props.statements)
 const right=key.value==='base'?marks(props.statements,true):marks(remote.value?.statements||[])
 return pairedHistory(left,right)
})
const rows=computed(()=>{
 const a=result.value.left,b=result.value.right
 if(!a||!b)return []
 const fields=[
   ['start','起点权益'],['end','期末权益'],['pnl','期间净盈亏'],['net','期间净收益率'],
   ['dd','最大回撤'],['exposure','期末证券仓位'],['cost','佣金、税费与滑点']
 ]
 return fields.map(([field,metric])=>{
   const rate=['exposure','net','dd'].includes(field), format=rate?pct:money
   const difference=a[field]-b[field]
   return {metric,left:format(a[field]),right:format(b[field]),difference:rate?num(100*difference)+' 个百分点':money(difference)}
 })
})
</script>
<template>
 <Panel :title="key==='base'?'个人观点的模拟贡献':'双账户对照'" hint="采用首个共同收盘作为起点，计算到最后一个共同收盘。费用从次日开始合计，已扣入净盈亏。">
  <template #tools>
   <select v-model="key" aria-label="比较对象" class="selectShort">
    <option v-if="hasBase" value="base">同一账户 · 移除观点</option>
    <option v-for="a in candidates" :key="a.id" :value="a.id">{{a.name}} · {{short(a.id,6)}}</option>
   </select>
  </template>
  <Blank v-if="loading" title="正在读取对照账本"/>
  <Blank v-else-if="message" title="读取失败" :detail="message"/>
  <Blank v-else-if="!key" title="请先建立另一份模拟账户"/>
  <Blank v-else-if="result.error" :title="result.error"/>
  <template v-else-if="result.left&&result.right">
   <div class="row wrap mb"><Tag>{{result.from}} 至 {{result.to}}</Tag>
    <small>{{result.dates.length}} 个收盘日 · 差值按当前减对照</small>
   </div>
   <p v-if="key==='base'" class="sub mb">同一组行情、因子、初始资金、费用和账户操作，仅移除观点。预算和风控根据各自持仓重算。历史回填不能验证事前判断。</p>
   <p v-else class="sub mb">当前为 {{current.name}}，对照为 {{remote?.account.name}}。策略、资金和起点可能不同，差值不能解释为观点贡献。</p>
   <p v-if="result.disjoint" class="callout caution mb">{{result.disjoint}} 日读取了不同的数据版本，比较受数据修订影响。</p>
   <LedgerReview v-if="key==='base'&&current.book.shadow.exceptions?.length" :account="current" :statements="statements" :issues="current.book.shadow.exceptions" shadow/>
   <p v-else-if="key!=='base'&&remote?.account.book.exceptions?.length" class="callout caution mb">对照账户含估值提示。请打开对应账户核对后再解释收益差。</p>
   <div class="metrics compact">
    <Stat label="当前期间收益率" :value="pct(result.left.net)" :tone="toned(result.left.net)"/>
    <Stat label="对照期间收益率" :value="pct(result.right.net)" :tone="toned(result.right.net)"/>
    <Stat label="净收益率差" :value="num((result.left.net-result.right.net)*100)+' 个百分点'"/>
    <Stat label="净盈亏差" :value="money(result.left.pnl-result.right.pnl)"/>
   </div>
   <Plot :option="line(result.dates,[{name:'当前',data:result.left.line},{name:'对照',data:result.right.line}],'%',true)" :height="245"/>
   <Grid :rows="rows" :cols="{metric:'指标',left:'当前',right:'对照',difference:'差值'}"/>
  </template>
 </Panel>
</template>
