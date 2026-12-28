<script setup lang="ts">
import {executions,costNames} from '../experiments'
const props=defineProps<{value:any}>()
function add(){
 props.value.rates??=[]
 const {commission_bps,min_commission,sell_tax_bps,transfer_bps}=props.value
 props.value.rates.push({start:"",commission_bps,min_commission,sell_tax_bps,transfer_bps})
}
</script>
<template>
<div class="fields">
 <label>撮合假设<select v-model="value.execution"><option v-for="(x,k) in executions" :value="k">{{x}}</option></select></label>
 <label>成交量参与率 (%)<input type="number" step="0.1" min="0.01" max="100" :value="+(100*value.participation).toFixed(6)" @change="e=>value.participation=+(e.target as HTMLInputElement).value/100"></label>
 <label v-for="(label,k) in costNames">{{label}}<input type="number" step="0.1" min="0" v-model.number="value[k]"></label>
 <label v-if="value.execution==='limit'">限价偏移 (bp)<input type="number" v-model.number="value.limit_bps"></label>
 <template v-if="['twap','window_vwap'].includes(value.execution)">
  <label>窗口起始<input type="time" step="300" v-model="value.window_from"></label>
  <label>窗口结束<input type="time" step="300" v-model="value.window_to"></label>
 </template>
</div>
<p class="sub mt">1 bp = 0.01%。以上参数用于模拟，按单边成交计算。开盘按信号日成交量控制上限，窗口价格使用次日 5 分钟行情，时间指每根柱的结束时点。</p>
<details class="mt">
 <summary>按成交日期调整费率 · {{value.rates?.length||0}} 项</summary>
 <p class="sub mt">默认使用上方费率。新增记录自所填日期起生效，选用的历史规则请自行核对。</p>
 <div class="mt" v-for="(row,i) in value.rates" :key="i">
  <div class="fields"><label>生效日<input type="date" v-model="row.start"></label>
   <label v-for="k in ['commission_bps','min_commission','sell_tax_bps','transfer_bps']">{{costNames[k]}}<input type="number" v-model.number="row[k]" min="0" step="0.1"></label>
  </div>
  <button class="link mt" @click="value.rates.splice(i,1)">移除该日期</button>
 </div>
 <button class="mt" @click="add">添加费率调整</button>
</details>
</template>
