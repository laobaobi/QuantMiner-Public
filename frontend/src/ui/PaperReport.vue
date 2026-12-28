<script setup lang="ts">
import {computed,ref,shallowRef,watch} from 'vue'
import {Download,NotebookPen} from 'lucide-vue-next'
import {api,exportFile,guard,num,owner,pct,short,toned} from '../client'
import {linkNote} from '../experiments'
import {line} from '../charts'

const props=defineProps<{account:any}>()
const labels={day:'日报',week:'周报',month:'月报',quarter:'季报',year:'年报'}
const frequency=ref('month'),selected=ref(''),result=shallowRef<any>(),periods=ref<any[]>([])
const issue=ref(''),loading=ref(false),printing=ref(false)
const params=computed(()=>new URLSearchParams({id:props.account.id,revision:String(props.account.revision),
  frequency:frequency.value,...(selected.value?{until:selected.value}:{})}).toString())
const end=computed(()=>result.value?.last||selected.value)
const points=(v:any)=>v==null?'—':num(100*v)
const format={pnl:v=>num(v),contribution:points,weight:v=>pct(v),target:v=>pct(v),gap:points,
  qty:v=>num(v,0),value:v=>num(v),avg:v=>pct(v)}
const tones={pnl:toned,contribution:toned,gap:toned,avg:toned}
const curve=computed(()=>{
 const r=result.value
 if(!r)return {}
 const groups=[{name:'账户收益率',data:[0,...r.curve.map(x=>x.net)]}]
 if(r.market!=null)groups.push({name:r.benchmark_name,data:[0,...r.curve.map(x=>x.market)]})
 return line(['期初',...r.curve.map(x=>x.date)],groups,'%',true)
})
watch([frequency,()=>props.account.id,()=>props.account.revision],()=>{selected.value='';periods.value=[]},{flush:'sync'})
watch(params,async(q,_,cleanup)=>{
 let stale=false
 cleanup(()=>{stale=true})
 issue.value='';loading.value=true;result.value=null
 try{
   const next=await api('research/paper-report?'+q)
   if(!stale){periods.value=next.periods;result.value=next.report}
 }catch(e:any){if(!stale)issue.value=e?.message||'暂时无法读取报告'}
 finally{if(!stale)loading.value=false}
},{immediate:true})
async function download(){
 const r=result.value
 if(!r||printing.value)return
 const query=new URLSearchParams({id:r.id,revision:String(props.account.revision),
   frequency:r.type,until:r.last,proof:r.proof})
 printing.value=true
 try{
  const pdf=await api('research/paper-report.pdf?'+query.toString(),undefined,true)
  if(r.proof===result.value?.proof)exportFile(pdf,'QuantMiner-'+r.title+'-'+r.last+'-'+short(r.id,6)+'.pdf')
 }finally{printing.value=false}
}
</script>

<template>
 <div class="stack paper-review">
  <Panel title="模拟投资报告" hint="按实际结算日归集。起始和最新一期可能只覆盖部分交易日。">
   <div class="line wrap">
    <Tabs v-model="frequency" :items="labels"/>
    <select v-if="periods.length" class="selectShort" aria-label="自然报告期" :value="end" @change="e=>selected=(e.target as HTMLSelectElement).value">
     <option v-for="p in periods" :key="p.last" :value="p.last">{{p.period}} · {{p.days}} 个交易日</option>
    </select>
   </div>
   <div v-if="issue" class="callout caution mt">{{issue}}</div>
   <Blank v-else-if="loading" title="核对账本与各版同期指数"/>
   <template v-if="result">
    <div class="line wrap mt mb">
     <div>
      <h3>{{result.account}} · {{result.title}}</h3>
      <p class="sub">{{result.first}} 至 {{result.last}} · {{result.days}} 个账本日 · 仅模拟</p>
     </div>
     <div class="tool" v-if="owner">
      <button @click="linkNote(result.id,result.account+' · '+result.title+' '+result.last+' · '+short(result.proof,12),'note')"><NotebookPen/>记录本期复盘</button>
      <button class="primary" :disabled="printing" @click="guard(download)"><Download/>{{printing?'核对中…':'下载私有 PDF'}}</button>
     </div>
    </div>
    <div class="metrics compact">
      <Stat label="本期净损益 (元)" :value="num(result.pnl)" :tone="toned(result.pnl)" detail="已扣税费与滑点"/>
      <Stat label="账户收益率" :value="pct(result.return)" :tone="toned(result.return)" :detail="'盈利日占比 '+pct(result.positive)"/>
      <Stat :label="result.benchmark_name+' · 价格收益'" :value="pct(result.market)" :detail="result.benchmark"/>
      <Stat label="超额 (百分点)" :value="points(result.excess)" :tone="toned(result.excess)" detail="账户减同期指数"/>
      <Stat label="期内最大回撤" :value="pct(result.worst)" :detail="'期末回撤 '+pct(result.drawdown)"/>
    </div>
    <div v-if="result.missing_dates.length" class="callout caution mt">有 {{result.missing_dates.length}} 日缺少同期指数点位，本期不计算基准及超额收益。首个缺口 {{result.missing_dates[0]}}。</div>
    <Plot :option="curve" :height="250"/>
    <div class="line wrap"><small>同日使用相同快照的前后收盘价。共 {{result.versions}} 个版本，末版 {{short(result.version,10)}}。</small><small>核对码 {{short(result.proof,18)}}</small></div>
   </template>
  </Panel>
  <template v-if="result">
   <Panel title="资金与风险" :hint="'收益样本 '+result.sample_size+' 日。建账当天不计入收益样本。年化波动率使用 242 个交易日，单日不估计波动。'">
    <div class="metrics compact">
     <Stat label="期初权益" :value="num(result.anchor)"/><Stat label="期末权益" :value="num(result.equity)"/>
     <Stat label="可用现金" :value="num(result.cash)"/><Stat label="应收股息" :value="num(result.receivable)"/>
     <Stat label="年化波动率" :value="pct(result.volatility)"/>
    </div>
    <div class="row wrap mt"><Tag>{{result.positions}} 只持仓</Tag><Tag>期末仓位 {{pct(result.exposure)}}</Tag><Tag>最大单券 {{pct(result.concentration)}}</Tag><Tag>日均双边换手 {{pct(result.turnover)}}</Tag><Tag>成交 {{result.fills}} 笔</Tag><Tag>未成与撤单 {{result.rejected}} 条</Tag><Tag>税费 {{num(result.fees)}}</Tag><Tag>滑点 {{num(result.slippage)}}</Tag></div>
    <p v-if="result.dividend_flow" class="sub mt">股息对账 · 期初应收 {{num(result.dividend_flow.opening)}} 元 ＋ 新增 {{num(result.dividend_flow.accrued)}} 元 − 已转现金 {{num(result.dividend_flow.credited)}} 元 ＝ 期末应收 {{num(result.dividend_flow.closing)}} 元。本期后补确认 {{result.dividend_flow.confirmed}} 条，转入 {{result.dividend_flow.count}} 笔。</p>
    <p v-if="result.receivable||result.unknown_payment" class="callout caution mt">本期有 {{result.unknown_payment}} 条现金分红在除息时缺少支付依据。未到期或仍待核对的款项计入应收，不能用于买入。</p>
    <p v-if="result.halted" class="callout caution mt">期末已触发模拟账户回撤限制。</p>
   </Panel>
   <Panel title="损益来源" hint="按贡献绝对值排序。不同维度分解同一笔净盈亏，不能相加。各项贡献以期初权益为分母。">
    <div class="rows two">
     <div v-for="[name,rows] in [['资产池',result.groups],['证券',result.securities],['子策略',result.legs]].filter(([,v])=>v.length)" :key="name">
      <h4 class="mb">{{name}}贡献</h4>
      <Grid :rows="rows" :cols="{label:name,pnl:'净损益',contribution:'贡献 (百分点)'}" :format="format" :tone="tones" :size="6" :exportName="name+'贡献'"/>
     </div>
     <div>
      <h4 class="mb">市场环境</h4>
      <Grid :rows="result.conditions" :cols="{market:'基准当日',days:'交易日',avg:'账户日均收益'}" :tone="tones" :format="format" empty="尚无可比较的已结算收益"/>
      <p class="sub mt">按基准当天涨跌分组，仅供事后分析。{{result.unobserved_days?'缺失 '+result.unobserved_days+' 日。':''}}</p>
     </div>
    </div>
    <div v-if="result.shadow" class="callout mt">同期无观点模拟净损益 {{num(result.shadow.pnl)}} 元，当前账户与其差额 {{num(result.shadow.difference)}} 元。完整曲线见「账户对照」。</div>
   </Panel>
   <div class="rows two">
    <Panel title="期末持仓" :hint="result.last+' · 期末收盘估值'">
     <Grid :rows="result.held" :cols="{code:'证券',qty:'持有量',value:'市值',weight:'期末占比'}" :format="format" empty="无期末持仓" exportName="期末持仓"/>
    </Panel>
    <Panel title="期末模拟计划" hint="按目标与实际权重差绝对值排序。只看期末当日的收盘计划，不代表成交。">
     <Grid v-if="result.plan" :rows="result.plan" :cols="{code:'证券',weight:'持仓',target:'目标',gap:'差额 (百分点)'}" :format="format" :tone="tones" empty="期末没有持仓或目标" exportName="期末模拟目标"/>
     <Blank v-else title="期末没有新调仓目标"/>
    </Panel>
   </div>
  </template>
 </div>
</template>
<style scoped>
.paper-review{min-width:0}.rows>div{min-width:0}
h3{overflow-wrap:anywhere}.paper-review select{max-width:100%}
</style>
