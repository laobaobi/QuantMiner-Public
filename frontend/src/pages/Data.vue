<script setup lang="ts">
import {computed,ref,watch,reactive} from 'vue'
import Retention from '../ui/Retention.vue'
import ActionGaps from '../ui/ActionGaps.vue'
import FundReview from '../ui/FundReview.vue'
import IndexReview from '../ui/IndexReview.vue'
import { Database,ShieldCheck,SquareTerminal,Layers,Play,RefreshCw,CalendarDays,Clock3,ChevronRight,ArrowRight,Info,Table2,Search,Box,FileCheck2 } from 'lucide-vue-next'
import {root,snapshot,tradingDay,routeArg,go,owner,daily,guard,num,bytes,dt,short,pct,pools,compact,submit,api,inspect,storage,refresh,copy,selectResult,complete,say,when} from '../client'
const tabs=computed(()=>({overview:'库存与覆盖',assets:'数据字典',pipeline:'管线与更新',quality:'质量检查',minutes:'分钟对账',sql:'SQL 工作台',...(owner.value?{retention:'存储与归档'}:{})}))
const tab=ref('overview')
const d=computed(()=>root.data),panel=computed(()=>d.value.panel||{tables:[],dates:[],split:[],minute:[]})
const table=ref('daily_bars')
const minReport=ref<any>(),frequency=ref('5m'),reason=ref('large')
const minData=computed(()=>minReport.value?.[frequency.value])
const minRows=computed(()=>(minData.value?.rows||[]).filter(r=>reason.value==='large'?Math.abs(r.volume_gap)>.01||Math.abs(r.amount_gap)>.01:reason.value==='short'?r.n<(frequency.value==='5m'?48:240):reason.value==='all'||r.issue===reason.value))
watch([tab,tradingDay],()=>{if(tab.value==='minutes')guard(async()=>{minReport.value=await api('minutes')})},{immediate:true})
const current=computed(()=>panel.value.tables.find(x=>x.name===table.value))
const q=computed(()=>d.value.quality||{})
const filter=ref(''),issue=ref(''),asset=ref('all'),pick=ref(0)
const target=reactive({dataset:'daily_bars',start:tradingDay.value,end:tradingDay.value,codes:''})
const plan=ref<any>(),busy=ref(false)
const dates=computed(()=>panel.value.dates||[])
const labels=computed(()=>Object.fromEntries(panel.value.tables.map(x=>[x.name,x.label])))
const tables=computed(()=>panel.value.tables.filter(t=>(t.label+t.name).toLowerCase().includes(filter.value.toLowerCase())))
const chosen=computed(()=>d.value.receipts?.[pick.value])
const schedule=computed(()=>root.status.flow?.schedule)
const schedulerStates:Record<string,string>={
 scheduled:'自动日更已开启',paused:'自动日更已暂停',disarmed:'采集开关已关闭',
 stale:'调度心跳异常',unavailable:'日更任务不可用',no_date:'下次时间待确认',
 late:'计划已延迟',offline:'连接已断开',unknown:'调度状态待确认'
}
const planState=computed(()=>!root.connected?'offline':schedule.value?.state||'unknown')
const inProgress=computed(()=>['queued','running'].includes(daily.value?.state))
const triggered=computed(()=>daily.value?.run_type==='scheduled'?'定时':daily.value?.run_type==='manual'?'手动':'')
const latestNote=computed(()=>{
 const run=daily.value,steps=run?.steps||{}
 if(!run)return '尚无正式批次'
 if(inProgress.value)return run.state==='queued'?'等待调度':'正在运行'
 if(steps.research_checks==='success'&&steps.publish_research==='success'&&steps.quality_gate==='failed')return '研究版已发布 · 全局验收未过'
 if(steps.research_checks==='skipped'&&run.state==='success')return '休市检查通过'
 if(steps.sync==='failed')return '同步失败'
 if(steps.publish_research==='failed')return '研究版发布失败'
 if(run.state==='success'&&steps.ready==='success')return '整批通过'
 return run.state==='failed'?'批次未通过':'结果待确认'
})
const delist=computed(()=>chosen.value?.delistings)
const directoryLabel:Record<string,string>={
 checked:'名录已核对',not_due:'沿用上次名录',disabled:'来源未启用',guarded:'名录异常，已保留原版',
 timeout:'名录查询超时',invalid_result:'名录格式异常',source_error:'来源不可用',missing_baseline:'缺初始名录',
 out_of_scope:'超出核验范围',unconfirmed:'名录待核实',
}
const pay=computed(()=>chosen.value?.payments)
const nav=computed(()=>chosen.value?.nav)
const navOrigin:Record<string,string>={same_run:'本批已校验名录',committed:'已发布名录',explicit:'指定范围'}
const payLabel:Record<string,string>={current:'无新增待核',complete:'本批已核实',pending:'仍有待核'}
const groups=computed(()=>chosen.value?.groups||[])
const receiptRows=computed(()=>groups.value.flatMap(g=>g.steps.map(x=>({...x,group:g.name}))))
const issues=computed(()=>q.value.issues?.filter(r=>(!issue.value||r.reason===issue.value)&&(asset.value==='all'||r.asset_type===asset.value))||[])
const issueLabels={suspended:'停牌',unknown_listing:'上市日期未知',no_bar:'缺行情',not_listed:'未上市',no_trade:'零成交',cdr_excluded:'排除 CDR',vwap_outside_range:'成交均价越界',no_factor:'缺复权',average_outside_range:'成交均价越界',status_conflict:'状态冲突',missing_bar:'缺日线',missing_list_date:'缺上市日期',close_zero:'收盘价无效'}
const sql=ref(storage.get('sql.last','SELECT trade_date, count(*) AS bars, sum(amount) AS amount\nFROM daily_bars\nGROUP BY trade_date ORDER BY trade_date DESC LIMIT 20'))
const answered=ref<any>(),elapsed=ref(0),error=ref(''),scope=ref('')
const plans=ref(storage.get('sql.history',[]))
const influence=computed(()=>root.dict.factors?.filter(f=>f.inputs.some(k=>root.dict.fields.find(c=>c.key===k)?.source.includes(table.value)))||[])
watch(routeArg,arg=>{if(Object.hasOwn(tabs.value,arg))tab.value=arg},{immediate:true})
watch(target,()=>plan.value=null)
function heat(t:any,v:number){
 if(v==null)return '#253041'
 const top=Math.max(...t.heat.filter(Boolean),1)
 return 'rgba(53,207,160,'+(.24+.68*Math.pow(v/top,.5))+')'
}
function openTable(name:string){table.value=name;tab.value='assets';scope.value=''}
function preview(t:any,date?:string){
 table.value=t.name
 sql.value='SELECT * FROM '+t.name+(date?"\nWHERE "+t.field+" = DATE '"+date+"'":'')+'\nLIMIT 100'
 tab.value='sql'
 if(owner.value)guard(runSql)
}
async function runSql(){
 if(!owner.value||busy.value)return
 busy.value=true;error.value=''
 const t=performance.now()
 try{
  const r=await api('sql',{sql:sql.value})
  answered.value={...r,table:r.rows.map((row:any[])=>Object.fromEntries(row.map((v,i)=>[String(i),v]))),cols:Object.fromEntries(r.columns.map((v,i)=>[String(i),v]))}
  plans.value=[sql.value,...plans.value.filter(v=>v!==sql.value)].slice(0,12)
  storage.set('sql.history',plans.value)
  storage.set('sql.last',sql.value)
 }catch(e:any){error.value=e.message;answered.value=null}
 finally{busy.value=false;elapsed.value=Math.round(performance.now()-t)}
}
async function checkPlan(){
 busy.value=true
 try{
   const body={dataset:target.dataset,start:target.start,end:target.end,symbols:target.codes.split(/[，, \n]+/).filter(Boolean).map(x=>x.toUpperCase())}
   plan.value=await api('plan',body)
 }finally{busy.value=false}
}
async function job(kind:string){
 if(busy.value)return
 const ask={daily:'日常更新由云端定时执行。确定要额外提交一次手动日更吗？',freeze:'从 DaTa 读取当期已发布文件并校验。通过后切换研究版本，历史实验保留原版。',repair:'按预览范围启动 DaTa 补采并写入正式数据湖？'}
 if(ask[kind]&&!confirm(ask[kind]))return
 busy.value=true
 try{
   await submit(kind,kind==='repair'?plan.value.scope:kind==='validate'?{}:{confirm:true},plan.value?.confirmation)
   plan.value=null
 }finally{busy.value=false}
}
function repairRow(r:any){
 target.dataset='daily_bars';target.start=target.end=tradingDay.value;target.codes=r.code||''
 tab.value='pipeline'
}
</script>
<template>
<div class="stack">
 <div class="pageHead">
  <div><h1>数据中心</h1><p class="sub">DaTa 采集与校验 · DuckDB 查询 · 不可变 Parquet 研究版本</p></div>
  <div class="tool">
    <button :disabled="!owner||busy" @click="guard(()=>job('validate'))"><ShieldCheck/>校验研究版</button>
    <button :disabled="!owner||busy||!root.connected||inProgress" @click="guard(()=>job('freeze'))"><Box/>发布研究版</button>
    <button :disabled="!owner||busy||!root.connected||inProgress" @click="guard(()=>job('daily'))"><RefreshCw :class="{spin:daily?.state==='running'}"/>{{daily?.state==='running'?'日更运行中':inProgress?'日更排队中':'手动日更'}}</button>
  </div>
 </div>
 <section class="dailyBand" aria-label="云端自动日更">
  <div>
   <span class="caption"><Clock3/>云端调度</span>
   <b :class="planState==='scheduled'?'online':'delayed'"><i/>{{schedulerStates[planState]||schedulerStates.unknown}}</b>
  </div>
  <div>
   <span class="caption">下次计划 · 北京时间</span>
   <b>{{planState==='scheduled'?dt(schedule?.next,true):'待确认'}}</b>
  </div>
  <div>
   <span class="caption">最近{{triggered}}批次{{daily?.start_date?' · '+dt(daily.start_date):''}}</span>
   <b :class="{delayed:daily?.state==='failed'}">{{latestNote}}</b>
  </div>
  <button v-if="tab!=='pipeline'" class="link" @click="tab='pipeline'">查看管线 <ChevronRight/></button>
  <small v-else>心跳 {{dt(schedule?.heartbeat)}}</small>
 </section>
 <Tabs v-model="tab" :items="tabs"/>
 <div v-if="!d.panel" class="callout caution">该版本尚未生成监控索引，请等待发布完成或重新发布当前版本。</div>
 <template v-if="tab==='overview'">
  <div class="metrics">
    <Stat label="研究版本" :value="tradingDay" :detail="short(snapshot.version,12)+' · '+dt(snapshot.created,true)"><template #icon><CalendarDays/></template></Stat>
    <Stat label="研究表" :value="panel.tables.length" unit="张" :detail="'内容分区 '+num(snapshot.partitions,0)+' 个'"><template #icon><Layers/></template></Stat>
    <Stat label="研究数据体积" :value="bytes(snapshot.bytes)" :detail="'磁盘剩余 '+bytes(root.status.system?.disk?.free)"><template #icon><Database/></template></Stat>
    <Stat label="当日有成交" :value="num(snapshot.traded,0)" unit="只" :detail="num(q.bars,0)+' 条日线 · 含其他基金'"><template #icon><FileCheck2/></template></Stat>
  </div>
  <Panel title="当日资产池" hint="下列数量按当日有日线记录的证券统计，不能当作交易所应有总数。">
   <div class="assets">
    <button v-for="(name,k) in pools" :key="k" @click="go('market','pool-'+k)"><span>{{name}}</span><b>{{num(root.market.pools?.[k]||0,0)}}</b><ChevronRight :size="14"/></button>
   </div>
  </Panel>
  <Panel v-if="panel.visibility?.length" title="可用性核对" hint="按当前版本截止日核对有成交的证券。分红按历次事件累计。当天可见不代表每个历史交易日都可见。">
   <Grid :rows="panel.visibility" :cols="{item:'用途',count:'有证据',total:'核对范围',note:'判定口径'}"
    :format="{count:v=>num(v,0),total:(v,r)=>num(v,0)+' '+r.unit}"
    :tone="{count:(v,r)=>v===0?'down':v<r.total?'warn':''}" />
  </Panel>
  <Panel title="研究数据覆盖" hint="最近 24 个交易日 · 绿色深浅表示同表当日记录数，灰格表示无记录。事件表并非每天都有更新。">
   <template #tools><input placeholder="筛选表名 / 中文名称" v-model="filter"></template>
   <div class="tableScroll">
    <table class="heat"><thead><tr><th>数据集</th><th>总记录数</th><th>最早日期</th><th>最新日期</th>
     <th class="cell" v-for="(s,i) in dates" :key="s" :title="s">{{Number(i)%4===0||i===dates.length-1?s.slice(8):' '}}</th></tr></thead>
     <tbody><tr v-for="t in tables" :key="t.name"><td><button class="link" @click="openTable(t.name)">{{t.label}}</button></td>
      <td>{{num(t.rows_total,0)}}</td><td>{{when(t.first_day)}}</td><td>{{when(t.last_day)}}</td>
      <td v-for="(v,i) in t.heat" :key="i" class="cell"><button :style="{background:heat(t,v)}" :title="t.label+' · '+dates[i]+' · '+(v==null?'无记录':num(v,0)+' 条')" @click="preview(t,dates[i])"/></td>
     </tr></tbody></table>
   </div>
   <div class="footline"><span>点击表名查看字段，点击方格预览该日记录。证券主表的日期是上市日，交易日历可包含未来日期。</span><span>{{dates[0]}} 至 {{dates.at(-1)}}</span></div>
  </Panel>
  <div class="rows two">
   <Panel title="日线分布" hint="与市场行情共用当时可见的交易所目录，分别统计有记录与有成交的证券。"><Grid :rows="panel.split" :cols="{kind:'类别',present:'存在日线',traded:'有成交'}"/></Panel>
   <Panel title="分钟线完整性" hint="按 240 根 / 48 根统计，仅覆盖库内有数据的证券。"><Grid :rows="panel.minute" :cols="{interval_name:'周期',symbols:'证券',complete:'等长',short:'短缺',excess:'超长',duplicates:'重复'}"/></Panel>
  </div>
 </template>

 <template v-if="tab==='assets'">
  <div class="rows reverse">
   <Panel title="版本内的数据表">
    <input class="mb" placeholder="检索数据表" v-model="filter">
    <div class="list"><button v-for="t in tables" class="assetBtn" :class="{on:t.name===table}" @click="openTable(t.name)"><b>{{t.label}}</b><code>{{t.name}}</code></button></div>
   </Panel>
   <div class="stack" v-if="current">
    <Panel :title="current.label+' · '+current.name" :hint="current.first_day+' 至 '+current.last_day">
     <p v-if="current.first_observable_session" class="sub">首个可用交易日 {{current.first_observable_session}}。此后仍需逐日核对完整目录，最长沿用 7 天。</p>
     <template #tools><button class="primary" @click="preview(current)"><SquareTerminal/>查询样本</button></template>
     <div class="metrics compact"><Stat label="记录数" :value="num(current.rows_total,0)"/><Stat label="唯一实体" :value="num(current.entities,0)"/><Stat label="日期字段" :value="current.field"/></div>
     <p class="sub mt">来源 {{current.sources||'未标注'}} · 当前版本 {{short(snapshot.version,15)}}</p>
     <div v-if="current.limit||current.note" class="callout mt"><Info :size="16"/>{{current.limit||current.note}}</div>
     <div class="row wrap mt"><span class="dim">直接使用字段的因子</span><button class="sm" v-for="f in influence" @click="go('research',f.name)">{{f.title}}</button><small v-if="!influence.length">无直接引用，可能间接用于资格判断或核算</small></div>
    </Panel>
    <Panel title="字段定义">
     <template #tools><input v-model="scope" placeholder="字段名"></template>
     <Grid :rows="current.columns.filter(([k])=>k.includes(scope)).map(([k,t])=>({key:k,type:t,...root.dict.fields.find(f=>f.key===k&&f.source.includes(current.name))}))" :cols="{key:'字段',type:'类型',title:'研究语义',unit:'单位',note:'说明'}" :size="14">
       <template #key="{value}"><button class="link mono" @click="copy(value)">{{value}}</button></template>
     </Grid>
    </Panel>
   </div>
  </div>
 </template>
 <template v-if="tab==='pipeline'">
  <Panel title="Airflow 调度" hint="北京时间每日 19:30 · 云端定时执行，可关闭本地电脑">
   <template #tools><button @click="guard(()=>inspect())">全部任务 <ChevronRight/></button></template>
   <div class="row wrap mb"><b class="runKey">{{daily?.run_id||'尚无正式日更'}}</b><Tag :code="daily?.state"/><small>开始于 {{dt(daily?.start_date,true)}}</small></div>
   <div class="pipeline">
    <div v-for="(n,k) in {business_day:'确认日期',sync:'DaTa 同步',quality_gate:'完整性验收',research_checks:'研究检查',publish_research:'发布研究版',classifications:'资产分类',inventory:'库存统计',ready:'就绪信号'}" :key="k"><b>{{n}}</b><Tag :code="daily?.steps?.[k]||'pending'"/></div>
   </div>
   <p class="sub mt">采集结束后，Airflow 并行核对整体质量、资产库存与研究版发布条件。研究版独立验收，历史实验锁定原版本。</p>
  </Panel>
  <Panel title="原生采集回执" hint="按已落盘的回执展示。运行中未收到回执时，保留上一次记录。">
   <template #tools><select v-model="pick" aria-label="回执日期"><option v-for="(r,i) in d.receipts" :key="r.key" :value="i">{{dt(r.time,true)}} · {{short(r.key,7)}}</option></select></template>
   <div v-if="chosen" class="row wrap mb"><code class="runKey">{{chosen.run_id}}</code><small>全局验收</small><Tag :code="chosen.gate||'pending'"/></div>
   <div class="receiptNotes" v-if="nav||pay||delist">
    <div v-if="delist" class="row wrap">
     <b>退市核验</b>
     <Tag :code="delist.status==='current'?'success':'partial'">{{directoryLabel[delist.directory]||'等待核验'}}</Tag>
     <span v-if="delist.observed">Baostock 最近核对 {{delist.observed}} · {{num(delist.identities,0)}} 只</span>
     <span v-if="delist.discovery_pending!=null">新浪待查 {{num(delist.discovery_pending,0)}} 个代码</span>
     <span v-if="delist.discovery_pending!=null" :class="{delayed:delist.pending_events}">新增事件 {{num(delist.added_events,0)}} 条，待核 {{num(delist.pending_events,0)}} 条</span>
     <span v-if="delist.conflicts||delist.source_failures" class="delayed">核对不符 {{num(delist.conflicts,0)}} 条，来源失败 {{num(delist.source_failures,0)}} 条</span>
    </div>
    <div v-if="nav" class="row wrap">
     <b>基金净值</b><span>{{navOrigin[nav.origin]||'名录来源未记录'}} {{nav.as_of||''}}</span>
     <span>查询 {{num(nav.requested,0)}} 只</span>
     <span v-if="nav.failed!=null" :class="{delayed:nav.failed}">{{num(nav.failed,0)}} 只未取得有效净值</span>
    </div>
    <div v-if="pay" class="row wrap">
     <b>分红支付日</b>
     <Tag :code="pay.status==='pending'?'partial':'success'">{{payLabel[pay.status]||'待确认'}}</Tag>
     <span>{{pay.start}} 至 {{pay.end}}</span>
     <template v-if="pay.status!=='current'">
      <span>待查 {{num(pay.missing_symbols,0)}} 只，取得回执 {{num(pay.captured_symbols,0)}} 只</span>
      <span>送核 {{num(pay.requested_events,0)}} 笔，{{pay.applied?'已补入 '+num(pay.matched_events,0)+' 笔':'未写入'}}</span>
     </template>
    </div>
   </div>
   <div class="row wrap mb"><Tag v-for="g in groups" :code="g.state">{{g.name}} · {{g.state}} / {{g.coverage}}</Tag></div>
   <Grid :rows="receiptRows" :cols="{group:'分组',step:'任务',status:'任务状态',coverage_status:'覆盖',rows_read:'读取',rows_written:'写入',elapsed:'耗时 (s)',missing:'失败标的',reason_code:'原因'}" :format="{elapsed:v=>num(v,1),missing:v=>Array.isArray(v)?v.join('、'):v}" exportName="DaTa-采集回执">
    <template #step="{value}">{{labels[value]||value}}</template><template #status="{value}"><Tag :code="value"/></template>
   </Grid>
  </Panel>
  <Panel title="定向补采" hint="生成只读计划，核对后才允许写入正式数据湖。每次最多 32 个自然日、50 个代码。">
   <div class="fields">
    <label>数据集<select v-model="target.dataset"><option v-for="n in root.me.repairable" :value="n">{{labels[n]||n}}</option></select></label>
    <label>开始日期<input v-model="target.start" type="date"></label>
    <label>结束日期<input v-model="target.end" type="date"></label>
    <label v-if="target.dataset!=='index_constituents'">证券代码，用逗号分隔<input v-model="target.codes" placeholder="600000.SH"></label>
   </div>
   <div class="tool mt"><button @click="guard(checkPlan)" :disabled="!owner||busy">{{busy?'处理中…':'预览计划'}}</button>
    <button class="primary" :disabled="!owner||busy||!plan||!root.connected||inProgress" @click="guard(()=>job('repair'))">确认补采</button></div>
   <pre v-if="plan">{{JSON.stringify({范围:plan.scope,采集计划:plan.native},null,2)}}</pre>
   <p v-if="daily?.state==='running'" class="sub mt">Airflow 正在执行日更，待完成后再执行定向写入。</p>
  </Panel>
  <Panel title="数据源观测" hint="最近真实请求的被动样本。只反映对应数据集和观测时间。">
   <Grid :rows="d.sources" :cols="{source:'来源',dataset:'观测对象',validated_at:'验证时间',rows:'样本行数',sample_kind:'方式'}" :format="{validated_at:t=>dt(t,true)}"/>
  </Panel>
 </template>
 <template v-if="tab==='quality'">
  <Panel title="研究数据日的正式日更" hint="只关联相同交易日的正式任务。验收演练、手动抽查和休市检查单独记录。手动补采后请另行核对版本。">
   <div v-if="q.run" class="row wrap">
    <code class="mono">{{q.run_id}}</code><small>全局验收</small><Tag :code="q.gate||'pending'"/><small>量价检查</small><Tag :code="q.state"/>
    <button class="link" v-if="d.receipts?.some(r=>r.key===q.run)" @click="pick=d.receipts.findIndex(r=>r.key===q.run);tab='pipeline'">查看对应回执 <ArrowRight/></button>
   </div>
   <p v-else class="sub">最近 16 次正式日更中没有匹配 {{tradingDay}} 的检查记录，不能据此判断已通过。</p>
  </Panel>
  <Panel v-if="panel.actions?.length" title="股票复权与权益事件" hint="原始成交按原价记账。复权跳变缺少对应事件时，账本可能漏记分红或份额变化。">
   <Grid :rows="panel.actions" :cols="{yr:'年度',changes:'变化超过 5 bp',same_day:'同日事件',between_quotes:'两条行情之间',unresolved:'未找到事件',names_at_risk:'涉及证券',largest:'最大未解释变化'}"
     :size="12" :format="{yr:v=>String(v),largest:v=>pct(v)}" :tone="{unresolved:v=>v?'warn':''}" exportName="公司行动覆盖"/>
   <p class="sub mt">5 bp 等于 0.05%。前一条行情到本次行情之间可能有停牌和除权。这里核对事件是否存在，金额与到账日需另查。仅统计本次正式研究版本。</p>
   <ActionGaps :annual="panel.actions" :version="panel.version"/>
  </Panel>
  <div class="metrics">
    <Stat label="研究检查" :value="q.date||'尚无报告'" :detail="dt(q.checked,true)"><template #icon><Tag :code="q.state"/></template></Stat>
    <Stat label="日线主键空缺" :value="num(q.null_keys,0)" :detail="'唯一代码 '+num(q.securities,0)"/>
    <Stat label="财报明细" :value="compact(q.finance?.items)" :detail="'公告日期异常 '+num(q.finance?.invalid_announcement,0)"/>
    <Stat label="财务可见性待复核" :value="compact(q.finance?.observation_review)" detail="包含历史回填及非原版记录"/>
  </div>
  <FundReview v-if="panel.version" :version="panel.version"/>
  <IndexReview v-if="panel.version" :version="panel.version" :key="panel.version"/>
  <Panel title="逐标的检查" hint="信息项包含停牌等正常情形。需复核的记录不直接视作错误。">
   <template #tools>
    <select v-model="asset"><option value="all">全部类别</option><option v-for="t in [...new Set(q.issues?.map(r=>r.asset_type))]" :value="t">{{t}}</option></select>
    <select v-model="issue"><option value="">全部原因</option><option v-for="(v,k) in q.counts" :value="k">{{issueLabels[k]||k}} ({{v}})</option></select>
   </template>
   <Grid :rows="issues" :cols="{code:'证券',asset_type:'类别',severity:'程度',reason:'原因',source:'来源',open:'开',high:'高',low:'低',close:'收',volume:'成交量',amount:'成交额'}" :format="{reason:v=>issueLabels[v]||v,amount:v=>compact(v)}" exportName="研究检查">
    <template #severity="{value}"><Tag :code="value">{{({info:'提示',review:'复核',block:'阻断'})[value]||value}}</Tag></template>
    <template #actions="{row}"><button class="link" @click="go('market',row.code)">行情</button><button class="link" @click="repairRow(row)">预填补采</button></template>
   </Grid>
  </Panel>
 </template>

 <template v-if="tab==='minutes'">
  <div class="line"><Tabs small v-model="frequency" :items="{'1m':'1 分钟','5m':'5 分钟'}"/><span class="sub">交易日 {{tradingDay}} · 数量和金额分别对账</span></div>
  <template v-if="minData">
   <div class="metrics">
    <Stat label="分钟日线合并范围" :value="num(minData.total,0)" unit="只" :detail="'缺日线 '+num(minData.counts['缺对应日线']||0,0)+' 只'"/>
    <Stat label="分钟记录不足" :value="minData.short" unit="只" :detail="'其中当日有成交 '+minData.short_with_trades+' 只'"/>
    <Stat label="成交量差异超过 1%" :value="minData.volume_gt_1pct" :detail="'非零差异 '+num(minData.counts['成交量有差异']||0,0)+' 只'"/>
    <Stat label="成交额差异超过 1%" :value="minData.amount_gt_1pct" detail="以日线成交额为分母"/>
   </div>
   <Panel title="按证券对账" hint="差异率 = 分钟合计 ÷ 日线原值 − 1。阈值只用于定位，未改动原始数据。">
    <template #tools><select v-model="reason"><option value="large">量或额差异超过 1%</option><option value="short">记录偏短</option><option value="all">全部复核项</option><option v-for="k in Object.keys(minData.counts).filter(k=>k!=='一致')" :value="k">{{k}}</option></select></template>
    <Grid :rows="minRows" :cols="{code:'代码',issue:'类别',n:'根数',day_volume:'日线成交量',minute_volume:'分钟合计',volume_gap:'量差',amount_gap:'金额差',status:'状态'}" :format="{volume_gap:v=>pct(v,4,true),amount_gap:v=>pct(v,4,true)}" exportName="分钟量额对账"/>
   </Panel>
  </template><Blank v-else title="正在核对分钟线与日线"/>
 </template>
 <Retention v-if="tab==='retention'&&owner"/>
 <template v-if="tab==='sql'">
  <Panel title="DuckDB 只读查询" hint="只允许单条 SELECT 与登记函数，最多显示 500 行。Ctrl + Enter 执行。">
   <template #tools>
    <select v-model="table" aria-label="查询数据表"><option v-for="t in panel.tables" :key="t.name" :value="t.name">{{t.label}}</option></select>
    <button @click="preview(current)">预览表</button>
   </template>
   <textarea spellcheck="false" class="mono editor" v-model="sql" rows="7" @keydown.ctrl.enter.prevent="guard(runSql)"></textarea>
   <div class="line mt">
    <select class="selectShort" @change="e=>{if((e.target as HTMLInputElement).value)sql=(e.target as HTMLInputElement).value;(e.target as HTMLInputElement).value=''}"><option value="">最近的本机查询</option><option v-for="text in plans" :value="text">{{text.slice(0,60)}}</option></select>
    <button class="primary" :disabled="busy||!owner" @click="guard(runSql)"><Play/>{{busy?'查询中…':'运行查询'}}</button>
   </div>
   <div v-if="error" class="callout caution mt">{{error}}</div>
  </Panel>
  <Panel v-if="answered" :title="'查询结果 · '+answered.rows.length+' 行'" :hint="elapsed+' ms（含网络）'+(answered.truncated?' · 已截断至 500 行':'')">
   <Grid :rows="answered.table" :cols="answered.cols" exportName="QuantMiner-SQL"/>
  </Panel>
 </template>
</div>
</template>
<style scoped>
.dailyBand{display:grid;grid-template-columns:minmax(170px,.95fr) minmax(175px,1.1fr) minmax(215px,1.6fr) auto;align-items:center;gap:14px;padding:14px 18px;background:var(--surface);border:1px solid var(--line);border-radius:12px}
.dailyBand div{display:grid;align-content:center;gap:5px;min-width:0}
.dailyBand div+div{border-left:1px solid var(--line);padding-left:20px}
.dailyBand .caption,.dailyBand b{display:flex;align-items:center;gap:7px}
.dailyBand .caption{font-size:12px;color:var(--dim)}
.dailyBand .caption svg{width:13px;height:13px}
.dailyBand i{width:7px;height:7px;border-radius:50%;background:currentColor}
.dailyBand .online{color:var(--safe)}.delayed{color:var(--warning)}
.dailyBand small{font-size:12px;color:var(--dim)}
.receiptNotes{display:grid;gap:7px;font-size:13px;background:var(--soft);color:var(--dim);padding:12px 14px;border-radius:8px;margin-bottom:14px}
.receiptNotes b{color:var(--text)}.receiptNotes .row{column-gap:15px}
.runKey{overflow-wrap:anywhere;font-family:var(--mono);font-size:12px}
@media(max-width:1110px){
 .dailyBand{grid-template-columns:1fr 1fr;gap:12px;padding:13px 15px}
 .dailyBand div+div{border:0;padding:0}
 .dailyBand div:nth-child(3){grid-column:1/-1;padding-top:10px;border-top:1px solid var(--line)}
 .dailyBand button,.dailyBand small{justify-self:start}
}
@media(max-width:540px){
 .dailyBand{grid-template-columns:1fr}.dailyBand div{gap:3px}
}
.assets,.pipeline{display:grid;grid-template-columns:repeat(auto-fit,minmax(123px,1fr));gap:8px}
.assets button,.pipeline>div{display:grid;text-align:left;align-items:center;justify-content:space-between;gap:5px;border-radius:8px;padding:12px;background:#111927;border:1px solid var(--line)}
.assets button{grid-template-columns:1fr auto}.assets button span,.pipeline b{font-size:12px;color:var(--dim)}.assets button b{grid-row:2;font-size:19px}.assets button svg{grid-area:1 / 2 / 3 / 3;color:var(--muted)}
.assets button:hover,.assetBtn.on{background:#202e49;border-color:#455680}
.pipeline>div{justify-items:start;gap:9px}
.heat td,.heat th{padding:6px 8px;font-size:12px;color:#b2bed2;cursor:default}
.heat .cell{min-width:15px;text-align:center;padding:2px;color:var(--dim);font-size:10px}
.cell button{width:100%;min-width:11px;min-height:17px;height:17px;border-radius:3px;border:0;display:block;padding:0}
.cell button:hover{outline:1px solid white}
.heat tr td:first-child{min-width:125px}
.heat tr td:nth-child(2){text-align:right;padding-right:16px}
.list{max-height:660px;overflow:auto;display:grid;gap:5px}
.assetBtn{width:100%;background:none;border-color:transparent;justify-items:start;display:grid;text-align:left;justify-content:start;gap:2px;padding:8px 11px}
.assetBtn code{white-space:normal;overflow-wrap:anywhere;color:var(--dim)}
.editor{font-size:14px;line-height:1.85;white-space:pre;color:#c3d9ff}
</style>
