<script setup lang="ts">
import SignalHealth from './SignalHealth.vue'
import Selection from './Selection.vue'
import ModelDetail from './ModelDetail.vue'
import {ref,computed} from 'vue'
import {root,num,pct,toned,alias,go,pools,models} from '../client'
import {line,area,colors,rise,blue} from '../charts'
const props=defineProps<{report:any,run:string}>()
const g=ref(Object.keys(props.report.evaluation)[0])
const ev=computed(()=>props.report.evaluation[g.value])
const groups=computed(()=>Object.fromEntries(Object.keys(props.report.evaluation).map(k=>[k,pools[k]])))
const names=computed(()=>Object.keys(ev.value.factor_ic))
const labels=computed(()=>Object.fromEntries(names.value.map(k=>[k,k])))
const icRows=computed(()=>Object.entries<any>(ev.value.factor_ic).map(([key,v])=>({label:key,...v})))
const corr=computed(()=>Object.entries<any>(ev.value.correlation).map(([k,v])=>({factor:k,...v})))
const cum=computed(()=>{
 let s=0
 return ev.value.daily.map(d=>d.rank_ic==null?null:s+=d.rank_ic)
})
const dec=computed(()=>Object.keys(ev.value.decay).sort((a,b)=>Number(a)-Number(b)))
const statFormat={n:v=>num(v,0),mean:v=>num(v,4),std:v=>num(v,4),positive:v=>pct(v),ir:v=>num(v,3)}
const statCols={label:'因子',n:'有效天数',mean:'均值',std:'标准差',positive:'正向比例',ir:'均值 / 标准差'}
const ranking=computed(()=>ev.value.latest.map((x,i)=>({rank:i+1,...x})))
</script>
<template>
<div class="stack" v-if="ev">
 <div class="line"><Tabs small :items="groups" v-model="g"/><span class="sub">{{models[report.spec.model]}} · {{report.spec.horizon}} 个交易日预测期 · {{num(ev.rows,0)}} 个观测</span></div>
 <div class="callout caution" v-if="ev.rank_ic.n<20">有效 Rank IC 样本不足 20 个交易日，本次结果仅用于流程核验。</div>
 <div class="metrics">
  <Stat label="IC 均值" :value="num(ev.ic.mean,4)" :tone="toned(ev.ic.mean)" :detail="ev.ic.n+' 个有效交易日'"/>
  <Stat label="Rank IC 均值" :value="num(ev.rank_ic.mean,4)" :tone="toned(ev.rank_ic.mean)" :detail="'正向占比 '+pct(ev.rank_ic.positive)"/>
  <Stat label="Rank ICIR" :value="num(ev.rank_ic.ir,3)" detail="均值 / 标准差 · 未年化"/>
  <Stat label="因子覆盖率" :value="pct(ev.coverage)" :detail="'缺值或无效 '+num(ev.excluded,0)+' 条'"/>
 </div>
 <Panel title="截面相关性" hint="以同日全体合格标的为横截面，未来收益只用于评估，缺失配对不纳入统计。">
  <Plot v-if="ev.daily.length" :option="line(ev.daily.map(r=>r.date),[{name:'IC',data:ev.daily.map(r=>r.ic)},{name:'Rank IC',data:ev.daily.map(r=>r.rank_ic)}],'decimal',true)" :height="260"/>
  <Blank v-else title="没有到期收益配对"/>
  <Grid :rows="icRows" :cols="statCols" :format="statFormat" :tone="{mean:toned}" exportName="单因子统计"/>
 </Panel>
 <div class="rows two">
  <Panel title="分组收益" hint="按信号由低到高分组，组内等权，跨日取平均，未扣交易成本。">
   <Plot v-if="ev.groups.length" :option="line(ev.groups.map(x=>'第 '+x.group+' 组'),[{name:'平均未来收益',type:'bar',data:ev.groups.map(x=>({value:x.return,itemStyle:{color:x.return>0?rise:blue}}))}])" :height="210"/>
   <Blank v-else/>
  </Panel>
  <Panel title="Rank IC 衰减" hint="同一信号在不同预测期上的截面相关性均值">
   <Plot :option="line(dec.map(k=>k+' 日'),[{name:'平均 Rank IC',data:dec.map(k=>ev.decay[k]),showSymbol:true,symbol:'circle'}],'decimal')" :height="210"/>
  </Panel>
 </div>
 <SignalHealth v-if="ev.monitor" :sample="ev.monitor" :settings="report.spec"/>
 <Selection :report="report" :group="g" :run="run"/>
 <Panel title="样本内外 Rank IC" v-if="ev.split"><Grid :rows="[{label:'样本内',...ev.split.in},{label:'样本外',...ev.split.out}]" :cols="statCols" :format="statFormat"/></Panel>
 <ModelDetail :info="ev.model" :study="report.tuning"/>
 <Panel :title="'最近有效日排名 · '+ev.latest_date" hint="展示前 100 名，仅供研究。成交与持仓请看回放明细。">
   <Grid :rows="ranking" :cols="{rank:'排名',symbol:'代码',name:'当前名称',score:'综合得分',...labels}" :format="{name:(_,r)=>alias(r.symbol),score:v=>num(v,6)}" :size="12" selectable @choose="r=>go('market',r.symbol)" exportName="截面排名"/>
 </Panel>
</div>
</template>
