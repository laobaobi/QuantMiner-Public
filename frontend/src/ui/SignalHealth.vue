<script setup lang="ts">
import {computed,ref} from 'vue'
import {num,pct} from '../client'
const props=defineProps<{sample:any,settings:any}>()
const size=ref('20')
const statuses={normal:'正常',watch:'关注',warning:'预警',review:'待复核',short:'样本不足',unsigned:'只看原值'}
const phases={normal:'ok',watch:'review',warning:'review',review:'failed',short:'',unsigned:''}
const period=computed(()=>props.settings.period==='sessions'?'每 '+props.settings.rebalance+' 个交易日':({week:'每周首个交易日',month:'每月首个交易日',quarter:'每季首个交易日'})[props.settings.period])
const target=computed(()=>props.sample.rows.map(r=>({
 name:r.name==='__score__'?'综合得分':r.name,direction:r.direction===1?'正向':r.direction===-1?'反向':'无预设',
 state:r.state,date:r.latest,exit:r.diagnosed_on,previous:r.previous.mean,
 count:r.windows[size.value].n+' / '+r.windows[size.value].expected,...r.windows[size.value]
})))
</script>
<template>
 <Panel title="按调仓日复核" :hint="period+' · 到期 '+sample.matured+' 次 · 未到期 '+sample.pending+' 次 · 观察截至 '+sample.through">
  <template #tools><Tabs small v-model="size" :items="{'20':'近 20 期','60':'近 60 期','120':'近 120 期'}"/></template>
  <Grid :rows="target" :cols="{name:'指标',direction:'方向',count:'有效 / 到期',mean:'Rank IC 均值',ir:'ICIR',positive:'正值比例',date:'末次有效信号',exit:'对应收益到期',state:'近 20 期提醒'}"
   :format="{mean:v=>num(v,4),ir:v=>num(v,3),positive:v=>pct(v)}" exportName="调仓日复核">
   <template #state="{value}"><Tag :code="phases[value]">{{statuses[value]}}</Tag></template>
  </Grid>
  <details class="sub mt"><summary>样本和提醒如何计算</summary>
   <p>仅统计调仓日的信号。等待满 {{settings.horizon}} 个交易日后，用对应的收盘收益评价。不能形成有效截面的日期保留在分母中。重叠的收益区间可能相关。</p>
   <p>手工权重为负时翻转因子方向。动态配权和机器学习的输入没有固定方向，只报告原始值。综合得分按分数越高越优的方向检验。</p>
   <p>提醒始终看最近 20 个已到期信号日，未满 20 期或有效期数少于 16 时只标记样本不足。均值非正提示预警，连续两个不重叠窗口均非正提示复核。均值为正但低于前一窗口的一半提示关注。比较窗口也至少需要 16 个有效点。这是本次实验的描述性检查，不会改变权重或停用策略。</p>
  </details>
 </Panel>
</template>
<style scoped>summary{cursor:pointer}p{line-height:1.75;margin:8px 0}</style>
