<script setup lang="ts">
import {ref,computed} from 'vue'
import LedgerReview from './LedgerReview.vue'
import {plannedViews,pureDraft} from '../experiments'
import {root,owner,go,toned,num,signed,pct,money,benchmarks,compact,alias,poolName,short} from '../client'
import {line,area,common,rise,blue,fall,colors} from '../charts'
const props=defineProps<{report:any,run?:string}>()
const s=computed(()=>props.report.summary)
const opinionInputs=computed(()=>plannedViews(props.report))
const days=computed(()=>props.report.daily||[])
const dates=computed(()=>days.value.map(d=>d.date))
const which=ref('pnl'),compare=ref(props.report.spec.benchmark),period=ref('regimes'),tradeTab=ref('trades'),selectedDay=ref('')
const available=computed(()=>Object.keys(days.value[0]?.index_returns||{}))
const plot=computed(()=>{
 const d=days.value,k=compare.value,t=dates.value
 if(which.value==='pnl')return area(t,d.map(x=>x.cumulative),'累计净 PnL · 元','元',colors[0],true)
 if(which.value==='nav')return line(t,[{name:'净收益率',data:d.map(x=>x.net)},{name:benchmarks[k],data:d.map(x=>x.index_returns[k])}],'%',true)
 if(which.value==='excess')return area(t,d.map(x=>x.net-x.index_returns[k]),'相对 '+benchmarks[k]+' 收益差','%',colors[1],true)
 if(which.value==='dd')return area(t,d.map(x=>x.drawdown),'回撤','%',rise,true)
 return line(t,[{name:'每日净盈亏',type:'bar',data:d.map(r=>({value:r.pnl,itemStyle:{color:r.pnl>0?rise:blue}}))}],'元',true)
})
const scatter=computed(()=>{
 const series=['win','loss'].map((k,i)=>({
   name:i?'亏损证券':'盈利证券',type:'scatter',symbol:'circle',itemStyle:{color:i?blue:rise,opacity:.83},
   data:days.value.flatMap((x,j)=>{
    const count=x[i?'losses':'wins'],rate=x['avg_'+k]
    return x.total>0&&count>0&&Number.isFinite(rate)?[[j,rate,count/x.total,count,x.total]]:[]
   }),
   symbolSize:(point:any)=>5+point[2]*13,
   tooltip:{formatter:(p:any)=>dates.value[p.value[0]]+'\n'+p.seriesName+'  '+p.value[3]+' / '+p.value[4]+'\n占比  '+pct(p.value[2])+'\n平均涨跌  '+pct(p.value[1])}
 }))
 const config:any=line(dates.value,series,'%',true)
 config.tooltip={...common.tooltip,trigger:'item'}
 return config
})
const periodRows=computed(()=>Object.entries(props.report[period.value]||{}).map(([k,v])=>({period:k,...(v as object)})))
const costs=computed(()=>['0.5','1','2'].filter(k=>props.report.sensitivity?.[k]).map(k=>({period:k+' 倍',...props.report.sensitivity[k]})))
const contributions=computed(()=>{
 const x=props.report.attribution
 return [...Object.entries(x.gross_by_pool).map(([k,v])=>({key:poolName(k)+' · 成本前',v})),{key:'交易费与滑点',v:x.cost},{key:'未解释差额',v:x.unexplained}]
})
const metricCols={period:'分类',days:'天数',return:'净收益率',benchmark:'大盘',excess:'超额 (百分点)',max_drawdown:'最大回撤',win_rate:'盈利日占比',avg_win:'盈利日均涨幅',avg_turnover:'日均换手',cost:'交易成本'}
const format={return:v=>pct(v),excess:v=>signed(v*100),benchmark:v=>pct(v),max_drawdown:v=>pct(v),win_rate:v=>pct(v),avg_win:v=>pct(v),avg_turnover:v=>pct(v),cost:v=>num(v)}
const columns={
 trades:{date:'成交日',time:'时间',signal:'信号日',code:'证券',requested:'委托量',qty:'成交量',reference_volume:'容量计算成交量',reference:'参考价',price:'成交价',amount:'成交额',commission:'佣金',tax:'卖出税',transfer:'过户费',slippage:'滑点',cash:'成交后现金'},
 positions:{date:'交易日',code:'证券',group:'分组',qty:'持有数量',price:'收盘',value:'市值',weight:'权重',pnl:'当日净盈亏',ret:'当日收益率',dividend:'股息',fees:'费用'},
 orders:{date:'信号日',code:'证券',weight:'目标权重',pool:'资产池',score:'模型得分'},
 rejected:{date:'日期',signal:'信号日',code:'证券',qty:'未成交量',reason:'未成交原因'},
 actions:{date:'入账依据日',code:'证券',kind:'权益事件',gross:'税前分红',payment:'到账日',evidence:'证据来源',status:'确认状态',before:'变动前',after:'变动后',original_date:'源事件日（如有跨日）',dividend_units:'拆分后计息份额',notice:'分红条款公告'},
 daily:{date:'交易日',equity:'权益',cash:'可用现金',receivable:'应收股息',pnl:'净盈亏',return:'净收益率',holdings:'持仓数',turnover:'换手率',drawdown:'回撤',regime:'市场环境'}
}
const identities=computed<any[]>(()=>props.report.universe?.code_changes||[])
const fields=computed(()=>{
 const cols=columns[tradeTab.value]
 if(!identities.value.length||!cols.code)return cols
 return Object.fromEntries(Object.entries(cols).flatMap(([key,title])=>
  key==='code'?[['exchange_code','当日代码'],['code','连续代码']]:[[key,title]]))
})
const rows=computed(()=>{
 const r=props.report
 const list=tradeTab.value==='orders'?r.decisions.flatMap(d=>Object.entries<any>(d.targets).map(([code,t])=>({date:d.date,code,...t}))):r[tradeTab.value]||[]
 const subset=selectedDay.value?list.filter(x=>x.date===selectedDay.value):list
 if(!identities.value.length||!columns[tradeTab.value].code)return subset
 const byCode=new Map(identities.value.map(i=>[i.key,i]))
 return subset.map(r=>{
  const id=byCode.get(r.code)
  return {...r,exchange_code:id&&r.date<id.change?id.former:r.code}
 })
})
const cashIssues=computed(()=>props.report.actions?.filter(x=>x.gross>0&&!x.payment)||[])
const budgetRows=computed(()=>(props.report.budgets||[]).flatMap(d=>Object.keys(d.weights).map(id=>({date:d.date,from:d.from,
  name:(props.report.strategies[id]?.title||id)+' · '+short(id,5),weight:d.weights[id],raw:d.raw?.[id],risk:d.risk?.[id],status:d.status}))))
const allocations=computed(()=>props.report.decisions?.flatMap(d=>Object.entries<any>(d.allocation?.pools||{}).map(([k,v])=>({
  date:d.date,pool:poolName(k),budget:d.allocation.budget[k],cash:d.allocation.cash,vol_scale:d.allocation.vol_scale,...v})))||[])
const netBySymbol=computed(()=>Object.entries(props.report.attribution.net_by_symbol).map(([code,x])=>({code,pnl:x})))
const fmt={qty:v=>num(v,0),pool:poolName,group:poolName,weight:v=>pct(v),ret:v=>pct(v),turnover:v=>pct(v),drawdown:v=>pct(v),return:v=>pct(v),amount:v=>num(v),pnl:v=>num(v),cash:v=>num(v),equity:v=>num(v),value:v=>num(v),fees:v=>num(v),commission:v=>num(v),slippage:v=>num(v)}
</script>
<template>
<div class="stack">
 <div class="metrics">
  <Stat label="累计净 PnL (元)" :value="num(s.pnl)" :tone="toned(s.pnl)" :detail="'期末权益 '+money(s.end_equity)"/>
  <Stat label="累计净收益率" :value="pct(s.return,2,true)" :tone="toned(s.return)" :detail="'年化 '+pct(s.annual)"/>
  <Stat :label="'净收益率差 · 对比'+benchmarks[report.spec.benchmark]" :value="signed(s.excess*100)" unit="个百分点" :tone="toned(s.excess)" :detail="'大盘收益 '+pct(s.benchmark,2,true)"/>
  <Stat label="最大回撤" :value="pct(s.max_drawdown)" :detail="'最长回撤 '+s.underwater_days+' 个交易日'"/>
 </div>
 <Panel title="回测曲线" :hint="s.start+' 至 '+s.end+' · '+s.days+' 个交易日 · 已计入模拟费用和滑点'">
  <template #tools>
   <select v-if="['nav','excess'].includes(which)" v-model="compare" aria-label="图表基准"><option v-for="k in available" :value="k">{{benchmarks[k]||k}}</option></select>
   <Tabs small v-model="which" :items="{pnl:'累计净 PnL',nav:'收益与大盘',excess:'超额',dd:'回撤',day:'每日盈亏'}"/>
  </template>
  <Plot :option="plot" :height="350"/>
  <p class="sub">区间内无分红再投资的价格指数作为基准。切换图表基准只改变图中对照，汇总指标仍使用实验配置。</p>
 </Panel>
 <div class="metrics compact">
  <Stat label="盈利日占比 · 全部交易日" :value="pct(s.win_rate)"/><Stat label="平均盈利日涨幅" :value="pct(s.avg_win)" tone="up"/>
  <Stat label="平均亏损日跌幅" :value="pct(s.avg_loss)" tone="blue"/><Stat label="盈亏比" :value="num(s.payoff)"/>
  <Stat label="夏普比率" :value="num(s.sharpe)"/><Stat label="年化波动率" :value="pct(s.volatility)"/>
 </div>
 <LedgerReview v-if="report.account_checks?.exceptions?.length" :issues="report.account_checks.exceptions" :run="run" :version="report.version"/>
 <div class="callout caution" v-if="report.account_checks?.pending_dividends||cashIssues.length">
  期末应收股息 {{money(days.at(-1)?.receivable)}}，已计入权益，尚不可用。
  <span v-if="report.account_checks?.scheduled_dividends">{{report.account_checks.scheduled_dividends}} 笔计划在期后到账。</span>
  <span v-if="cashIssues.length">{{cashIssues.length}} 笔缺少到账日。</span>
 </div>
 <p v-if="report.mix&&opinionInputs.length&&!report.shadow" class="callout mt">子策略带有观点。组合回放复用已生成的目标，未计算整套组合的无观点对照。要核对组合增量，请用各策略的纯量化对照按相同预算和费用另建组合，不能直接相加子策略的增量。</p>
 <Panel v-if="report.shadow" title="个人观点的影响" hint="同选券规则、初始资金和费率，分别计算含观点与不含观点的组合。差值为前者减后者，净损益已扣成本。回填只用于情景分析。">
   <template #tools><button v-if="owner&&!report.mix" class="sm" @click="pureDraft(report)">另建纯量化对照草稿</button></template>
   <div class="metrics compact">
    <Stat label="不含观点的净收益" :value="pct(report.shadow.summary.return)"/>
    <Stat label="净收益率差" :value="num((s.return-report.shadow.summary.return)*100)+' 个百分点'"/>
    <Stat label="最大回撤差" :value="num((s.max_drawdown-report.shadow.summary.max_drawdown)*100)+' 个百分点'" detail="正值表示回撤更浅"/>
    <Stat label="净盈亏差" :value="money(report.shadow.pnl_difference)" :tone="toned(report.shadow.pnl_difference)"/>
    <Stat label="额外成本" :value="money(report.shadow.extra_cost)" detail="已包含在净盈亏差内"/>
    <Stat label="不含观点的最大回撤" :value="pct(report.shadow.summary.max_drawdown)"/>
   </div>
   <p v-if="report.shadow.alerts" class="callout caution mt">无观点对照包含 {{report.shadow.alerts}} 项估值待核。请先检查权益事件和行情覆盖。</p>
   <Plot :option="line(dates,[{name:'纯量化',data:report.shadow.daily.map(x=>x.base)},{name:'含观点',data:report.shadow.daily.map(x=>x.adjusted)},{name:'差异',data:report.shadow.daily.map(x=>x.gap)}], '%',true)" :height="250"/>
 </Panel>
 <Panel v-if="budgetRows.length" title="策略资金重配" hint="原始解与初始预算按比例混合。实际资金分配用于之后的模拟订单。">
   <Grid :rows="budgetRows" :size="10" :cols="{date:'决策日',from:'开始估计',name:'策略',raw:'原始解',weight:'采用比例',risk:'原始风险贡献',status:'状态'}" :format="{raw:v=>pct(v),weight:v=>pct(v),risk:v=>pct(v)}" exportName="策略资金重配"/>
 </Panel>
 <Panel title="每日盈亏分布" hint="红点为盈利证券，蓝点为亏损证券。纵轴表示当天这组证券的平均涨跌幅。点越大，该组占比越高。分母含当日清仓、停牌沿用估值和持平证券。">
  <div class="metrics compact" v-if="s.exposed_days!=null">
   <Stat label="账户胜率 · 持仓日" :value="pct(s.exposed_win_rate)" :detail="'当日持有过证券的 '+num(s.exposed_days,0)+' 天中，账户净盈利的比例'"/>
   <Stat label="持仓证券胜率 · 按只日" :value="pct(s.security_win_rate)" :detail="'累计 '+num(s.security_days,0)+' 个证券日中，单只证券盈利的比例'"/>
  </div>
  <Plot :option="scatter" :height="265"/>
 </Panel>
 <div class="metrics compact">
  <Stat label="目标持仓数" :value="report.mix?'按子策略':s.target_count"/>
  <Stat label="日均持仓" :value="num(s.avg_holdings,1)" unit="只"/>
  <Stat label="日均双边换手" :value="pct(s.avg_turnover)"/>
  <Stat label="成交笔数" :value="num(s.trades,0)" :detail="'未成交或部分成交 '+num(s.unfilled,0)"/>
  <Stat label="交易成本 (元)" :value="num(s.cost)" :detail="'含滑点 '+num(s.slippage)+' 元'"/>
 </div>
 <div class="rows two">
  <Panel title="期末持仓数量"><Plot :option="area(dates,days.map(d=>d.holdings),'持有证券数','只',colors[1])" :height="184"/></Panel>
  <Panel title="双边换手率" hint="买卖成交额之和 / 日初权益"><Plot :option="line(dates,[{name:'换手率',type:'bar',data:days.map(d=>d.turnover)}])" :height="164"/></Panel>
 </div>
 <Panel title="分段表现" hint="市场状态以基准近 20 日收益超过 ±3% 划分。按该类交易日重新复合统计，跨日不连续。">
  <template #tools><Tabs v-model="period" small :items="{regimes:'市场环境',splits:'样本内外',years:'年度',months:'月度'}"/></template>
  <Grid :rows="periodRows" :cols="metricCols" :format="format" :tone="{return:toned,excess:toned}" exportName="分段表现"/>
  <p v-if="period==='splits'&&report.spec.model!=='rank'" class="sub">机器学习模型只在样本外回测，训练与验证得分见因子和模型页。</p>
 </Panel>
 <Panel v-if="costs.length" title="交易成本敏感性" hint="保留原信号，改变佣金、税、过户费、滑点与冲击假设并重新撮合。"><Grid :rows="costs" :cols="metricCols" :format="format" :tone="{return:toned,excess:toned}"/></Panel>
 <div class="rows two">
  <Panel title="收益归因" hint="各池成本前损益加上成本项，与账户净 PnL 对账。">
   <Grid :rows="contributions" :cols="{key:'来源',v:'贡献 (元)',ratio:'占初始资金'}" :format="{v:v=>num(v),ratio:(_,r)=>pct(r.v/report.spec.capital)}" :tone="{v:toned}"/>
  </Panel>
  <Panel title="证券净贡献" hint="已扣该证券的模拟费用与滑点">
   <Grid :rows="netBySymbol" :cols="{code:'代码',name:'当前名称',pnl:'贡献 (元)'}" :size="5" :format="{name:(_,r)=>alias(r.code),pnl:v=>num(v)}" :tone="{pnl:toned}" selectable @choose="r=>go('market',r.code)"/>
  </Panel>
 </div>
 <Panel v-if="allocations.length" title="分池配置与风险约束" hint="预算在个券上限与波动率约束之前计算。总现金比例含全部资产池的未分配资金。">
   <Grid :rows="allocations" :size="8" :cols="{date:'决策日',pool:'资产池',budget:'池预算',selected:'入选数',method:'权重方法',samples:'风险样本',annual_vol:'估计波动',vol_scale:'波动调整系数',cash:'组合总现金',status:'状态'}" :format="{budget:v=>pct(v),cash:v=>pct(v),annual_vol:v=>pct(v),vol_scale:v=>num(v,3)}" exportName="风险约束"/>
 </Panel>
 <Panel title="回放明细">
  <template #tools><select v-model="selectedDay" aria-label="明细交易日"><option value="">全部交易日</option><option v-for="d in dates.slice().reverse()" :value="d">{{d}}</option></select></template>
  <p class="sub mb" v-if="tradeTab==='actions'&&report.conventions?.dividend">{{report.conventions.dividend}}</p>
  <p v-if="tradeTab==='actions'&&report.actions?.some(r=>r.original_date)" class="sub mb">休市日折算在下一交易日处理，表中保留源事件日期。拆分与分红同期时按公告核对分红对应的份额。</p>
  <details v-if="identities.length" class="mb">
   <summary>历史换码 · {{identities.length}} 组，按同一只证券记账</summary>
   <p class="sub mt mb">当日代码按表中该行日期展示。连续代码用于查行情和归因，名称取当前名称。重叠日数含预热期，采用连续序列的量价，不将两份成交量相加。</p>
   <Grid :rows="identities" :cols="{former:'原代码',change:'生效日',key:'连续代码',overlap:'重叠交易日',volume_difference:'成交量不同的天数'}"/>
  </details>
  <Tabs class="mb" v-model="tradeTab" :items="{trades:'成交',positions:'每日持仓',orders:'调仓目标',rejected:'未成交',actions:'权益变动',daily:'每日账本'}"/>
  <Grid :rows="rows" :cols="fields" :format="fmt" :tone="{pnl:toned,ret:toned,return:toned}" :exportName="'回测-'+tradeTab">
   <template #code="{value}"><button class="link" @click="go('market',value)">{{value}} · {{alias(value)}}</button></template>
  </Grid>
 </Panel>
</div>
</template>
