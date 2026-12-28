<script setup lang="ts">
import {ref,computed,watch,onMounted,nextTick} from 'vue'
import {Star,Search,ArrowLeft,ChartCandlestick,GitCompareArrows,ChartNoAxesCombined,ArrowRight,Trash2} from 'lucide-vue-next'
import {root,go,owner,guard,num,dt,pct,toned,compact,api,save,alias,pools,benchmarks,routeArg,tradingDay,complete,fetchResult,short,selectResult,say,symbols,snapshot,csv} from '../client'
import {line,candles,area,rise,fall} from '../charts'
import FundLinks from '../ui/FundLinks.vue'
const tabs={all:'市场全景',sector:'行业热力',etf:'ETF 分析',watch:'我的自选',hold:'模拟持仓',compare:'证券对比'}
const tab=ref('all'),group=ref('stock'),sector=ref(''),filter=ref('')
const watchlist=ref<any>(),selected=ref(''),interval=ref('1d'),mark=ref(''),fetched=ref<any[]>([])
const details=ref<any>({}),history=ref<any>(),loading=ref(false),bars=ref<any[]>([]),section=ref('bars')
const picked=ref<string[]>([]),compared=ref<any>(),tableSection=ref('all')
const options=computed(()=>({...Object.fromEntries(Object.entries(pools).filter(([k])=>!['stock','unknown'].includes(k))),pending_etf:'待核 ETF'}))
const pendingEtf=(r:any)=>r.kind==='etf'&&r.pool==='unknown'
const regionLabel=(v:string)=>({mainland:'内地',mixed_cn_hk:'沪港深范围',mixed_cn_hk_hint:'沪港深（同码参考）',hk_connect:'港股通',hk:'香港',us_market:'美股',cross_border:'跨境'}[v]||'未标注')
const sourceFilter=(v:string)=>({eligible:'通过',unverified:'未核验',excluded:'源规则排除'}[v]||'未知')
const classBasis=(v:string)=>({category_mapping:'分类映射',index_or_name_rule:'指数或简称规则',report_20260720:'专项材料'}[v]||'待核')
const exchangeClass=(r:any)=>r.investment_category||(r.subclass?'上交所子类 '+r.subclass:'未标注')
const codes=computed(()=>watchlist.value?.body?.symbols||[])
const source=computed(()=>root.market?.data||[])
const holding=computed(()=>new Set(root.accounts.flatMap(a=>Object.keys(a.book.qty).filter(k=>a.book.qty[k]>0))))
const sectors=computed(()=>[...(root.market.sectors||[])].sort((a,b)=>b.change-a.change))
const searchAll=computed(()=>source.value.filter(r=>(r.name+r.symbol+(r.tracking||'')).toLowerCase().includes(filter.value.trim().toLowerCase())))
const pendingEtfCount=computed(()=>source.value.filter(pendingEtf).length)
const rows=computed(()=>searchAll.value.filter(r=>{
 if(tab.value==='etf'&&group.value==='pending_etf')return pendingEtf(r)
 if(tab.value==='watch')return codes.value.includes(r.symbol)
 if(tab.value==='hold')return holding.value.has(r.symbol)
 if(tab.value==='sector')return !sector.value?r.pool==='stock':r.sector===sector.value
 if(tab.value==='compare'||filter.value.trim()&&tab.value==='all')return true
 return r.pool===group.value
}))
const selectedInfo=computed<any>(()=>symbols.value.get(selected.value)||{symbol:selected.value,name:alias(selected.value),...root.market.benchmarks?.[selected.value]})
const idx=computed(()=>!!root.market.benchmarks?.[selected.value])
const reportChoices=computed(()=>complete.value.filter(j=>j.kind!=='evaluate'))
const badges=computed(()=>root.accounts.filter(a=>a.book.qty[selected.value]>0))
const execution=computed(()=>history.value?.trades?.filter(t=>t.code===selected.value)||[])
const marketCols=computed(()=>({
 symbol:'证券代码',name:'名称',close:'收盘价',change:'涨跌幅',amount:'成交额',volume:'成交量',...(tab.value==='etf'||!['stock','unknown'].includes(group.value)?{tracking:'跟踪标的',region:'敞口线索',...(group.value==='pending_etf'?{prior_category:'此前类别',investment_category:'当前类别'}:{})}:{sector:'所属行业',pe_ttm:'PE TTM',pb:'PB',total_mv:'总市值'}),status:'状态'
}))
function open(symbol:string){
 selected.value=symbol
 section.value='bars'
 interval.value='1d';price.value='raw';partial.value=false
 mark.value='';history.value=null
 if(routeArg.value!==symbol)go('market',symbol)
}
function back(){
 selected.value=''
 go('market',tab.value)
}
function sectorFocus(s:string){sector.value=s;tab.value='sector';filter.value=''}
function compareCode(symbol:string){
 if(picked.value.includes(symbol))picked.value=picked.value.filter(s=>s!==symbol)
 else if(picked.value.length<6)picked.value.push(symbol)
 else say('最多同时比较 6 只',true)
 compared.value=null
}
async function compare(){
 compared.value=await api('compare-symbols',{symbols:picked.value})
}
async function star(symbol:string){
 const list=codes.value.includes(symbol)?codes.value.filter(x=>x!==symbol):[symbol,...codes.value]
 watchlist.value=await save('watch',{title:'我的自选',symbols:list},watchlist.value)
}
const periods={'1m':'1 分钟','5m':'5 分钟','15m':'15 分钟','30m':'30 分钟','60m':'60 分钟','1d':'日线','1w':'周线','1mo':'月线','1q':'季线','1y':'年线'}
const spans:Record<string,number>={'1m':7,'5m':26,'15m':70,'30m':120,'60m':236,'1d':620,'1w':2910,'1mo':5500,'1q':5500,'1y':5500}
const quotes={raw:'不复权',hfq:'后复权',qfq:'前复权'}
const price=ref('raw'),partial=ref(false)
const canMark=computed(()=>!idx.value&&interval.value==='1d'&&price.value==='raw')
const derived=computed(()=>!['1m','5m','1d'].includes(interval.value))
const unfinished=computed(()=>bars.value.filter(r=>r.complete===false).length)
const quoteNote=computed(()=>{
 if(idx.value)return '指数日线 · MA 5 / 20 / 60'
 const items=[price.value==='qfq'?'前复权以区间末价为准':quotes[price.value],periods[interval.value], '最多 360 根']
 if(derived.value)items.push(interval.value.endsWith('m')?'五分钟聚合，午休分段':'日线聚合')
 else if(interval.value.endsWith('m'))items.push('按实际入库显示')
 if(derived.value)items.push(partial.value?'含不完整区间 '+unfinished.value+' 根':'仅完整区间')
 return items.join(' · ')
})
function exportBars(){
 const rows=bars.value
 if(!rows.length)return
 const names=Object.keys(rows[0]).filter(k=>k!=='stamp'||idx.value)
 csv(names,rows.map(r=>names.map(k=>r[k])),[selected.value,interval.value,price.value,tradingDay.value,short(snapshot.value.version,8)].join('_'))
}
let serial=0
async function load(){
 const turn=++serial
 const code=selected.value,period=interval.value,mode=price.value,end=tradingDay.value,version=snapshot.value.version
 bars.value=[]
 if(!code||!version||!end){loading.value=false;return}
 loading.value=true
 try{
  if(idx.value){
   const data=await api('bars?symbol='+encodeURIComponent(code)+'&interval=idx&limit=360')
   if(turn===serial)bars.value=data
   return
  }
  const span=spans[period],scope=period==='1m'?170:period.endsWith('m')?880:5500
  for(const days of new Set([span,Math.max(span,scope)])){
   const start=new Date(Date.parse(end)-days*86400000).toISOString().slice(0,10)
   const query={symbols:[code],start,end,version,interval:period,price:mode,
     partial:derived.value&&partial.value,page_size:360,last:360}
   const data=await api('series?q='+encodeURIComponent(JSON.stringify(query)))
   if(turn!==serial)return
   if(data.meta.version!==version)throw Error('行情版本已切换，请刷新')
   if(data.data.length||days>=scope){
    bars.value=data.data.map(r=>({...r,stamp:r.bar_end||r.trade_date}))
    break
   }
  }
 }catch(e){if(turn===serial)throw e}
 finally{if(turn===serial)loading.value=false}
}
async function extra(){
 details.value={}
 const code=selected.value,version=snapshot.value.version
 if(!code||idx.value||!version)return
 const r=await api('security?symbol='+encodeURIComponent(code))
 if(code!==selected.value||version!==snapshot.value.version)return
 if(r.version!==version)throw Error('证券档案版本已切换，请刷新')
 details.value=r
}
watch([selected,interval,price,partial,()=>snapshot.value.version],()=>guard(load))
watch([selected,()=>snapshot.value.version],()=>guard(extra))
watch(mark,id=>guard(async()=>{
 history.value=null
 if(!id)return
 const doc=await fetchResult(id)
 if(id===mark.value)history.value=doc
}))
watch(tab,v=>{
 filter.value=''
 if(v==='etf'&&!options.value[group.value])group.value='equity'
 if(v==='all')group.value='stock'
})
watch(routeArg,v=>{
 if(/^\d{6}\.(SH|SZ)$/.test(v))open(v)
 else{
  selected.value=''
  if(v.startsWith('pool-')){tab.value='all';nextTick(()=>group.value=v.slice(5))}
  else if(v.startsWith('s-'))sectorFocus(decodeURIComponent(v.slice(2)))
  else if(tabs[v])tab.value=v
 }
},{immediate:true})
onMounted(()=>guard(async()=>watchlist.value=(await api('records/watch'))[0]))
</script>
<template>
<div class="stack">
 <template v-if="!selected">
  <div class="pageHead">
   <div><h1>市场行情</h1><div class="sub">{{tradingDay}} 收盘 · 研究快照行情，未接入实时推送</div></div>
   <div class="tool"><button v-if="picked.length" @click="tab='compare'"><GitCompareArrows/>证券对比 ({{picked.length}})</button>
   <input v-model="filter" class="selectShort" type="search" placeholder="代码、名称、跟踪标的"></div>
  </div>
  <Tabs v-model="tab" :items="tabs"/>
  <template v-if="tab==='all'">
   <div class="rows four">
    <button class="idx" v-for="([k,x]) in Object.entries<any>(root.market.benchmarks||{}).filter(([k])=>benchmarks[k])" @click="open(k)">
     <span class="grow">{{x.name}}</span><b>{{num(x.close)}}</b><span :class="toned(x.change)">{{pct(x.change,2,true)}}</span>
    </button>
   </div>
  </template>
  <Panel v-if="tab==='sector'" title="沪深行业热力" hint="东方财富快照 · 成交股票等权 · 点击行业筛选下面的证券列表">
   <div class="heatmap"><button v-for="r in sectors" @click="sector=sector===r.name?'':r.name" :class="{on:sector===r.name}" :style="{background:(r.change>=0?'rgba(235,85,103,':'rgba(45,189,151,')+Math.min(.64,.1+Math.abs(r.change)*9)+')'}">
    <b>{{r.name}}</b><small>{{num(r.total,0)}} 只</small><strong>{{pct(r.change,2,true)}}</strong></button></div>
  </Panel>
  <Panel v-if="tab==='etf'" title="按资产类型筛选" hint="沪深上市不限定底层资产地区。这里统计有日线的产品，含零成交。研究分池、来源筛选与当日交易状态分别核对。待核 ETF 不进动态股债金池。">
   <div class="row wrap"><button v-for="(n,k) in options" :class="{primary:k===group}" @click="group=String(k)">{{n}} · {{k==='pending_etf'?pendingEtfCount:root.market.pools[k]||0}}</button></div>
  </Panel>
  <Panel v-if="tab==='compare'" title="证券表现与相关性" hint="按共同有效交易日计算后复权相对收益，最多同时比较六只">
   <div class="row wrap"><button v-for="k in picked" @click="compareCode(k)">{{alias(k)}} ×</button><small v-if="!picked.length">在下方行情列表勾选对比标的</small>
    <button class="primary" @click="guard(compare)" :disabled="picked.length<2">开始对比</button></div>
   <template v-if="compared">
    <Plot :option="line(compared.dates,compared.series.map(r=>({name:alias(r.symbol),data:r.values})),'%',true)" :height="320"/>
    <Grid :rows="compared.matrix" :cols="{name:'收益相关性',...Object.fromEntries(picked.map(k=>[k,alias(k)]))}" :format="{name:v=>alias(v)}" />
    <p class="sub mt">共同观测 {{compared.dates.length}} 日，个别缺失日会被剔除。相关性基于共同日期的区间收益。</p>
   </template>
  </Panel>

  <Panel :title="(tab==='sector'&&sector?sector:tabs[tab])+' · '+num(rows.length,0)+' 只'" :hint="tab==='all'&&filter?'跨池检索结果':'点选行查看 K 线与证券详情'">
   <template #tools>
    <select v-model="group" v-if="tab==='all'&&!filter"><option v-for="(s,k) in pools" :value="k">{{s}}</option></select>
    <button v-if="tab==='sector'&&sector" @click="sector=''">全部行业</button>
   </template>
   <Grid :rows="rows" :cols="marketCols" :format="{region:regionLabel,close:v=>num(v,3),change:v=>pct(v,2,true),amount:v=>compact(v),volume:v=>compact(v),total_mv:v=>compact(v),pe_ttm:v=>num(v),pb:v=>num(v)}"
      :tone="{change:v=>toned(v)}" :size="20" selectable @choose="r=>open(r.symbol)" exportName="行情观察">
     <template #status="{row,value}"><Tag v-if="row.liquidation" code="review">清算事项</Tag><Tag v-else-if="row.risk_warning" code="review">风险警示</Tag><Tag v-else-if="row.volume===0&&value==='normal'" code="review">无成交</Tag><Tag v-else :code="value"/></template>
     <template #actions="{row}">
      <button class="icon sm" title="加入或移除自选" :disabled="!owner" :class="{warn:codes.includes(row.symbol)}" @click="guard(()=>star(row.symbol))"><Star :fill="codes.includes(row.symbol)?'currentColor':'none'"/></button>
      <button class="link" @click="compareCode(row.symbol)">{{picked.includes(row.symbol)?'移除':'对比'}}</button>
     </template>
   </Grid>
  </Panel>
 </template>
 <template v-else>
  <div class="pageHead">
   <div class="row"><button class="icon" @click="back" title="返回列表"><ArrowLeft/></button>
    <div><h1>{{selectedInfo.name}} <small class="mono">{{selected}}</small></h1><p class="sub">{{idx?'市场指数':pools[selectedInfo.pool]}} · {{selectedInfo.tracking||selectedInfo.sector||tradingDay}}</p></div>
   </div>
   <div class="tool" v-if="!idx">
    <button @click="guard(()=>star(selected))" :disabled="!owner"><Star :class="{warn:codes.includes(selected)}"/>{{codes.includes(selected)?'取消自选':'加入自选'}}</button>
    <button @click="compareCode(selected)"><GitCompareArrows/>{{picked.includes(selected)?'取消对比':'加入对比'}}</button>
    <button v-if="['stock','bond','gold','equity'].includes(selectedInfo.pool)" @click="go('lab','symbol-'+selected)" class="primary">带入实验 <ArrowRight/></button>
   </div>
  </div>
  <div class="metrics">
   <Stat label="收盘价" :value="num(selectedInfo.close,idx?2:3)"/>
   <Stat label="涨跌幅" :value="pct(selectedInfo.change,2,true)" :tone="toned(selectedInfo.change)"/>
   <Stat label="成交额" :value="compact(selectedInfo.amount??bars.at(-1)?.amount)"/>
   <Stat label="成交量" :value="compact(selectedInfo.volume??bars.at(-1)?.volume)"/>
   <Stat v-if="!idx" :label="selectedInfo.pool==='stock'?'市盈率 TTM':'最新单位净值'" :value="selectedInfo.pool==='stock'?num(selectedInfo.pe_ttm):num(details.nav?.[0]?.nav,4)" :detail="selectedInfo.pool==='stock'?'PB '+num(selectedInfo.pb):details.nav?.[0]?.nav_date"/>
  </div>
  <div v-if="selectedInfo.liquidation" class="callout caution lifecycle" style="display:block">
   <div class="line wrap">
    <b>清算事项 · {{selectedInfo.liquidation.halt}} 起停牌</b>
    <FundLinks :symbol="selected" :notice="selectedInfo.liquidation"/>
   </div>
   <p class="sub mt">{{selectedInfo.liquidation.published}} 公告列明清算起始日为 {{selectedInfo.liquidation.liquidation}}。<span v-if="selectedInfo.liquidation.distribution">计划发放日为 {{selectedInfo.liquidation.distribution}}，请另核到账。</span>原始行情状态 {{selectedInfo.status||'未标注'}}，当日成交量 {{num(selectedInfo.volume,0)}}。历史收盘价不能证明可以成交。</p>
  </div>
  <Panel v-if="selectedInfo.kind==='etf'" title="ETF 分类依据" hint="原生筛选由来源程序按自身规则给出。研究分池另按可见目录、类别或指数与简称规则判断。敞口仅为线索。">
   <div class="row wrap">
    <Tag>目录 {{selectedInfo.profile_date}} · {{exchangeClass(selectedInfo)}}</Tag>
    <Tag>跟踪代码 {{selectedInfo.tracking_index_code||'未标注'}}</Tag>
    <Tag>原生筛选 · {{sourceFilter(selectedInfo.eligibility_status)}}</Tag>
    <Tag>研究分池 · {{pendingEtf(selectedInfo)?'待核，未入池':pools[selectedInfo.pool]+(['cash','commodity'].includes(selectedInfo.pool)?'（仅展示）':'')}} · {{classBasis(selectedInfo.basis)}}</Tag>
    <Tag>敞口 · {{regionLabel(selectedInfo.region)}}</Tag>
   </div>
   <p class="sub mt" v-if="selectedInfo.tracking_hint">本产品未提供跟踪标的名称。同日目录中，相同跟踪代码对应「{{selectedInfo.tracking_hint}}」。仅作核对线索，不据此改变分池。</p>
   <p class="callout mt" v-if="selectedInfo.prior_category">{{selectedInfo.prior_date}} 同一跟踪代码的目录类别为「{{selectedInfo.prior_category}}」，当前为「{{exchangeClass(selectedInfo)}}」。保留两次记录，暂不据旧类别或简称归池。</p>
   <p class="sub mt" v-if="selectedInfo.strategy_tag==='gold_equity'">黄金产业股票归股票池，区别于黄金 ETF。</p>
  </Panel>
  <Panel title="价格与成交" :hint="quoteNote">
   <template #tools>
    <select class="selectShort" v-model="mark" v-if="canMark"><option value="">叠加回测成交</option><option v-for="j in reportChoices" :value="j.id">{{j.title}} · {{short(j.id,5)}}</option></select>
    <label v-if="derived" class="row sense"><input type="checkbox" v-model="partial">显示不完整区间</label>
    <select v-if="!idx" class="selectShort" aria-label="价格口径" v-model="price"><option v-for="(label,k) in quotes" :value="k">{{label}}</option></select>
    <button class="sm" @click="exportBars" :disabled="!bars.length">导出行情</button>
   </template>
   <Tabs v-if="!idx" small v-model="interval" :items="periods"/>
   <Plot v-if="!loading&&bars.length" :option="candles(bars,canMark?execution:[],idx?'指数':quotes[price])" :height="425"/>
   <Blank v-else :title="loading?'正在加载行情':'该证券暂无此周期记录'"/>
   <div class="footline" v-if="!loading"><span>{{String(bars[0]?.stamp||'').slice(0,16)}} — {{String(bars.at(-1)?.stamp||'').slice(0,16)}}</span><span v-if="bars.length">{{bars.length}} 根 · {{short(snapshot.version,8)}}</span><button v-if="mark&&canMark" class="link" @click="selectResult(mark)">历史回测 · 共 {{execution.length}} 笔成交</button></div>
  </Panel>
  <div v-if="badges.length" class="callout" style="flex-wrap:wrap;gap:8px;min-width:0"><span style="white-space:nowrap">模拟账户持有</span><button v-for="a in badges" :key="a.id" class="link" style="max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" @click="go('account',a.id)">{{a.name}} · {{num(a.book.qty[selected],0)}} 股 / 份</button></div>
  <Panel v-if="!idx" title="证券档案" :hint="'截至 '+(details.as_of||tradingDay)+' 上海日末。历史行可能晚于所属日采集。重建财报仅供查阅。'">
   <template #tools><Tabs small v-model="section" :items="selectedInfo.pool==='stock'?{bars:'估值历史',finance:'财务明细',news:'公告'}:{bars:'净值历史',news:'公告'}"/></template>
   <template v-if="section==='bars'">
    <Grid v-if="selectedInfo.pool==='stock'" :rows="details.values||[]" :cols="{trade_date:'交易日',collected_on:'采集日',pe_ttm:'PE TTM',pb:'PB',ps_ttm:'PS TTM',total_mv:'总市值',float_mv:'流通市值',total_mv_basis:'总市值依据',float_mv_basis:'流通市值依据',shares_as_of:'股本日',source:'来源'}" :format="{total_mv:v=>compact(v),float_mv:v=>compact(v)}"/>
    <Grid v-else :rows="details.nav||[]" :cols="{nav_date:'净值日',collected_on:'采集日',nav:'单位净值',source:'数据来源'}"/>
   </template>
   <Grid v-if="section==='finance'" :rows="details.finance||[]" :cols="{report_period:'报告期',statement_type:'表',item_code:'科目',item_value:'原值',announce_date:'公告日',available_on:'系统可见日',vintage_kind:'版本口径',observed_at:'观测日'}" :format="{observed_at:v=>dt(v,true)}" exportName="财务明细"/>
   <Grid v-if="section==='news'" :rows="details.news||[]" :cols="{announce_date:'公告日',available_on:'系统可见日',title:'公告标题',category:'类别',source:'来源'}">
    <template #title="{value,row}"><a v-if="/^https?:\/\//.test(row.url)" target="_blank" rel="noreferrer" :href="row.url">{{value}}</a><span v-else>{{value}}</span></template>
   </Grid>
  </Panel>
 </template>
</div>
</template>
<style scoped>
.idx{background:var(--surface);border-color:var(--line);border-radius:8px;font-size:12px;padding:12px;justify-content:space-between;min-width:0}
.idx .grow{text-align:left}
.heatmap{display:grid;gap:6px;grid-template-columns:repeat(auto-fit,minmax(117px,1fr))}
.heatmap button{display:grid;grid-template-columns:1fr auto;text-align:left;gap:3px;padding:10px;white-space:normal;border-color:transparent}
.heatmap strong{grid-column:1/-1;font-size:17px}.heatmap small{font-size:10px;color:#c5d0d9}.heatmap .on{border-color:#a6baff}
@media(max-width:820px){.idx{flex-wrap:wrap;font-size:11px;gap:4px}.idx .grow{width:100%;flex:auto}}
</style>
<style scoped>
.sense{font-size:12px;white-space:nowrap}
</style>
