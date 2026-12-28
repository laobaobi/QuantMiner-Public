<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {ArrowUpRight,ArrowRight,Plus,GripVertical,LayoutGrid,Maximize2,X,Check,ShieldAlert,Activity,Database,BookOpenText,Boxes,ChevronRight} from 'lucide-vue-next'
import {root,go,active,daily,recent,owner,guard,inspect,short,num,pct,toned,dt,compact,bytes,storage,clone,snapshot,tradingDay,complete,selectResult,api,alias,pools,titleOf,state,taskId,fetchResult} from '../client'
import {line,area,spark,ring,rise,fall,colors} from '../charts'
const types={all:'综合',portfolio:'投资',study:'研究',ops:'数据工程'}
const cards={curve:'回测曲线',breadth:'市场宽度',trials:'实验记录',health:'数据更新',sectors:'行业表现',portfolio:'模拟账户',resources:'系统资源',pools:'资产分布',pending:'模拟调仓',queue:'工作队列',risk:'风险提示'}
const presets={
 all:['curve','breadth','trials','health','sectors','portfolio','resources','pools'],
 portfolio:['portfolio','pending','risk','breadth','curve','sectors'],
 study:['curve','trials','queue','portfolio','breadth','risk'],
 ops:['health','resources','queue','pools','risk','trials']
}
const tab=ref(storage.get('home.tab','all')),editing=ref(false),drag=ref('')
const layout=ref(storage.get('home.layout',clone(presets)))
const widths=ref(storage.get('home.widths',{}))
const shown=computed<string[]>(()=>layout.value[tab.value]||presets.all)
const indexes=computed(()=>['000300.SH','000905.SH','000852.SH','399006.SZ'].map(id=>({id,...root.market.benchmarks?.[id]})))
const selected=ref(storage.get('home.selected',''))
const successful=computed(()=>complete.value.filter(j=>['backtest','portfolio'].includes(j.kind)))
const job=computed(()=>successful.value.find(j=>j.id===selected.value)||successful.value[0])
const report=ref<any>(),mode=ref('net'),busy=ref(false)
const account=ref(''),accountData=ref<any>()
const currentAccount=computed(()=>root.accounts.find(a=>a.id===account.value)||root.accounts[0])
const sys=computed(()=>root.status.system||{})
const breadth=computed(()=>root.market.breadth||{})
const vol=computed(()=>Math.max(1,breadth.value.up+breadth.value.flat+breadth.value.down))
const focused=computed(()=>[...(root.market.sectors||[])].sort((a,b)=>b.change-a.change))
const marketAlert=computed(()=>Object.entries(root.data.quality?.counts||{}).filter(([k])=>!['suspended','not_listed'].includes(k)))
const latest=computed(()=>root.data.receipts?.[0])
const presetWidth=(id:string)=>widths.value[tab.value+'-'+id]||(['curve','trials','sectors','resources','risk','queue'].includes(id)?7:5)
function move(id:string){
 if(!drag.value||drag.value===id)return
 const copy=shown.value.filter(k=>k!==drag.value)
 copy.splice(copy.indexOf(id),0,drag.value)
 layout.value[tab.value]=copy
 drag.value=''
}
function size(id:string){
 const map={5:7,7:12,12:5}
 widths.value[tab.value+'-'+id]=map[presetWidth(id)]||5
}
function commit(){
 storage.set('home.layout',layout.value);storage.set('home.widths',widths.value);editing.value=false
}
watch(tab,s=>storage.set('home.tab',s))
watch(()=>job.value?.id,id=>guard(async()=>{
 if(!id)return
 selected.value=id
 storage.set('home.selected',id)
 busy.value=true
 try{
  const next=await fetchResult(id)
  if(id===job.value?.id)report.value=next
 }finally{busy.value=false}
}),{immediate:true})
watch(()=>[currentAccount.value?.id,currentAccount.value?.revision].join(':'),()=>guard(async()=>{
 const id=currentAccount.value?.id
 if(!id){accountData.value=undefined;return}
 account.value=id
 const next=await api('paper/'+id)
 if(currentAccount.value?.id===id)accountData.value=next
}),{immediate:true})
const curve=computed(()=>{
 const d=report.value?.daily||[],dates=d.map(x=>x.date)
 return mode.value==='pnl'?area(dates,d.map(x=>x.cumulative),'累计净盈亏','元'):
 line(dates,[{name:'策略净收益',data:d.map(x=>x.net)},{name:alias(report.value?.spec?.benchmark)+' · 价格',data:d.map(x=>x.index_returns?.[report.value?.spec?.benchmark])}])
})
const alerts=computed(()=>[
 ...(recent.value?.state==='failed'?['最近一次完整日更未通过全局验收，研究仍按依赖检查。']:[]),
 ...root.jobs.filter(j=>j.state==='failed').slice(0,4).map(j=>titleOf(j)+' · '+j.error),
 ...root.accounts.filter(a=>a.book.stopped).map(a=>a.name+' 触发回撤限制')
])
</script>
<template>
<div class="stack home">
 <div class="pageHead">
  <div><h1>研究概览</h1><div class="sub">沪深市场 · {{tradingDay}} 收盘快照</div></div>
  <div class="tool"><Tabs small v-model="tab" :items="types"/>
   <button class="icon" title="自定义布局" @click="editing?commit():editing=true"><Check v-if="editing"/><LayoutGrid v-else/></button>
   <button class="primary" @click="go('lab','new')"><Plus/>新建实验</button>
  </div>
 </div>
 <Panel v-if="editing" title="自定义首页" hint="拖动卡片排序。切换卡片宽度，也可以移除暂时用不到的卡片。">
  <template #tools><button @click="layout[tab]=[...presets[tab]]">还原预设</button><button class="primary" @click="commit">保存布局</button></template>
  <div class="row wrap"><button class="sm" v-for="(name,k) in cards" :key="k" :disabled="shown.includes(k)" @click="layout[tab].push(k)"><Plus/>{{name}}</button></div>
 </Panel>
 <div class="rows four indexes" v-if="tab!=='ops'">
  <button v-for="x in indexes" :key="x.id" class="index" @click="go('market',x.id)">
   <div class="line"><b>{{x.name||x.id}}</b><small>{{x.id}}</small></div>
   <div class="row mt"><div><strong>{{num(x.close)}}</strong><div :class="toned(x.change)">{{pct(x.change,2,true)}}</div></div>
    <div class="grow"><Plot v-if="x.series" :option="spark(x.series.slice(-40).map(r=>r[1]),x.change>=0?rise:fall)" :height="47"/></div>
   </div>
  </button>
 </div>
 <div v-if="recent?.state==='failed'&&tab!=='portfolio'" class="callout caution">
  <ShieldAlert :size="16"/><span class="grow">最近交易日（{{dt(recent.start_date)}}）日更存在缺口。{{root.data.quality?.state==='passed'&&root.data.quality?.run===recent.receipt?'该次量价检查通过，涉及缺口的研究仍需单独核验。':'打开数据中心核对可用范围。'}}</span>
  <button class="link" @click="go('data','pipeline')">查看回执 <ArrowRight/></button>
 </div>
 <div class="cards">
  <div v-for="id in shown" :key="id" class="tile" :style="{'--span':presetWidth(id)}" :draggable="editing" @dragstart="drag=id" @dragover.prevent @drop.prevent="move(id)">
   <div class="line edit" v-if="editing"><GripVertical :size="15"/><span class="grow">{{cards[id]}}</span><button class="icon sm" @click="size(id)"><Maximize2/></button><button class="icon sm" @click="layout[tab]=shown.filter(k=>k!==id)"><X/></button></div>
   <Panel v-if="id==='curve'" title="回测表现" :hint="report?.summary?report.summary.start+' — '+report.summary.end+' · 历史模拟':'已完成的策略与组合'">
    <template #tools><Tabs small v-model="mode" :items="{net:'累计收益率',pnl:'累计净 PnL'}"/></template>
    <template v-if="report">
     <div class="line mb"><select v-model="selected" aria-label="展示的实验" style="max-width:72%;width:auto"><option v-for="j in successful" :value="j.id" :key="j.id">{{titleOf(j)}}</option></select>
      <button class="link" @click="selectResult(job.id)">完整报告 <ArrowUpRight/></button></div>
     <div class="line kpis">
      <div v-for="(n,k) in {return:'策略净收益',excess:'相对基准',max_drawdown:'最大回撤'}" :key="k"><small>{{n}}</small><b :class="toned(report.summary[k])">{{pct(report.summary[k],2,true)}}</b></div>
     </div>
     <Plot :option="curve" :height="222"/>
    </template>
    <Blank v-else :title="busy?'正在加载历史结果':'还没有已完成的回测'" detail="创建策略实验，在这里查看扣费后的净盈亏与大盘走势。"><button @click="go('lab','new')">新建实验</button></Blank>
   </Panel>
   <Panel v-if="id==='breadth'" title="市场宽度" hint="有成交且有前收盘价的沪深 A 股">
    <template #tools><button class="link" @click="go('market')">行情 <ChevronRight/></button></template>
    <div class="line"><p>上涨占比</p><span class="big up">{{pct(breadth.up/vol,1)}}</span></div>
    <div class="spread"><i v-for="(name,k) in {up:'上涨',flat:'平盘',down:'下跌'}" :key="k" :class="k" :style="{width:breadth[k]/vol*100+'%'}"/></div>
    <div class="line kpis"><div v-for="(name,k) in {up:'上涨',flat:'平盘',down:'下跌'}" :key="k"><small>{{name}}</small><b :class="k">{{num(breadth[k],0)}}</b></div></div>
    <hr><div class="line"><span class="dim">样本成交额</span><b>{{compact(breadth.amount)}}元</b></div>
    <div class="line mt"><span class="dim">最强行业</span><b>{{focused[0]?.name}} <span class="up">{{pct(focused[0]?.change,2,true)}}</span></b></div>
    <div class="line mt"><span class="dim">最弱行业</span><b>{{focused.at(-1)?.name}} <span class="down">{{pct(focused.at(-1)?.change,2,true)}}</span></b></div>
    <p class="sub mt">{{root.market.industry_source}}行业分类，按当日成分涨跌幅等权计算。</p>
   </Panel>

   <Panel v-if="id==='trials'" title="最近实验" hint="因子检验、策略回测和组合回测">
    <template #tools><button class="link" @click="go('lab','history')">全部记录 <ChevronRight/></button></template>
    <Grid :rows="complete.slice(0,6)" :cols="{title:'实验',created:'运行于',ret:'累计净收益',dd:'最大回撤'}" :format="{created:v=>dt(v),ret:(_,r)=>pct(r.summary.return),dd:(_,r)=>pct(r.summary.max_drawdown)}" :tone="{ret:(_,r)=>toned(r.summary.return)}" selectable @choose="r=>selectResult(r.id)">
     <template #title="{row}"><a>{{titleOf(row)}}</a></template>
    </Grid>
   </Panel>
   <Panel v-if="id==='health'" title="数据更新">
    <template #tools><button class="link" @click="go('data')">数据中心 <ChevronRight/></button></template>
    <div class="line"><span class="dim">研究数据截至</span><b>{{snapshot.as_of}}</b></div>
    <div class="line mt"><span class="dim">有成交证券</span><b>{{num(snapshot.traded,0)}} 只</b></div>
    <div class="line mt"><span class="dim">数据日量价检查</span><Tag v-if="root.data.quality?.state" :code="root.data.quality.state"/><small v-else>未找到正式回执</small></div>
    <div class="line mt"><span class="dim">最近调度 · {{dt(daily?.start_date)}}</span><Tag :code="daily?.state"/></div>
    <div class="line mt"><span class="dim">本版独立分区</span><b>{{num(snapshot.partitions,0)}} · {{bytes(snapshot.bytes)}}</b></div>
    <hr><div class="row wrap" v-if="latest"><Tag v-for="g in latest.groups" :key="g.name" :code="g.state">{{g.name}} · {{state(g.state)}}</Tag></div>
    <p class="sub mt">每日 19:30 由 Airflow 调度。研究版与日更状态分别核验。</p>
   </Panel>
   <Panel v-if="id==='sectors'" title="行业表现" :hint="root.market.industry_source+' · 当日等权涨跌幅'">
    <template #tools><button class="link" @click="go('market','sector')">全部行业 <ChevronRight/></button></template>
    <div class="sectorList">
     <button v-for="v in [...focused.slice(0,6),...focused.slice(-6)]" :key="v.name" @click="go('market','s-'+encodeURIComponent(v.name))" :class="toned(v.change)" :style="{background:(v.change>=0?'rgba(232,86,111,':'rgba(37,183,147,')+Math.min(.33,.07+Math.abs(v.change)*4)+')'}">
      <b>{{v.name}}</b><span>{{pct(v.change,2,true)}}</span>
     </button>
    </div>
   </Panel>
   <Panel v-if="id==='portfolio'" title="模拟账户" hint="日终结算 · 独立虚拟账本">
    <template #tools><button class="link" @click="go('account')">投资管理 <ChevronRight/></button></template>
    <template v-if="currentAccount">
      <div class="line"><select v-model="account" class="selectShort" aria-label="模拟账户"><option v-for="a in root.accounts" :key="a.id" :value="a.id">{{a.name}}</option></select><Tag :code="currentAccount.state"/></div>
      <div class="line mt"><span class="big">¥ {{num(currentAccount.book.equity)}}</span><b :class="toned(currentAccount.book.equity-currentAccount.spec.capital)">{{pct(currentAccount.book.equity/currentAccount.spec.capital-1,2,true)}}</b></div>
      <Plot v-if="accountData?.statements?.length>1" :option="area(accountData.statements.map(x=>x.trade_day),accountData.statements.map(x=>x.journal.day.cumulative),'累计净 PnL','元')" :height="140"/>
      <p class="sub mt">账本截至 {{currentAccount.book.date}} · {{Object.values(currentAccount.book.qty).filter((n:any)=>n>0).length}} 只持仓</p>
    </template>
    <Blank v-else title="还没有模拟账户" detail="在回测报告中确认策略和初始资金后，选择建立模拟账户。"><button @click="go('lab','history')">选择回测</button></Blank>
   </Panel>
   <Panel v-if="id==='resources'" title="云端资源">
    <template #tools><button class="link" @click="go('settings')">运行状态 <ChevronRight/></button></template>
    <div v-for="x in [{n:'CPU · '+sys.cpus+' vCPU',v:sys.cpu,d:'当前利用率'},{n:'运行内存',v:sys.memory?.percent,d:bytes(sys.memory?.available)+' 可用'},{n:'数据盘',v:sys.disk?.percent,d:bytes(sys.disk?.free)+' 可用'}]" :key="x.n" class="mb">
     <div class="line mb"><span>{{x.n}} <small>{{x.d}}</small></span><b>{{num(x.v,1)}}%</b></div>
     <div class="progress"><i :style="{width:x.v+'%'}"/></div>
    </div><span class="sub">研究进程 {{sys.workers?.length||0}} 个在线 · {{dt(sys.time,true)}}</span>
   </Panel>
   <Panel v-if="id==='pools'" title="当日资产分布" hint="日线有记录的证券，含停牌与未识别品种">
    <Plot :height="215" :option="ring(Object.entries(root.market.pools||{}).map(([k,v])=>({name:pools[k]+'  '+num(v,0),value:v})))"/>
   </Panel>
   <Panel v-if="id==='queue'" title="任务进度"><template #tools><button class="link" @click="inspect()">任务中心 <ChevronRight/></button></template>
    <div class="line mt" v-for="j in root.jobs.slice(0,6)" :key="j.id"><button class="link" @click="inspect(j.id)">{{titleOf(j)}}</button><Tag :code="j.state"/></div><Blank v-if="!root.jobs.length"/>
   </Panel>
   <Panel v-if="id==='pending'" title="待模拟成交"><div v-for="a in root.accounts" :key="a.id" class="line mb">
    <span>{{a.name}} <small>{{a.book.date}}</small></span><button class="link" @click="go('account',a.id)">{{Object.keys(a.book.pending).length}} 笔 <ChevronRight/></button>
   </div><Blank v-if="!root.accounts.length" title="暂无模拟调仓"/></Panel>
   <Panel v-if="id==='risk'" title="风险提示"><p v-for="msg in alerts" class="callout caution mt">{{msg}}</p><Blank v-if="!alerts.length" title="当前没有已记录的告警"/></Panel>
  </div>
 </div>
</div>
</template>
<style scoped>
.cards{display:flex;flex-wrap:wrap;gap:14px}
.tile{flex:1 1 calc(var(--span)/12 * (100% - 14px) - 1px);display:flex;flex-direction:column;min-width:0}
.tile>.panel{flex:1}
.edit{padding:6px 14px;background:#222f47;border-radius:8px;margin-bottom:5px;cursor:grab}
.index{display:block;text-align:left;padding:15px 18px;border:1px solid var(--line);border-radius:11px;min-width:0;background:var(--surface)}
.index strong,.big{font-size:23px;line-height:1.3;color:var(--text);font-weight:620}
.index b{font-size:14px}.index small{font-family:var(--mono)}
.index .row{gap:14px;margin-top:10px}
.kpis>div{display:grid;gap:2px}.kpis b{font-size:18px}
.spread{border-radius:5px;height:9px;display:flex;gap:3px;margin:24px 0 14px;overflow:hidden}
.spread i{background:currentColor}.flat{color:var(--dim)}
.sectorList{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px}
.sectorList button{display:grid;gap:3px;place-items:center;padding:10px 4px;border:1px solid transparent;background:none}
.sectorList b{font-size:13px;color:var(--text)}
@media(max-width:1080px){.tile{flex-basis:100%}}
@media(max-width:720px){.index{padding:11px}.index small{display:none}.index strong,.big{font-size:18px}.index .row{gap:7px}.sectorList{grid-template-columns:repeat(3,minmax(0,1fr))}}
</style>
