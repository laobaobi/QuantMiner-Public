<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {num,pct,signed,poolName} from '../client'
const props=defineProps<{results:any[]}>()
const chosen=ref(1)
const mode=ref('all')
watch(()=>props.results,()=>{chosen.value=1;mode.value='all'})
const methods={unit:'份额复权',gross:'含息',mixed:'混合'}
const source=computed(()=>props.results[chosen.value])
const delta=computed(()=>source.value?.target_diff)
const shown=computed(()=>delta.value?.items.filter(r=>{
 if(mode.value==='names')return r.added_count||r.removed_count
 if(mode.value==='alloc')return !r.added_count&&!r.removed_count
 return true
})||[])
const columns={day:'决策日',pools:'涉及分池',removed:'基线独有',added:'对照独有',distance:'目标差异',max_code:'最大权重差标的',before:'基线权重',after:'对照权重',cash_change:'现金差异',left_signal:'基线',right_signal:'对照'}
const signal=v=>v?'当日目标':'沿用前值'
const format={pools:v=>v?v.split(', ').map(poolName).join('、'):'—',distance:v=>pct(v,2),before:v=>pct(v,2),after:v=>pct(v,2),
 cash_change:v=>pct(Math.abs(v)<1e-12?0:v,2,true),left_signal:signal,right_signal:signal}
</script>
<template>
<Panel title="选券与配权差异" v-if="delta" hint="按任一实验生成目标的日期对齐。无新信号时沿用上一次目标，首个信号前按全现金计。表内是目标差异，实际成交与费用见各自账本。">
 <template #tools>
  <select v-model.number="chosen" class="pair-select" aria-label="目标对照实验"><option v-for="(r,i) in results.slice(1)" :value="i+1">对照 {{i+1}} · {{r.title}}</option></select>
 </template>
 <div class="line mb">
  <span class="sub">基线　{{results[0].title}} <b v-if="results[0].basis">· {{methods[results[0].basis]}}</b></span>
  <span class="sub">对照　{{source.title}} <b v-if="source.basis">· {{methods[source.basis]}}</b></span>
 </div>
 <div class="metrics compact mb" data-testid="selection-delta">
  <Stat label="决策日期并集" :value="num(delta.days,0)" unit="天"/>
  <Stat label="标的不同" :value="num(delta.names_changed,0)" unit="天"/>
  <Stat label="只改变配权" :value="num(delta.weights_only,0)" unit="天"/>
  <Stat label="交易成本差" :value="source.extra_cost==null?'本金不同':signed(source.extra_cost)" :unit="source.extra_cost==null?'':'元'" :detail="'占初始本金差 '+signed(source.cost_rate_change*100,4)+' 个百分点'"/>
 </div>
 <Tabs small v-model="mode" :items="{all:'全部差异',names:'标的不同',alloc:'只改变配权'}"/>
 <Grid :rows="shown" :cols="columns" :size="7" :format="format" exportName="选券与配权差异" empty="此条件下目标一致"/>
 <p class="sub mt">目标差异等于每只证券和现金的权重绝对差之和除以二。成本差为对照减基线，含模拟费用和滑点。目标名单较长时每侧只列前十只。</p>
</Panel>
</template>
<style scoped>
.pair-select{max-width:min(23rem,68vw)}
</style>
