<script setup lang="ts">
import {computed,ref} from 'vue'
import {ArrowLeftRight} from 'lucide-vue-next'
import {owner,num,pct,toned} from '../client'
import {draft,compareList} from '../experiments'
const props=defineProps<{report:any,run:string}>()
const meta=computed(()=>props.report.universe?.fund_distributions)
const gross=computed(()=>props.report.spec.fund_signal==='gross')
const visible=computed(()=>!props.report.mix&&Object.entries<any>(props.report.spec.pools||{}).some(([k,p])=>k!=='stock'&&p.budget>0))
const filter=ref('')
const includeWarm=ref(false)
const rows=computed(()=>(meta.value?.events||[]).filter(e=>(includeWarm.value||!e.warmup)&&e.symbol.includes(filter.value.trim().toUpperCase())))
const columns={trade_date:'计入日',symbol:'代码',ex_date:'除息日',cash_per_unit:'每份现金 (元)',unit_factor:'份额倍数',close:'收盘价',unit_return:'份额复权收益',gross_return:'含息收益',warmup:'样本'}
const format={unit_return:v=>pct(v,4,true),gross_return:v=>pct(v,4,true),warmup:v=>v?'预热':'区间内',cash_per_unit:v=>num(v,6)}
function alternate(){
 const spec=props.report.spec
 const label=gross.value?'份额复权':'含息'
 if(props.report.summary)compareList.value=[...new Set([...compareList.value,props.run])].slice(-7)
 draft({...spec,version:props.report.version,fund_signal:gross.value?'unit':'gross',title:(label+'对照 · '+spec.title).slice(0,80)})
}
</script>
<template>
<div v-if="visible" class="callout" data-testid="fund-basis">
 <div class="line">
  <div class="row">
   <b>ETF 研究价格</b>
   <Tag code="primary">{{gross?'含息 · 税前再投资':'份额复权 · 不含分红'}}</Tag>
   <span class="sub" v-if="meta">区间内 {{meta.count-meta.warmup}} 次分红 · 预热 {{meta.warmup}} 次</span>
  </div>
  <button class="sm" v-if="owner" @click="alternate"><ArrowLeftRight/>另建{{gross?'份额复权':'含息'}}对照草稿</button>
 </div>
 <details v-if="meta" class="mt">
  <summary>核对 ETF 除息收益</summary>
  <p class="sub mt">筛选范围内，按除息后首个有成交的收盘价假设税前再投资。含息收益用于研究信号、收益标签和风险估计。该表包含未持有的 ETF，账户应收只看回放明细中的权益事件。</p>
  <p v-if="meta.pending||meta.anchor_excluded" class="sub mt">窗口内尚无后续成交 {{meta.pending}} 条，首次成交及以前作为基期不追溯 {{meta.anchor_excluded}} 条。两项均包含折算事件。</p>
  <div class="row mt mb">
    <input class="selectShort" v-model="filter" aria-label="查找除息记录" placeholder="输入 ETF 代码">
    <label class="check"><input type="checkbox" v-model="includeWarm">包含预热期</label>
  </div>
  <Grid :rows="rows" :cols="columns" :format="format" :size="6" :tone="{unit_return:toned,gross_return:toned}" exportName="ETF 除息收益" empty="此筛选范围没有可计入的分红"/>
 </details>
</div>
</template>
