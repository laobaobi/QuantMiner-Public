<script setup lang="ts">
import {ref,computed,watch,markRaw} from 'vue'
import {FlaskConical,GitCompareArrows,ArrowLeft,ArrowRight,Play,Save,Archive,BookOpenText,Download,RotateCcw,Plus,ExternalLink,FileText} from 'lucide-vue-next'
import {root,routeArg,owner,go,guard,num,dt,pct,short,toned,api,act,inspect,fetchResult,exportFile,say,selectResult,save,clone,copy,kinds,titleOf,complete,refresh,tradingDay} from '../client'
import {scratch,draft,fromSymbol,compareList,simulate,compareIntent,linkNote} from '../experiments'
import ExperimentForm from '../ui/ExperimentForm.vue'
import Evaluation from '../ui/Evaluation.vue'
import Sleeves from '../ui/Sleeves.vue'
import Performance from '../ui/Performance.vue'
import FundBasis from '../ui/FundBasis.vue'
import RiskReview from '../ui/RiskReview.vue'
import Compare from '../ui/Compare.vue'
import PaperLinks from '../ui/PaperLinks.vue'
const tabs={new:'新建实验',history:'运行记录',compare:'实验对比',mix:'组合回测'}
const tab=ref('history'),view=ref('pnl'),id=ref(''),data=ref<any>(),job=ref<any>(),error=ref(''),loading=ref(false)
const busy=ref(false),link=ref<any>(),preview=ref<any>(),reviewed=ref(false)
const archived=ref(false),filter=ref(''),status=ref('')
const review=ref({hypothesis:'',findings:'',decision:'observe'})
const list=computed(()=>root.jobs.filter(j=>['evaluate','portfolio','backtest'].includes(j.kind)&&(!archived.value||j.archived)&&(!status.value||j.state===status.value)&&
  (j.id+titleOf(j)).toLowerCase().includes(filter.value.toLowerCase())))
const current=computed(()=>root.jobs.find(j=>j.id===id.value)||job.value)
const stats=computed(()=>Object.fromEntries(Object.entries(data.value?.universe||{}).filter(([k,v])=>typeof v==='number')))
const panes=computed(()=>{
 const v:any={}
 if(data.value?.summary){v.pnl='收益与归因';v.risk='持仓与风险'}
 if(Object.keys(data.value?.evaluation||{}).length)v.factors='因子与模型'
 v.trace='输入与版本';v.notes='复盘与文献'
 if(data.value?.summary&&owner.value)v.public='脱敏展示'
 return v
})
async function open(key:string){
 data.value=null;job.value=null;error.value='';preview.value=null;reviewed.value=false
 review.value={hypothesis:'',findings:'',decision:'observe'}
 id.value=key;loading.value=true
 try{
  const [j,r]=await Promise.all([api('jobs/'+key),fetchResult(key)])
  if(id.value!==key)return
  job.value=j.job;data.value=markRaw(r)
  view.value=r.summary?'pnl':'factors'
  await links()
 }catch(e:any){error.value=e.message}
 finally{if(id.value===key)loading.value=false}
}
async function links(){
 const key=id.value,reviews=await api('records/review')
 if(key===id.value)link.value={reviews:reviews.filter(r=>r.body.experiment===key)}
}
async function remember(){
 await save('review',{...review.value,experiment:id.value,title:data.value.spec.title})
 review.value.findings=''
 await links()
}
async function archive(){
 busy.value=true
 try{await act(id.value,'archive');say('报告、源代码、环境锁与数据分区已核验并长期保存')}
 finally{busy.value=false}
}
async function downloadPreview(){
 const key=id.value,approved=preview.value
 if(!approved?.review_digest||!reviewed.value)throw Error('请先审核本次导出内容')
 const file=await api('preview?id='+key,undefined,true)
 const check=JSON.parse(await file.text())
 if(check.review_digest!==approved.review_digest)throw Error('报告已变化，请重新审核')
 if(id.value===key&&preview.value===approved&&reviewed.value){
  exportFile(file,'QuantMiner-preview.json')
 }
}
async function download(){
 const key=id.value,approved=preview.value
 if(!approved?.review_digest||!reviewed.value)throw Error('请先审核本次导出内容')
 const file=await api('export',{id:key,reviewed:true,review_digest:approved.review_digest},true)
 if(id.value===key&&preview.value===approved&&reviewed.value){
  exportFile(file,'QuantMiner-report.html')
  reviewed.value=false
 }
}
async function publicData(){
 const key=id.value,doc=await api('preview?id='+key)
 if(key===id.value&&view.value==='public'){
  preview.value=doc
  reviewed.value=false
 }
}
watch(view,v=>{
 reviewed.value=false
 preview.value=null
 if(v==='public')guard(publicData)
})
watch(routeArg,arg=>{
 if(/^[0-9a-f]{32}$/.test(arg))guard(()=>open(arg))
 else{
  id.value='';data.value=null
  if(arg.startsWith('symbol-')){
   scratch.value=fromSymbol(arg.slice(7))
   tab.value='new'
  }else tab.value=Object.hasOwn(tabs,arg)?arg:complete.value.length?'history':'new'
 }
},{immediate:true})
function to(v:string){go('lab',v);tab.value=v}
function pick(j:any){
 if(j.state==='succeeded')selectResult(j.id)
 else guard(()=>inspect(j.id))
}
</script>
<template>
<div class="stack">
 <template v-if="!id">
  <div class="pageHead"><div><h1>回测与实验</h1><p class="sub">因子检验 · vn.py 策略回放 · 组合归因</p></div>
   <div class="tool"><button v-if="tab!=='new'" @click="to('new')" class="primary"><Plus/>新建实验</button><button @click="inspect()">任务中心</button></div>
  </div>
  <Tabs :modelValue="tab" :items="tabs" @update:modelValue="v=>to(v)"/>
  <ExperimentForm v-if="tab==='new'" @history="to('history')"/>
  <Panel v-if="tab==='history'" title="实验记录" hint="点击查看报告或执行进度 · 归档组合也会保留来源策略。其余结果暂存 7 天，使用中的依赖受保护。">
   <template #tools>
    <label class="check"><input v-model="archived" type="checkbox">仅归档</label>
    <select v-model="status"><option value="">全部状态</option><option value="succeeded">完成</option><option value="running">运行</option><option value="failed">失败</option><option value="expired">已到期</option></select>
    <input class="selectShort" v-model="filter" placeholder="实验名或 ID">
   </template>
   <Grid :rows="list" :cols="{title:'实验',kind:'类型',state:'状态',created:'创建时间',ret:'净收益',excess:'相对大盘',dd:'最大回撤',version:'数据版本'}"
      :format="{kind:v=>kinds[v],created:v=>dt(v),ret:(_,r)=>pct(r.summary?.return),excess:(_,r)=>pct(r.summary?.excess),dd:(_,r)=>pct(r.summary?.max_drawdown),version:(v,r)=>short(v||r.summary?.version,7)}"
      :tone="{ret:(_,r)=>toned(r.summary?.return),excess:(_,r)=>toned(r.summary?.excess)}" selectable @choose="pick" empty="还没有匹配的实验">
    <template #title="{row}"><span class="accent">{{titleOf(row)}}</span> <Archive v-if="row.archived" :size="13" class="safe"/></template>
    <template #state="{row}"><Tag :code="row.state"/> <small v-if="row.state==='running'">{{row.progress}}%</small></template>
    <template #actions="{row}"><button class="link" @click="inspect(row.id)">详情</button><button v-if="row.state==='succeeded'&&row.kind!=='evaluate'" class="link" @click="compareIntent(row.id)">对比</button></template>
   </Grid>
   <div class="footline"><span>当前显示最近 250 个任务中的研究记录。</span><button class="link" @click="go('lab','compare')" v-if="compareList.length">已选 {{compareList.length}} 项 · 查看对比 <ArrowRight/></button></div>
  </Panel>
  <Compare v-if="tab==='compare'" :mix="false"/>
  <Compare v-if="tab==='mix'" :mix="true"/>
 </template>
 <template v-else>
  <div class="line">
   <button class="link" @click="to('history')"><ArrowLeft/>返回实验记录</button>
   <div class="tool"><Tag v-if="current?.archived" code="passed">长期归档</Tag><small v-else-if="current?.expires">暂存至 {{dt(current.expires,true)}}</small>
     <button class="sm" @click="inspect(id)">任务日志</button></div>
  </div>
  <Blank v-if="loading" title="正在校验并读取实验报告"/>
  <div v-else-if="error" class="callout caution">{{error}}</div>
  <template v-if="data">
    <div class="pageHead">
     <div><h1>{{data.spec.title}}</h1><div class="sub">{{data.engine||'因子检验'}} · {{short(id)}} · 数据 {{short(data.version)}} · 初始资金 {{num(data.spec.capital,0)}} 元</div></div>
     <div class="tool">
      <button v-if="!data.mix" @click="draft(data.spec)"><RotateCcw/>调整参数</button>
      <button v-if="data.summary" @click="compareIntent(id)"><GitCompareArrows/>对比</button>
      <button v-if="owner&&!current.archived" @click="guard(archive)" :disabled="busy"><Archive/>{{busy?'核验分区中…':'归档'}}</button>
      <button class="primary" v-if="owner&&data.summary&&(!data.mix||(data.mix.mode==='shared'&&data.strategies))" @click="simulate(id,data.spec)"><Play/>建立模拟账户</button>
     </div>
    </div>
    <Tabs v-model="view" :items="panes"/>
    <FundBasis v-if="['pnl','factors','trace'].includes(view)" :report="data" :run="id" :key="id"/>
    <RiskReview v-if="view==='risk'" :key="id" :run="id" :dates="data.daily.map(x=>x.date)" :version="data.version"/>
    <Performance v-if="view==='pnl'" :key="id" :report="data" :run="id"/>
    <Sleeves v-if="view==='pnl'&&data.sleeves?.length" :journal="data.sleeves" :strategies="data.strategies"/>
    <Evaluation v-if="view==='factors'" :key="id" :report="data" :run="id"/>
    <template v-if="view==='trace'">
     <Panel title="可复现信息">
      <div class="stack"><label v-for="(v,k) in {实验编号:id,结果摘要:data.fingerprint,数据清单:data.version,代码和环境:current.summary.code}">{{k}}<code>{{v}}</code></label></div>
      <div class="row wrap mt" v-if="owner"><button @click="guard(()=>act(id,'original'))">原版复现</button><button @click="guard(()=>act(id,'same_data'))">{{data.mix?'沿用选券记录重算组合':'当前代码 + 原数据'}}</button><button v-if="data.mix" @click="copy('./deploy/qm -m tools.reproduce '+id)">复制原版核验命令</button><button v-if="!data.mix" @click="guard(()=>act(id,'latest'))">当前代码 + 新数据</button></div>
     </Panel>
     <Panel title="查询范围"><div class="metrics compact"><Stat v-for="(v,k) in stats" :label="({bars:'行情行数',symbols:'证券总数',days:'交易日',eligible:'有效候选行',unclassified:'无当日分类',missing_status_stock:'股票缺状态',missing_status_etf:'基金缺状态'})[k]||k" :value="num(v,0)"/></div></Panel>
     <Panel title="参数记录"><template #tools><button class="link" @click="copy(JSON.stringify(data.mix||data.spec,null,2))">复制参数</button></template><pre>{{JSON.stringify(data.mix||data.spec,null,2)}}</pre></Panel>
    </template>
    <template v-if="view==='notes'">
     <Panel title="个人复盘" hint="由本人记录研究假设和判断，保留与实验的关联。">
      <template #tools><button @click="linkNote(id,data.spec.title)" :disabled="!owner"><BookOpenText/>添加研究卡片</button></template>
      <div class="stack">
       <label>原始假设<textarea v-model="review.hypothesis" rows="2"></textarea></label>
       <label>结果与偏差<textarea v-model="review.findings" rows="4"></textarea></label>
       <div class="line"><select v-model="review.decision" class="selectShort"><option value="observe">继续观察</option><option value="revise">修改</option><option value="reject">放弃</option><option value="keep">保留</option></select>
       <button class="primary" :disabled="!owner||!review.findings" @click="guard(remember)"><Save/>保存复盘</button></div>
      </div>
      <div v-for="r in link?.reviews"><hr><small>{{dt(r.created,true)}} · {{r.body.decision}}</small><p>{{r.body.hypothesis}}</p><p>{{r.body.findings}}</p></div>
      <PaperLinks :subject="id"/>
     </Panel>
    </template>
    <Panel v-if="view==='public'&&preview" title="历史表现 · 导出前检查" hint="只导出本页的白名单内容，不上传或公开发布。">
     <p class="callout">{{preview.notice}} 不含实验名称、个人代码、持仓或交易明细。</p>
     <pre>{{JSON.stringify({基准:preview.benchmark_code,指标:preview.metrics,曲线:preview.curve.length+' 个净收益率观测'},null,2)}}</pre>
     <details><summary>检查全部曲线点</summary><pre>{{preview.curve}}</pre></details>
     <div class="line mt"><label class="check"><input type="checkbox" v-model="reviewed">已审核上述字段和曲线，确认导出</label><div class="row wrap"><button :disabled="!reviewed" @click="guard(downloadPreview)">下载已审核的公开预览</button><button :disabled="!reviewed" class="primary" @click="guard(download)"><Download/>导出离线展示网页</button></div></div>
     <p class="sub">单独查看只需离线网页。制作作品集时，请先下载公开预览供本地核对。预览文件放在作品集目录之外。</p>
    </Panel>
    <Panel title="假设与局限">
     <p class="sub mb" v-for="n in data.notes">{{n}}</p>
     <details v-if="data.conventions"><summary>查看计算口径</summary><p class="sub mt" v-for="n in data.conventions">{{n}}</p></details>
    </Panel>
  </template>
 </template>
</div>
</template>
