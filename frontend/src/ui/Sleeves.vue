<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {num,pct,short,toned,alias} from '../client'
import {line} from '../charts'
const props=defineProps<{journal:any[],strategies:any}>()
const date=ref('')
watch(()=>props.journal.at(-1)?.day,d=>date.value=d||'',{immediate:true})
const name=(key:string)=>(props.strategies?.[key]?.title||'策略')+' · '+short(key,5)
const row=computed(()=>props.journal.find(d=>d.day===date.value)||props.journal.at(-1))
const trend=computed(()=>line(props.journal.map(d=>d.day),Object.keys(props.strategies||{}).map(key=>({
 name:name(key),data:props.journal.map(v=>v.balances.find(b=>b.leg===key)?.cumulative)
})),'money'))
const events=computed(()=>row.value?.events.flatMap(e=>e.allocations.map(a=>({...a,price:e.price,code:e.code,kind:e.kind})))||[])
const crosses=computed(()=>props.journal.reduce((n,d)=>n+d.events.filter(x=>x.kind==='internal').length,0))
</script>
<template>
 <Panel title="策略分账" :hint="'按实际模拟成交分摊，内部抵消 '+crosses+' 次。内部划转按信号日收盘价，不计市场成交及费用。'">
  <template #tools><select aria-label="分账日期" class="selectShort" v-model="date"><option v-for="x in journal.slice().reverse()" :value="x.day">{{x.day}}</option></select></template>
  <Plot v-if="journal.length>1" :height="239" :option="trend"/>
  <Grid v-if="row" :rows="row.balances" :cols="{leg:'策略',budget:'预算',equity:'权益',cash:'分配现金',receivable:'应收股息',pnl:'当日 PnL',cumulative:'累计 PnL',fees:'累计费用',drawdown:'回撤'}"
    :format="{leg:name,budget:v=>pct(v),equity:v=>num(v),cash:v=>num(v),receivable:v=>num(v),pnl:v=>num(v),cumulative:v=>num(v),fees:v=>num(v),drawdown:v=>pct(v)}"
    :tone="{pnl:toned,cumulative:toned,drawdown:toned}"/>
  <p class="sub mt">共享资金允许策略占用其他策略的闲置现金，分配现金可为负。组合层禁止透支。</p>
  <details class="mt"><summary>当天划转与成交分配 · {{events.length}} 条</summary>
   <Grid :rows="events" :cols="{kind:'类型',leg:'策略',code:'证券',qty:'股数或份额',price:'价格',fees:'分摊费用'}"
    :format="{leg:name,kind:v=>v==='internal'?'内部划转':'模拟成交',code:c=>c+' · '+alias(c),qty:v=>num(v,0),price:v=>num(v,3),fees:v=>num(v,4)}" empty="当日无成交或划转"/>
  </details>
 </Panel>
</template>
