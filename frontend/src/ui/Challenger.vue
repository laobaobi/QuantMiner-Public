<script setup lang="ts">
import {computed,ref,watch,onMounted} from 'vue'
import {ArrowRight,GitCompareArrows,Save} from 'lucide-vue-next'
import {api,complete,owner,guard,models,save,short,num,pct,dt,poolName,fetchResult,selectResult} from '../client'
import {draft} from '../experiments'
import ModelBoard from './ModelBoard.vue'
import {area,colors} from '../charts'
const experiments=computed(()=>complete.value.filter(j=>j.kind==='backtest'&&j.summary?.model&&j.summary.model!=='rank'))
const baseline=ref(''),candidate=ref(''),result=ref<any>(),busy=ref(false),notes=ref<any[]>([])
const running=computed(()=>experiments.value.find(j=>j.id===baseline.value))
const candidates=computed(()=>experiments.value.filter(j=>j.id!==baseline.value&&j.summary.code===running.value?.summary.code&&j.summary.version===running.value?.summary.version))
const decision=ref('observe'),findings=ref(''),answer=ref('')
const choices={observe:'继续观察',keep:'保留候选供复核',revise:'修改后复验',reject:'不采用候选'}
const describe=(row:any)=>[row.title,models[row.summary.model]||row.summary.model,short(row.id,6)].join(' · ')
const rows=computed(()=>result.value?.roles.map((r,i)=>({role:i===0?'基线':'候选',model:models[r.model]||r.model,refit:r.refit_days,...r.summary}))||[])
const format={return:v=>pct(v),excess:v=>pct(v),avg_turnover:v=>pct(v),max_drawdown:v=>pct(v),cost:v=>num(v,2),sharpe:v=>num(v,2),refit:v=>v||'固定'}
const curves=computed(()=>{
 const x=result.value.series,days=x.map(r=>r.date)
 return [{name:'累计净收益率差 · 候选减基线',option:area(days,x.map(r=>r.gap),'收益率差','%',colors[0],true)},
         {name:'目标配置差异',option:area(days,x.map(r=>r.target),'目标配置差异','%',colors[1],true)}]
})
async function loadReviews(){
 notes.value=(await api('records/review')).filter(r=>r.body.title.startsWith('候选复核 · ')&&r.body.related?.length)
}
async function compare(){
 busy.value=true
 const key=baseline.value+'-'+candidate.value
 try{
  const response=await api('research/challenger?baseline='+baseline.value+'&candidate='+candidate.value)
  if(key===baseline.value+'-'+candidate.value)result.value=response
 }finally{busy.value=false}
}
async function newCandidate(){
 const chosen=baseline.value
 const report=await fetchResult(chosen)
 if(chosen!==baseline.value)return
 const spec={...report.spec,
  title:('候选 · '+report.spec.title).slice(0,75),tuning:null,
  model:report.spec.model==='ridge'?'trees':'ridge'}
 draft(spec)
}
async function remember(){
 const r=result.value
 const hypothesis='仅改变模型设置。基线 '+r.baseline+'，候选 '+r.candidate+'，数据版 '+r.version+'，代码版 '+r.code
 await save('review',{experiment:r.candidate,related:[r.baseline],decision:decision.value,
  title:('候选复核 · '+r.roles[1].title).slice(0,72),hypothesis,findings:findings.value.trim()})
 answer.value='已写入候选实验复盘，模拟账户未改动。'
 findings.value=''
 await loadReviews()
}
watch(baseline,()=>{candidate.value=''})
watch([baseline,candidate],()=>{result.value=undefined;answer.value='';findings.value='';decision.value='observe'})
onMounted(()=>guard(loadReviews))
</script>
<template>
<Panel title="候选模型对照" hint="在同一数据版和代码版下固定因子、样本外窗口、资金和交易规则。只评估差异，任何复核结论都不会切换策略。">
 <div v-if="experiments.length">
  <div class="rows two">
   <label>基线模型回测<select v-model="baseline" aria-label="基线模型回测"><option value="">选择基线</option><option v-for="j in experiments" :value="j.id">{{describe(j)}}</option></select></label>
   <label>候选模型回测<select v-model="candidate" aria-label="候选模型回测" :disabled="!baseline"><option value="">选择同版候选</option><option v-for="j in candidates" :value="j.id">{{describe(j)}}</option></select></label>
  </div>
  <div class="footline mt">
   <span>旧版实验请先按当前代码重跑。基线与候选都可以手动归档。</span>
   <div class="tool">
    <button v-if="owner" :disabled="!baseline" @click="guard(newCandidate)">复制为候选实验 <ArrowRight/></button>
    <button class="primary" :disabled="busy||!candidate" @click="guard(compare)"><GitCompareArrows/>配对复核</button>
   </div>
  </div>
 </div>
 <Blank v-else title="暂无已完成的模型回测" detail="先在下方选择一个机器学习模型，完成一份含独立验证期的回测。"/>
 <div class="stack mt" v-if="result">
  <div class="row wrap"><Tag>验证截止 {{result.validation_end}}</Tag><Tag>共同调仓 {{result.rebalance}} 次</Tag><Tag>已到期 {{result.matured}} 次</Tag><Tag>待评价 {{result.pending}} 次</Tag><Tag>仅一侧调仓 {{result.mismatched_dates}} 次</Tag><Tag>数据版 {{short(result.version)}}</Tag></div>
  <Grid :rows="rows" :cols="{role:'角色',model:'算法',refit:'重训间隔',return:'净收益率',excess:'超额',max_drawdown:'最大回撤',avg_turnover:'日均换手',cost:'总成本',sharpe:'夏普'}" :format="format"/>
  <p class="sub">Rank IC 只比较相同调仓日、预测满 {{result.horizon}} 个交易日且两侧均有评价的信号。{{result.latest_mature?'最近到期信号 '+result.latest_mature+'，收益截止 '+result.latest_exit+'。':'尚无到期信号。'}}漂移提醒次数按基线 / 候选排列，缺少记录显示为 —。</p>
  <Grid :rows="result.paired" :cols="{pool:'资产池',common:'共同有效期',unpaired:'仅单侧有效',base:'基线 Rank IC',candidate:'候选 Rank IC',gap:'均值差',improved:'候选更高比例',unavailable:'两侧都缺',alerts:'特征漂移',score_alerts:'预测漂移'}" :format="{pool:poolName,base:v=>num(v,4),candidate:v=>num(v,4),gap:v=>num(v,4),improved:v=>pct(v),alerts:v=>v.join(' / '),score_alerts:v=>v.map(x=>x??'—').join(' / ')}"/>
  <div v-if="result.paired.some(r=>r.attention)" class="callout caution">至少一个池的共同有效调仓日不足 {{result.board.minimum}} 个，暂不据此判断优劣。</div>
  <div class="rows two"><div v-for="chart in curves" :key="chart.name" class="gapPlot"><span class="sub">{{chart.name}}</span><Plot :option="chart.option" :height="240"/></div></div>
  <p class="sub">目标配置差异为两组证券和现金目标权重绝对差之和的一半，非调仓日沿用最近目标。该指标只描述计划，实际成交看账户明细。这里比较历史样本外区间。若反复据此选模型，应另留未来观察期。</p>
  <details><summary>检查模型参数和结果摘要</summary>
   <div class="rows two mt"><div v-for="(m,i) in result.roles">
    <button class="link" @click="selectResult(i===0?baseline:candidate)">{{m.title}} <ArrowRight/></button><pre>{{JSON.stringify(m.params,null,2)}}</pre>
    <small>结果摘要 {{short(m.fingerprint,16)}}</small>
   </div></div>
  </details>
  <ModelBoard :pair="result" @refresh="guard(compare)"/>
  <template v-if="owner">
   <label>复核意见<textarea v-model.trim="findings" rows="2" maxlength="5000" placeholder="记录证据、限制与继续观察的理由"></textarea></label>
   <div class="tool"><span class="sub">{{answer}}</span><select v-model="decision" class="selectShort"><option v-for="(v,k) in choices" :value="k">{{v}}</option></select>
     <button :disabled="!findings" @click="guard(remember)"><Save/>保存复核</button>
   </div>
  </template>
 </div>
 <details v-if="notes.length" class="mt"><summary>过往复核 · {{notes.length}}</summary>
  <Grid :rows="notes.map(r=>({...r.body,updated:r.updated}))" :cols="{title:'候选',updated:'记录时间',decision:'结论',findings:'依据'}" :format="{updated:v=>dt(v,true),decision:v=>choices[v]}" :size="6" selectable @choose="r=>selectResult(r.experiment)"/>
 </details>
</Panel>
</template>
<style scoped>.gapPlot{min-width:0}summary{cursor:pointer}label,select{min-width:0;width:100%}.tool select{width:auto;max-width:100%}</style>
