<script setup lang="ts">
import {ref,computed,onMounted} from 'vue'
import {root,owner,guard,go,num,pct,dt,benchmarks,save,api,tradingDay,poolName,short,clone,toned} from '../client'
import {preset,draft,linkNote} from '../experiments'
import {Search,Plus,BookOpen,Save,ArrowRight} from 'lucide-vue-next'
import {line} from '../charts'
const list=ref<any>({data:[],brier:null,scored:0}),query=ref(''),type=ref('announcements'),events=ref<any[]>([])
const open=ref(false),busy=ref(false),looking=ref(false),searched=ref(false)
function initial(){
 return {title:'',thesis:'',benchmark:'000300.SH',probability:.5,threshold:0,
   view:{kind:'tilt',pool:'stock',start:'',end:'',expected:0,confidence:.5,note:''},references:[]}
}
const item=ref<any>(initial())
const rating=computed(()=>{
 const series=list.value.data.filter(r=>r.counted&&r.outcome).sort((a,b)=>
   a.outcome.end.localeCompare(b.outcome.end)||a.created.localeCompare(b.created)||a.id.localeCompare(b.id))
 const x=series.map(r=>r.outcome.brier)
 return {t:series.map(r=>r.outcome.end),v:x.map((a,i)=>x.slice(Math.max(i-19,0),i+1).reduce((b,c)=>b+c,0)/Math.min(20,i+1))}
})
const scoreState={scored:'已计分',backfill:'回填不计分',pending:'未到期',missing:'待核验行情',superseded:'同题旧预测'}
const rows=computed(()=>list.value.data.map(r=>({...r,title:r.body.title,range:r.body.view.start+' → '+r.body.view.end,
 benchmark:benchmarks[r.body.benchmark],status:scoreState[r.score_status],
 probability:r.body.probability,threshold:r.body.threshold,result:r.outcome?.return,score:r.counted?r.outcome.brier:null})))
async function load(){list.value=await api('records/view')}
async function discover(){
 searched.value=false;looking.value=true
 try{events.value=await api('news?kind='+type.value+'&term='+encodeURIComponent(query.value));searched.value=true}finally{looking.value=false}
}
function useEvent(r:any){
 item.value.title=r.title.slice(0,80)
 item.value.references=[type.value+' · '+r.day+' · 可见 '+r.available_on+' · '+r.label+' · '+r.id]
 open.value=true
}
async function commit(){
 busy.value=true
 try{
  const v=clone(item.value)
  v.view.note=v.title
  await save('view',v)
  open.value=false;item.value=initial();await load()
 }finally{busy.value=false}
}
function withView(row:any){
 const v=row.body.view
 const s=preset(v.pool==='stock'?'market':'etf')
 s.target_mode=v.kind==='annual_excess'?'posterior':'views'
 s.views=[{...clone(v),reference:row.id,note:(row.body.title+' · '+short(row.id,10)).slice(0,400)}]
 s.benchmark=row.body.benchmark
 s.start=v.start
 s.end=v.end
 s.title='观点对照 · '+row.body.title.slice(0,60)
 draft(s)
}
onMounted(()=>guard(load))
</script>
<template>
<div class="stack">
 <div class="metrics">
  <Stat label="已登记研究观点" :value="list.data.length" detail="显示与统计最近 500 条记录"/>
  <Stat label="已计分的前瞻事件" :value="list.scored" detail="同一事件只取开始日前最后一次登记"/>
  <Stat label="平均 Brier 分数" :value="num(list.brier,4)" detail="预测概率与 0 / 1 结果的均方差，越低越好"/>
 </div>
 <Panel v-if="rating.t.length>1" title="最近 20 次预测滚动得分" hint="按实际观察期末日排序，每个事件只计一次。横轴为观察期末日。"><Plot :height="200" :option="line(rating.t,[{name:'Brier 分数',data:rating.v}],'decimal')"/></Panel>
 <Panel title="公告与事件线索" hint="截至快照生成的上海自然日，含周末快讯。公告按披露、观测、采集与可用日期中最晚的一天显示。仅供研究。">
  <div class="row">
   <select v-model="type" @change="events=[];searched=false"><option value="announcements">公司公告</option><option value="news">市场快讯</option></select>
   <input v-model="query" @keyup.enter="guard(discover)" class="grow" placeholder="请输入关键词，留空查看最近记录">
   <button :disabled="looking" @click="guard(discover)"><Search/>{{looking?'检索中…':'查找'}}</button>
  </div>
  <p class="sub mt" v-if="searched&&!events.length">该研究版本没有匹配的记录，可查看数据中心的覆盖范围。</p>
  <Grid v-if="events.length" class="mt" :size="6" :rows="events" :cols="{day:'原始日期',available_on:'系统可见日',title:'标题',label:'来源或类别',symbol:'关联证券'}">
   <template #actions="{row}"><button :disabled="!owner" class="link" @click="useEvent(row)">记录观点</button></template>
  </Grid>
 </Panel>
 <Panel title="预测与验证" hint="事件定义为基准在观察期首个收盘至最后一个收盘的收益率严格高于阈值。到期后自动核算。">
  <template #tools><button class="primary" @click="open=!open" :disabled="!owner"><Plus/>{{open?'收起':'登记观点'}}</button></template>
  <div v-if="open" class="stack mb">
   <label>观点标题<input maxlength="80" v-model="item.title"></label>
   <label>事件背景、预期影响与反例<textarea v-model="item.thesis" rows="3"></textarea></label>
   <div class="fields">
     <label>观测基准<select v-model="item.benchmark"><option v-for="(n,k) in benchmarks" :value="k">{{n}}</option></select></label>
     <label>收益阈值 (%)<input type="number" :value="item.threshold*100" @change="e=>item.threshold=+(e.target as HTMLInputElement).value/100"></label>
     <label>超过阈值的概率 (%)<input type="number" :value="item.probability*100" @change="e=>item.probability=+(e.target as HTMLInputElement).value/100" min="0" max="100"></label>
     <label>起始日<input type="date" v-model="item.view.start"></label>
     <label>截止日<input type="date" v-model="item.view.end"></label>
   </div>
   <div class="fields">
     <label>涉及的池<select v-model="item.view.pool"><option v-for="(n,k) in root.dict.pools" :value="k">{{n}}</option></select></label>
     <label>观点单位<select v-model="item.view.kind"><option value="tilt">相对预算调整</option><option value="annual_excess">年化预期超额收益</option></select></label>
     <label>{{item.view.kind==='annual_excess'?'年化预期超额收益':'相对调整幅度'}} (%)<input type="number" :value="item.view.expected*100" @change="e=>item.view.expected=+(e.target as HTMLInputElement).value/100" min="-100" max="100"></label>
     <label>调整置信度 (%)<input type="number" :value="item.view.confidence*100" @change="e=>item.view.confidence=+(e.target as HTMLInputElement).value/100" min="0" max="100"></label>
   </div>
   <p class="sub">{{item.references.join('、')}} 预测概率用于评分，调整置信度用于观点实验。只观察时请将置信度设为 0。年化超额收益为 0 仍表示明确的收益预期。</p>
   <div class="tool"><button class="primary" :disabled="busy||!item.title||!item.thesis" @click="guard(commit)"><Save/>登记并锁定</button></div>
   <hr>
  </div>
  <p class="sub mb" v-if="list.as_of">截至 {{list.as_of}}，按当前研究版本复核。基准、实际首末交易日和阈值相同视为同题。回填仅作情景分析，未采纳的前瞻预测仍可计分。</p>
  <Grid :rows="rows" :cols="{title:'决策假设',created:'登记于',prospective:'登记时点',benchmark:'观测基准',range:'观察区间',probability:'预测概率',threshold:'阈值',result:'实际收益',status:'评分状态',score:'Brier'}" :format="{created:v=>dt(v,true),prospective:v=>v?'前瞻':'回填',probability:v=>pct(v),threshold:v=>pct(v),result:v=>pct(v),score:v=>num(v,4)}" :tone="{result:toned}">
   <template #actions="{row}"><button class="link" :disabled="!row.outcome" @click="withView(row)">对照研究</button><button class="link" @click="linkNote(row.id,row.title,'view')">复盘</button></template>
  </Grid>
  <p class="sub mt">两端收盘价齐备后，可按原观察区间和基准创建对照实验。回测基准从首日前收起算，预测从首日收盘起算，二者不能直接比较。未到期观点可在新建实验中选择。</p>
  <details v-for="r in rows.slice(0,15)"><summary>{{r.title}} · {{short(r.id)}}</summary><p>{{r.body.thesis}}</p><p class="sub mt">{{benchmarks[r.body.benchmark]}} · {{poolName(r.body.view.pool)}} · {{r.body.view.kind==='annual_excess'?'年化超额':'调整预算'}} {{pct(r.body.view.expected)}} · 置信度 {{pct(r.body.view.confidence)}}</p><p class="sub">{{r.body.references.join(' / ')}}</p></details>
 </Panel>
</div>
</template>
