<script setup lang="ts">
import {ref,computed,onMounted,watch} from 'vue'
import {Wallet,Plus,Play,Pause,AlertOctagon,ArrowLeft,History,ChevronRight,Shield,ClipboardList,Archive} from 'lucide-vue-next'
import {api,root,tradingDay,routeArg,go,owner,num,pct,short,guard,dt,active,complete,toned,poolName,alias,submit,save,refresh,say,clone,fetchResult,selectResult,taskId,models,benchmarks} from '../client'
import {paperIntent,simulate,plannedViews} from '../experiments'
import AccountPair from '../ui/AccountPair.vue'
import PaperReport from '../ui/PaperReport.vue'
import LedgerReview from '../ui/LedgerReview.vue'
import RiskReview from '../ui/RiskReview.vue'
import PaperLinks from '../ui/PaperLinks.vue'
import Sleeves from '../ui/Sleeves.vue'
import {line,area,ring} from '../charts'
const id=ref(''),detail=ref<any>(),busy=ref(false),at=ref(tradingDay.value),view=ref('risk'),d=ref(''),modal=ref(''),reason=ref('')
const versions=ref('current')
const follow=ref(false),capital=ref(1000000)
const sourceCheck=ref<any>()
const opening=ref(false),report=ref<any>(),start=ref(''),title=ref(''),checked=ref(false),selection=ref(''),error=ref('')
const opinionInputs=computed(()=>plannedViews(report.value))
const list=computed(()=>root.accounts)
const strategies=computed(()=>complete.value.filter(j=>j.kind==='backtest'||j.kind==='portfolio'&&j.summary?.mix==='shared'))
const row=computed(()=>detail.value?.account)
const journal=computed(()=>detail.value?.statements||[])
const splits=computed(()=>journal.value.map(r=>r.journal.sleeves).filter(Boolean))
const series=computed(()=>journal.value.map(s=>s.journal.day))
const positions=computed(()=>journal.value.find(s=>s.trade_day===d.value)?.journal.positions||[])
const current=computed(()=>series.value.at(-1)||{})
const pending=computed(()=>Object.entries<any>(row.value?.book.pending||{}).map(([code,v])=>({code,...v})))
const changes=computed(()=>journal.value.flatMap(s=>s.journal.trades||[]))
const rejected=computed(()=>journal.value.flatMap(s=>s.journal.rejected||[]))
const cashLedger=computed(()=>[
 ...(row.value?.book.receivables||[]).map(v=>({...v,state:v.due&&v.source?'待到期':'待补证'})),
 ...journal.value.slice().reverse().flatMap(s=>(s.journal.dividend_receipts||[]).map(v=>({...v,state:'已转现金',posted:s.trade_day})))
].map(v=>({...v,rate:v.terms?.cash_dividend})))
const targets=computed(()=>journal.value.slice().reverse().find(s=>s.journal.targets!=null))
const amounts=computed(()=>Object.entries<any>(row.value?.book.qty||{}).filter(([,q])=>q>0).map(([code,qty])=>({
 code,qty,pool:row.value.book.groups[code],value:qty*row.value.book.last[code],weight:qty*row.value.book.last[code]/row.value.book.equity
})))
const exposures=computed(()=>{
 const out:any={}
 for(const x of amounts.value)out[x.pool]=(out[x.pool]||0)+x.value
 return [...Object.keys(out).map(k=>({name:poolName(k),value:out[k]})),{name:'现金',value:row.value.book.cash},
   {name:'应收',value:current.value.receivable||0}].filter(d=>d.value>0)
})
const pendingRun=computed(()=>active.value.some(x=>x.kind==='paper'))
const statusMap={daily_on:'开启收盘结算',daily_off:'切回手动结算',active:'正常',paused:'暂停调仓',reduce:'只减仓',liquidate:'模拟退出',stopped:'冻结账本',open:'创建账户',settle:'结算'}
const commands={active:'下次结算恢复策略判断，已撤销的委托不会补发。',paused:'撤销模拟挂单。仍可日终估值，暂停期间不生成新目标。',reduce:'取消未成交的买单，之后只允许减仓。',liquidate:'按当前模拟持仓生成卖出意图，之后推进结算时尝试模拟退出。',stopped:'永久停止该账本并撤销模拟挂单。历史持仓会保留在最后估值日。'}
const controlInfo={...commands,daily_on:'仅在交易日研究数据通过检查并发布后结算一次。历史漏结日期会按顺序推进。',daily_off:'暂停自动结算，后续由你选择结算截止日。'}
const volatility=computed(()=>{
 const r=series.value.map(p=>p.return)
 if(r.length<2)return null
 const avg=r.reduce((a,b)=>a+b,0)/r.length
 return Math.sqrt(242*r.reduce((a,b)=>a+(b-avg)**2,0)/(r.length-1))
})
const accountMode=computed(()=>row.value.mode!=='normal'?row.value.mode:row.value.state)
const cycle=(s:any)=>({week:'每周首个交易日',month:'每月首个交易日',quarter:'每季度首个交易日'}[s.period]||'每 '+s.rebalance+' 个交易日')
const strategyInfo=(a:any)=>a.legs?.strategies?'共享资金 · 按各子策略周期调仓':models[a.spec.model]+' · '+cycle(a.spec)+'调仓'
const mode=(a:any)=>a.mode==='normal'?a.state:a.mode
const nameFormat={code:(k:string)=>k+' · '+alias(k),qty:v=>num(v,0),weight:v=>pct(v),pool:poolName,group:poolName,pnl:v=>num(v),ret:v=>pct(v),amount:v=>num(v),fees:v=>num(v),value:v=>num(v),price:v=>num(v,3),cash:v=>num(v)}
async function load(){
 const key=id.value
 if(!key)return
 const a=await api('paper/'+key)
 if(key!==id.value)return
 detail.value=a;d.value=row.value.book.date
}
async function selectExperiment(key:string){
 selection.value=key;checked.value=false;report.value=undefined;sourceCheck.value=undefined
 if(!key)return
 const [r,proof]=await Promise.all([fetchResult(key),api('research/paper-check?id='+key)])
 if(selection.value!==key)return
 sourceCheck.value=proof
 if(!proof.ok)return
 if(proof.version!==r.version)throw Error('回测版本已变化，请重新选择')
 report.value=r;capital.value=r.spec.capital;follow.value=false;start.value=r.summary.end;title.value=('模拟 · '+r.spec.title).slice(0,70)
}
function open(){
 opening.value=true
 go('account','open')
}
async function add(){
 busy.value=true
 try{
   await submit('paper_open',{title:title.value,at:start.value,source:selection.value,auto_settle:follow.value,spec:{...report.value.spec,capital:capital.value}})
   checked.value=false
   opening.value=false
   paperIntent.value=null;go('account')
 }finally{busy.value=false}
}
async function advance(){
 busy.value=true
 try{
  await submit('paper',{id:id.value,revision:row.value.revision,at:at.value})
 }finally{busy.value=false}
}
async function control(){
 busy.value=true
 try{
  await api('paper/'+id.value,{state:modal.value,revision:row.value.revision,reason:reason.value})
  modal.value='';reason.value=''
  await refresh();await load()
  say('模拟账户状态已更新')
 }finally{busy.value=false}
}
function chooseAccount(){
 const a=routeArg.value
 opening.value=a==='open'
 if(opening.value){
  if(paperIntent.value)guard(()=>selectExperiment(paperIntent.value.jobId))
  return
 }
 const next=list.value.find(x=>x.id===a)?.id||list.value[0]?.id
 if(next&&next!==id.value){id.value=next;view.value='risk';detail.value=undefined}
}
watch([routeArg,()=>list.value.length],chooseAccount,{immediate:true})
watch(()=>[id.value,list.value.find(a=>a.id===id.value)?.revision].join(':'),()=>guard(load),{immediate:true})
</script>
<template>
<div class="stack accounts">
 <div class="pageHead">
   <div><h1>投资管理 <Tag code="primary">仅模拟</Tag></h1><div class="sub">按交易日推进 · 使用已发布的历史行情 · 不连接真实账户</div></div>
   <div class="tool">
    <select v-if="list.length&&!opening" class="selectShort" :value="id" @change="e=>go('account',(e.target as HTMLInputElement).value)"><option v-for="a in list" :key="a.id" :value="a.id">{{a.name}}</option></select>
    <button v-if="opening" @click="go('account')"><ArrowLeft/>返回账户</button>
    <button v-else class="primary" @click="open" :disabled="!owner"><Plus/>建立模拟账户</button>
   </div>
 </div>
 <template v-if="opening">
  <Panel title="从单策略或共享资金组合开始" hint="账户复制策略配置，按收盘后信号建账。首次成交最早发生在接下来的交易日。">
   <label>选择回测<select :value="selection" @change="e=>guard(()=>selectExperiment((e.target as HTMLInputElement).value))">
    <option value="">选择已完成的回测</option>
    <option v-for="j in strategies" :key="j.id" :value="j.id">{{j.title}} · {{j.summary.start}} — {{j.summary.end}} · {{short(j.id,6)}}</option>
   </select></label>
   <div v-if="sourceCheck&&!sourceCheck.ok" class="callout caution mt">
     <p>暂停建账。{{sourceCheck.reason}}</p>
     <p>请打开来源报告，选择「当前代码 + 原数据」。共享组合需要先重跑各子策略，再用新的编号重新组合。</p>
     <div class="row wrap"><button @click="selectResult(selection)">查看来源报告</button>
      <button v-for="key in sourceCheck.dependencies" @click="selectResult(key)">子策略 · {{short(key,6)}}</button>
     </div>
   </div>
   <template v-if="report">
    <div class="sub mt">已核对来源和代码 · {{short(sourceCheck.code,10)}} · 建账时会再次校验</div>
    <div class="fields mt mb">
     <label>账户名<input maxlength="70" v-model="title"></label>
     <label>首个信号日<input type="date" v-model="start" :min="report.summary.start" :max="report.summary.end"></label>
     <label>初始现金 (元)<input type="number" v-model.number="capital" min="1000" step="1000"></label>
    </div>
    <div class="metrics compact"><Stat label="原实验净收益" :value="pct(report.summary.return)"/><Stat label="原实验最大回撤" :value="pct(report.summary.max_drawdown)"/><Stat label="回测成交" :value="report.summary.trades"/><Stat label="输入版本" :value="short(report.version,10)"/></div>
    <div v-if="report.strategies" class="row wrap mt"><Tag v-for="(p,key) in report.strategies">{{p.title}} · {{pct(report.mix.weights[key])}}</Tag></div>
    <div v-else class="row wrap mt"><Tag>{{models[report.spec.model]}}</Tag><Tag v-for="(p,k) in report.spec.pools">{{poolName(k)}} · {{pct(p.budget)}} · {{p.count}} 只</Tag><Tag v-for="f in report.factors">{{f}}</Tag></div>
    <div v-if="opinionInputs.length" class="callout mt">
     <p>模拟沿用回测中选定的观点和调仓周期，新增观点不会自动加入。系统同步结算一份无观点对照，和本账户使用相同的初始现金、费率、行情和操作。对照仅用于比较。</p>
     <p v-for="v in opinionInputs">{{v.strategy}} · {{poolName(v.pool)}} · {{v.reference?short(v.reference):'未关联情景'}} · {{v.start}} 至 {{v.end}} · {{!v.confidence?'仅观察':start>v.end?'首个信号日前已过期':start===v.end?'仅余最后一个信号日':start<v.start?'尚未生效':'首个信号日在有效期内'}}</p>
    </div>
    <p class="callout mt">初始现金默认沿用回测初始金额。建账时不成交，{{follow?'研究版发布后自动结算':'当前手动推进结算'}}。仅生成虚拟成交。{{report.strategies?'各子策略保留自己的调仓周期。':cycle(report.spec)+'调仓。'}}</p>
    <p v-if="Object.keys(report.spec.pools).some(k=>k!=='stock')" class="sub mt">{{report.spec.confirmed_etf_status?'ETF 成交须有明确交易状态。':'ETF 状态缺失时以有成交的日线作为间接依据，不能证明开盘时可成交。'}}</p>
    <label class="check mt"><input type="checkbox" v-model="follow">交易日收盘研究版发布后，按日自动结算模拟账本</label>
    <div class="line mt"><label class="check"><input v-model="checked" type="checkbox">已核对策略、日期、资金和历史表现，创建模拟账本</label>
    <button class="primary" :disabled="!checked||busy||!owner||!title||!start" @click="guard(add)">确认建账 <Play/></button></div>
   </template>
   <Blank v-else-if="!strategies.length" title="请先完成单策略或共享资金组合回测"><button @click="go('lab','new')">进入回测</button></Blank>
  </Panel>
 </template>
 <template v-else-if="row">
  <Panel v-if="view!=='report'" :title="row.name" :hint="'最后结算 '+row.book.date+' · 账本修订 '+row.revision+' · '+short(row.book.version,10)">
   <template #tools><Tag v-if="row.state!=='stopped'">{{row.auto_settle?'随收盘结算':'手动结算'}}</Tag><Tag :code="row.state">{{statusMap[accountMode]}}</Tag><Tag v-if="row.book.stopped" code="failed">回撤限制触发</Tag></template>
   <div class="metrics compact">
    <Stat label="账户总权益 (元)" :value="num(row.book.equity)"/>
    <Stat label="累计净盈亏 (元)" :value="num(current.cumulative)" :tone="toned(current.cumulative)"/>
    <Stat label="最近一日净盈亏" :value="num(current.pnl)" :tone="toned(current.pnl)"/>
    <Stat label="可用现金 (元)" :value="num(row.book.cash)" :detail="'另有应收 '+num(current.receivable)+' 元'"/>
    <Stat label="持仓证券" :value="amounts.length" unit="只" :detail="'待成交 '+pending.length+' 笔'"/>
   </div>
   <div class="line mt actionRow" v-if="row.state!=='stopped'">
    <div class="row wrap"><input class="selectShort" type="date" :max="tradingDay" :min="row.book.date" v-model="at">
     <button class="primary" @click="guard(advance)" :disabled="busy||!owner||pendingRun||at<=row.book.date">{{pendingRun?'结算中…':'推进至此日'}}</button>
    </div>
    <div class="tool"><button class="sm" :disabled="!owner||pendingRun" @click="modal=row.auto_settle?'daily_off':'daily_on'">{{row.auto_settle?'切回手动':'随收盘结算'}}</button><button class="sm" v-for="k in Object.keys(commands).filter(k=>k!==accountMode)" :key="k" :disabled="!owner||pendingRun" :class="{danger:['liquidate','stopped'].includes(k)}" @click="modal=k">{{statusMap[k]}}</button></div>
   </div>
  </Panel>
  <Tabs v-model="view" :items="{risk:'资产与风险',pair:'账户对照',positions:'持仓快照',pending:'目标与委托',trades:'成交与撤单',book:'日终账本',history:'状态记录',report:'复盘报告'}"/>

  <PaperReport v-if="view==='report'" :key="row.id" :account="row"/>
  <AccountPair v-if="view==='pair'" :key="row.id" :current="row" :statements="journal"/>
  <Sleeves v-if="splits.length&&view==='book'" :journal="splits" :strategies="row.legs?.strategies"/>
  <template v-if="view==='risk'">
   <div class="rows split">
    <Panel title="模拟账户 · 累计净 PnL" hint="每日收盘估值，单位为元，包含模拟交易费用与滑点。">
     <Plot v-if="series.length>1" :option="area(series.map(x=>x.date),series.map(x=>x.cumulative),'净盈亏','元')" :height="263"/>
     <Blank v-else title="尚无跨日盈亏" detail="推进到下一交易日后即可查看曲线。"/>
    </Panel>
    <Panel title="资产构成" :hint="row.book.date+' · 现金与应收分开计量'">
     <Plot :option="ring(exposures.map(r=>({...r,name:r.name+' '+pct(r.value/row.book.equity,1)})))" :height="263"/>
    </Panel>
   </div>
   <div class="metrics compact">
    <Stat label="当前回撤" :value="pct(current.drawdown)"/>
    <Stat label="最大回撤" :value="pct(Math.min(...series.map(d=>d.drawdown)))"/>
    <Stat label="年化波动率" :value="pct(volatility)"/>
    <Stat label="证券仓位" :value="pct(amounts.reduce((s,t)=>s+t.weight,0))"/>
    <Stat label="最大单券占比" :value="pct(Math.max(0,...amounts.map(x=>x.weight)))"/>
   </div>
   <RiskReview v-if="series.length" :key="row.id" :run="row.id" :version="row.book.version" :revision="row.revision" :dates="series.map(x=>x.date)"/>
   <LedgerReview v-if="row.book.exceptions?.length" :key="row.id" :issues="row.book.exceptions" :account="row" :statements="journal"/>
   <div v-if="row.book.notes.length" class="callout caution">{{row.book.notes.join(' ')}}</div>
  </template>
  <Panel v-if="view==='positions'" title="每日持仓快照" hint="保留当日卖出的零持仓行，便于与当日盈亏对账。">
   <template #tools><select v-model="d" aria-label="持仓日期"><option v-for="s in series.slice().reverse()" :value="s.date">{{s.date}}</option></select></template>
   <Grid :rows="positions" :cols="{code:'证券',group:'类别',qty:'持仓',price:'收盘',value:'市值',weight:'占比',pnl:'当日损益',ret:'当日收益',dividend:'应计股息'}" :tone="{pnl:toned,ret:toned}" :format="nameFormat" exportName="模拟持仓" selectable @choose="r=>go('market',r.code)"/>
  </Panel>
  <template v-if="view==='pending'">
   <Panel title="下一交易日 · 模拟委托" hint="数量为正时买入，为负时卖出。未成交余量当日撤销。">
    <Grid :rows="pending" :cols="{signal:'信号日',code:'证券',delta:'模拟数量',volume:'信号日成交量',order:'账本单号'}" :format="nameFormat" empty="当前没有待模拟委托"/>
   </Panel>
   <Panel title="最近调仓目标" :hint="'信号日 '+(targets?.trade_day||'—')+' · 与最后一天的实际持仓占比对照'">
    <Grid :rows="Object.entries<any>(targets?.journal.targets||{}).map(([code,v])=>({code,...v,current:amounts.find(a=>a.code===code)?.weight||0}))" :cols="{code:'证券',pool:'资产池',weight:'目标比例',current:'持仓比例',diff:'差额',score:'得分'}" :format="{...nameFormat,current:v=>pct(v),diff:(_,r)=>pct(r.weight-r.current,2,true)}"/>
   </Panel>
  </template>
  <template v-if="view==='trades'">
   <Panel title="模拟成交">
    <Grid :rows="changes.slice().reverse()" :cols="{date:'日期',signal:'信号日',code:'证券',qty:'成交量',price:'模拟价格',amount:'金额',fees:'税费',slippage:'滑点',cash:'成交后现金'}" :format="nameFormat" exportName="模拟成交"/>
   </Panel>
   <Panel title="未成交与撤单"><Grid :rows="rejected.slice().reverse()" :cols="{date:'日期',signal:'信号日',code:'证券',qty:'未成交量',reason:'原因'}" :format="nameFormat"/></Panel>
  </template>
  <Panel v-if="view==='book'&&cashLedger.length" title="股息应收与转入" hint="除息日按当时持股数量记应收。已卖出也保留，核对支付日和来源后，在收盘结算时转入模拟现金。">
   <Grid :rows="cashLedger" :size="6" :cols="{state:'当前状态',code:'证券',ex_date:'除息日',quantity:'权益股数',rate:'每股税前',amount:'应计金额',due:'来源支付日',confirmed_on:'后补核对日',posted:'转入现金日',source:'支付依据'}"
    :format="{...nameFormat,quantity:v=>v==null?'—':num(v,0),rate:v=>v==null?'—':num(v,7),source:v=>v?short(v,24):'—'}" exportName="模拟股息台账"/>
   <p class="sub mt">核对日仅标记后补证据。转入不再产生收益，下一交易日才能使用。历史账本缺少事件标识时保留原记录。</p>
  </Panel>
  <Panel v-if="view==='book'" title="日终账本">
   <Grid :rows="journal.slice().reverse().map(x=>({...x.journal.day,version:x.version}))" :cols="{date:'交易日',equity:'权益',cash:'现金',pnl:'损益',holdings:'持仓数',turnover:'换手',receivable:'应收',version:'行情版'}" :format="{...nameFormat,version:v=>short(v),equity:v=>num(v),turnover:v=>pct(v)}" exportName="模拟日终账本" :tone="{pnl:toned}"/>
  </Panel>
  <template v-if="view==='history'">
   <Panel title="账户操作与结算记录"><Grid :rows="detail.events" :cols="{event_at:'记录时间',effective_after:'基于估值日',action:'操作',revision:'账本版',context:'详情'}" :format="{event_at:v=>dt(v,true),action:v=>statusMap[v]||v,context:v=>v.reason||JSON.stringify(v)}"/></Panel>
   <Panel title="建账时的策略配置" :hint="strategyInfo(row)"><pre>{{JSON.stringify(row.spec,null,2)}}</pre></Panel>
  </template>
  <PaperLinks v-if="view==='report'" :subject="id"/>
 </template>
 <Blank v-else-if="!list.length" title="暂无模拟账户" detail="先运行策略回测，再选择要试运行的策略。初始资金与成交规则继承自所选实验。"><button @click="go('lab','history')">查看研究记录</button></Blank>
 <Blank v-else title="正在读取日终账本"/>
 <div class="veil center" v-if="modal" @click.self="modal=''">
  <div class="dialog stack">
   <h2>{{statusMap[modal]}} · {{row.name}}</h2>
   <div class="callout caution">{{controlInfo[modal]}}</div>
   <label>操作原因<textarea rows="3" maxlength="350" v-model="reason" placeholder="填写原因，保存到账户状态记录"></textarea></label>
   <div class="tool"><button @click="modal=''">返回</button><button class="primary" :disabled="!owner||!reason.trim()||busy" @click="guard(control)">确认{{statusMap[modal]}}</button></div>
  </div>
 </div>
</div>
</template>
<style>
@media print{
 .sidebar,.topbar,.actionRow,.tabs,.tool,.toast,.footline button{display:none!important}
 .workspace{margin:0!important}.content{padding:0}.panel,.stat,table{break-inside:avoid;print-color-adjust:exact}
 .accounts .tableScroll{max-height:initial;overflow:visible}
 html,body{print-color-adjust:exact}
}
</style>
