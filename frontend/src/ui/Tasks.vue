<script setup lang="ts">
import {computed,ref} from 'vue'
import {X,ChevronLeft,RefreshCcw,Archive,ExternalLink} from 'lucide-vue-next'
import {root,active,owner,guard,inspect,refresh,act,selectedJob as job,kinds,titleOf,short,dt,go,say,selectResult,api} from '../client'
const mode=ref('all'),busy=ref(false)
const rows=computed(()=>mode.value==='all'?root.jobs:mode.value==='active'?active.value:root.jobs.filter(x=>x.state==='failed'))
const experiment=computed(()=>['backtest','evaluate','portfolio'].includes(job.value?.kind))
async function action(type:string){
 if(type==='cancel'&&!confirm('在下个安全步骤取消此任务？'))return
 busy.value=true
 try{
  const id=job.value.id
  await act(id,type)
  if(type==='archive'){say('代码、结果与输入数据已核验，转入长期归档');await inspect(id)}
 }finally{busy.value=false}
}
function jump(){
 const j=job.value
 root.drawer=false
 if(experiment.value)selectResult(j.id)
 else if(j.kind==='document')go('library',j.summary.paper)
 else if(j.kind.startsWith('paper'))go('account',j.summary.account)
 else go('data','pipeline')
}
</script>
<template>
<div class="veil" @click.self="root.drawer=false">
 <aside class="drawer stack">
  <div class="line header">
    <div class="row"><button class="icon" v-if="job" @click="root.detail=null"><ChevronLeft/></button><h2>{{job?'任务详情':'任务中心'}}</h2></div>
    <div class="row"><button class="icon" title="刷新" @click="guard(()=>refresh(true))"><RefreshCcw/></button><button class="icon" title="关闭任务中心" @click="root.drawer=false"><X/></button></div>
  </div>
  <template v-if="job">
   <Panel :title="titleOf(job)" :hint="kinds[job.kind]+' · P'+job.priority+' · '+short(job.id,12)">
    <template #tools><Tag :code="job.state"/></template>
    <div class="line mb"><span>{{job.stage}}</span><b>{{job.progress}}%</b></div>
    <div class="progress"><i :class="{good:job.state==='succeeded'}" :style="{width:job.progress+'%'}"/></div>
    <div class="footline"><span>提交 {{dt(job.created,true)}}</span><span v-if="job.finished">结束 {{dt(job.finished,true)}}</span></div>
    <p v-if="job.error" class="callout caution mt">{{job.error}}</p>
    <div class="row wrap mt">
     <button v-if="job.state==='succeeded'" class="primary" @click="jump"><ExternalLink/>{{experiment?'查看报告':'查看结果'}}</button>
     <button v-if="owner&&['running','queued'].includes(job.state)" :disabled="busy||job.cancel_requested" @click="guard(()=>action('cancel'))">{{job.cancel_requested?'正在取消':'取消任务'}}</button>
     <button v-if="owner&&experiment&&job.state==='succeeded'" :disabled="busy||job.archived" @click="guard(()=>action('archive'))"><Archive/>{{job.archived?'长期归档':busy?'核验中…':'长期归档'}}</button>
     <template v-if="owner&&['backtest','evaluate'].includes(job.kind)&&['succeeded','failed','cancelled'].includes(job.state)">
      <button v-if="job.state==='succeeded'" :disabled="busy" @click="guard(()=>action('original'))">原版复现</button>
      <button :disabled="busy" @click="guard(()=>action('same_data'))">原数据重跑</button>
      <button :disabled="busy" @click="guard(()=>action('latest'))">新版重跑</button>
     </template>
    </div>
    <p v-if="job.expires&&experiment" class="sub mt">暂存至 {{dt(job.expires,true)}}，长期保留需手动归档。</p>
    <p v-if="job.kind==='daily'" class="sub mt">这里只记录提交，实际更新结果以 Airflow 的分步回执为准。</p>
   </Panel>
   <Panel title="进度记录"><div v-for="(x,i) in root.detail.log.slice().reverse()" class="row event" :key="i"><small>{{dt(x.event_at)}}</small><span class="grow">{{x.message}}</span></div></Panel>
   <details><summary>任务输入与版本</summary><pre>{{JSON.stringify(job.payload,null,2)}}</pre></details>
   <details v-if="job.summary"><summary>运行摘要</summary><pre>{{JSON.stringify(job.summary,null,2)}}</pre></details>
  </template>
  <template v-else>
   <Tabs v-model="mode" :items="{all:'全部任务',active:'执行中 '+active.length,failed:'失败记录',flow:'Airflow'}"/>
   <template v-if="mode==='flow'">
    <Panel v-for="r in root.status.flow?.runs" :key="r.run_id" :title="r.dag_id" :hint="r.run_id">
      <template #tools><Tag :code="r.state"/></template>
      <div class="line event" v-for="(s,k) in r.steps" :key="k"><span>{{k}}</span><Tag :code="String(s||'pending')"/></div>
    </Panel>
   </template>
   <template v-else>
    <button class="task" v-for="x in rows" :key="x.id" @click="guard(()=>inspect(x.id))">
     <div class="line"><strong class="clamp">{{titleOf(x)}}</strong><Tag :code="x.state"/></div>
     <div class="line"><small>{{kinds[x.kind]}} · {{dt(x.created)}} · P{{x.priority}}</small><small>{{x.progress}}%</small></div>
     <div v-if="x.state==='running'" class="progress"><i :style="{width:x.progress+'%'}"/></div>
     <small class="clamp" :class="{red:x.error}">{{x.error||x.stage}}</small>
    </button>
    <Blank v-if="!rows.length" title="当前没有此类任务"/>
   </template>
  </template>
 </aside>
</div>
</template>
<style scoped>
.task{display:grid;grid-template-columns:100%;text-align:left;padding:14px 16px;gap:7px;background:var(--surface);border-color:var(--line);border-radius:10px}
.task strong{max-width:75%}.event{font-size:13px;gap:20px;overflow-wrap:anywhere;padding:8px 0;border-bottom:1px solid var(--hair)}.event:last-child{border:0}
</style>
