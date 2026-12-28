<script setup lang="ts">
import {computed,ref,shallowRef,watch} from 'vue'
import {api,alias,benchmarks,go,money,num,pct,poolName,short,signed,toned} from '../client'
import {line} from '../charts'

const props=defineProps<{run:string,version:string,dates:string[],revision?:number}>()
const show=ref(props.revision==null),length=ref(60)
const through=ref(''),data=shallowRef<any>(),issue=ref(''),reload=ref(0)
const dimension=ref('pools'),onlyShared=ref(false)
const range=[20,60,120,242,0]
const snapshot=computed(()=>[props.run,props.version,props.revision,props.dates.at(-1)].join('/'))
watch(snapshot,()=>{
 through.value=props.dates.at(-1)||''
 dimension.value='pools'
 onlyShared.value=false
},{immediate:true,flush:'sync'})
watch([snapshot,show,length,through,reload],async(_,__,cleanup)=>{
 let stale=false
 cleanup(()=>{stale=true})
 data.value=null
 issue.value=''
 if(!show.value||!through.value)return
 const params=new URLSearchParams({id:props.run,version:props.version,until:through.value,window:String(length.value)})
 if(props.revision!=null)params.set('revision',String(props.revision))
 try{
  const next=await api('research/risk?'+params.toString())
  if(stale)return
  if(next.version!==props.version||next.revision!==props.revision||next.summary.last!==through.value)
   throw Error('复盘版本或截止日已变化，请刷新。')
  if(!next.strategies.rows.length)dimension.value='pools'
  data.value=next
 }catch(e:any){if(!stale)issue.value=e?.message||'复盘读取失败'}
},{immediate:true})
const summary=computed(()=>data.value?.summary)
const last=computed(()=>data.value?.concentration.at(-1))
const breakdown=computed(()=>data.value?.[dimension.value])
const multi=computed(()=>!!data.value?.strategies.rows.length)
const curve=computed(()=>{
 const days=data.value.concentration
 const series=[{name:'证券仓位',data:days.map(x=>x.invested)},{name:'前五大',data:days.map(x=>x.top5)},{name:'最大单券',data:days.map(x=>x.top1)}]
 if(multi.value)series.push({name:'多策略重叠',data:days.map(x=>x.overlap)})
 return line(days.map(x=>x.date),series,'%',true)
})
const positions=computed(()=>data.value?.holdings.filter(h=>!onlyShared.value||h.owners.length>1).map(h=>({
 ...h,name:alias(h.code),pool:poolName(h.group),owners:h.owners.map(o=>o.name+' '+pct(o.weight)).join(' / '),
 cap:h.above_target_cap?'超过目标上限':''
}))||[])
const positionColumns=computed(()=>({
 code:'证券',name:'当前名称',pool:'资产池',weight:'实持权重',value:'市值 (元)',
 ...(data.value?.target_at_close?{closing_target:'收盘新目标'}:{}),
 ...(multi.value?{owners:'策略及占组合权重'}:{}),
 ...(data.value?.cap!=null&&data.value.cap<1?{cap:'超限提示'}:{})
}))
const digits=(v:any)=>pct(v,2)
const fmt={
 pnl:(v:any)=>signed(v),weight:digits,value:(v:any)=>num(v),closing_target:digits,
 vol_contribution:(v:any)=>v==null?'—':signed(v*100,3),risk_share:(v:any)=>pct(v,2,true),
 corr:(v:any)=>num(v,3),return:digits,benchmark:digits,contribution:(v:any)=>signed(v)
}
</script>

<template>
<div class="stack" data-testid="risk-review">
 <Panel title="持仓与风险复盘" hint="按已结算的净损益和实际持仓回看。选择截止日后，所有计算只使用截至当日的记录。">
  <template #tools>
   <button v-if="revision!=null" @click="show=!show">{{show?'收起风险复盘':'展开风险复盘'}}</button>
   <template v-if="show">
    <label class="row">截止日
     <select v-model="through" aria-label="风险截止日">
      <option v-for="d in dates.slice().reverse()" :key="d" :value="d">{{d}}</option>
     </select>
    </label>
    <select v-model.number="length" aria-label="风险回看期">
     <option v-for="d in range" :value="d">{{d?'近 '+d+' 个交易日':'全部交易日'}}</option>
    </select>
   </template>
  </template>
  <p v-if="show&&issue" class="callout caution">{{issue}} <button class="link" @click="reload++">重试</button></p>
  <p v-else-if="show&&!data" class="sub">正在核对每日权益和持仓…</p>
  <template v-if="data">
   <div class="line mb">
    <span class="sub" data-testid="risk-range">{{summary.first}} 至 {{summary.last}} · 实际 {{summary.days}} 日 · {{benchmarks[data.reference]||data.reference}}</span>
    <code>{{short(data.settlement_version||data.version)}}</code>
   </div>
   <div class="metrics compact">
    <Stat label="区间净收益" :value="pct(summary.net,2,true)" :detail="'净损益 '+money(summary.pnl)" :tone="toned(summary.pnl)"/>
    <Stat label="区间基准" :value="pct(summary.benchmark,2,true)" :detail="'相关系数 '+num(summary.correlation,3)"/>
    <Stat label="市场 Beta" :value="num(summary.beta,3)" :detail="'年化跟踪误差 '+pct(summary.tracking)"/>
    <Stat label="年化波动率" :value="pct(summary.vol)" :detail="'区间最大回撤 '+pct(summary.worst_drawdown)"/>
    <Stat label="单日损失分位 · 95%" :value="pct(summary.var95)" detail="历史 VaR"/>
    <Stat label="最差 5% 平均损失" :value="pct(summary.es95)" detail="历史 ES"/>
   </div>
   <p v-if="summary.days<60" class="sub mt">{{summary.days<20?'未满 20 日，暂不显示波动率、相关性与风险贡献。':''}}未满 60 日，暂不显示尾部损失。</p>
   <p v-if="summary.benchmark==null" class="sub mt">结算版本缺少基准点位，该窗口不计算基准相关指标。</p>
   <details class="mt">
    <summary>计算说明与样本限制</summary>
    <p class="sub mt">年化按 242 个交易日换算。Beta 为组合与基准日收益的样本协方差除以基准方差。年化跟踪误差按两者日收益差的样本标准差换算。基准无波动时不估算 Beta。</p>
    <p class="sub mt">把每日净收益率取负作为损失率，正值表示亏损。VaR 取累计占比首次达到 95% 的损失率。ES 平均最差 5% 的观测，边界样本按所占比例计入。这些数值描述实际经历的样本，不能作为未来损失上限。</p>
    <p class="sub mt">回撤以窗口起点的日初权益为基准，只跟踪窗口内的高点。跨期比较时留意样本量、现金分红支付日和成交假设。</p>
   </details>
  </template>
 </Panel>
 <template v-if="data">
  <Panel title="持仓集中度" hint="单券跨策略合并后计算，分母为收盘总权益。重叠仓位只统计由两条及以上策略共同持有的证券，每只证券只计一次。">
   <div class="metrics compact">
    <Stat label="收盘持仓数" :value="num(last.count,0)" :detail="'证券仓位 '+pct(last.invested)"/>
    <Stat label="最大单券" :value="pct(last.top1)" :detail="data.holdings[0]?.code"/>
    <Stat label="前五大合计" :value="pct(last.top5)"/>
    <Stat label="等效持仓数" :value="num(last.effective,1)" detail="投资部分权重平方和的倒数"/>
    <Stat v-if="multi" label="多策略重叠" :value="pct(last.overlap)"/>
   </div>
   <div v-if="data.cap!=null&&data.cap<1" class="callout mt" :class="{caution:data.over_cap_days}">
    组合目标单券上限 {{pct(data.cap)}}。窗口内 {{data.over_cap_days}} 天存在实持超限，截止日 {{last.over_cap}} 只。价格变化、整手约束或未成交均可能造成差异。
   </div>
   <Plot v-if="summary.days>1" :option="curve" :height="252"/>
   <div class="line mb mt">
    <b>截至 {{through}} 的持仓</b>
    <label class="check" v-if="multi"><input type="checkbox" v-model="onlyShared">仅看重叠持仓</label>
   </div>
   <Grid :rows="positions" :cols="positionColumns" :size="6" :format="fmt" exportName="合并持仓" selectable @choose="p=>go('market',p.code)" empty="没有符合条件的收盘持仓"/>
   <p class="sub mt" v-if="data.target_at_close">收盘新目标用于后续委托。只列当前仍持有的证券，已退出目标的标的显示为 0%。</p>
  </Panel>
  <Panel title="实际波动贡献" hint="按每日各部分净损益除以组合日初权益拆解。同一笔组合风险分别按池和策略观察，两张表不能加在一起。">
   <template #tools><Tabs v-if="multi" v-model="dimension" small :items="{pools:'资产池',strategies:'子策略'}"/></template>
   <Grid :rows="breakdown.rows" :cols="{name:'来源',pnl:'期间净损益 (元)',weight:'期末证券仓位',vol_contribution:'年化波动贡献 (百分点)',risk_share:'波动贡献占比'}"
         :format="fmt" :tone="{pnl:toned}" exportName="实际波动贡献" empty="窗口内未持仓"/>
   <p class="sub mt">某部分对组合波动的贡献占比，等于该部分日收益贡献与组合日收益的协方差除以组合方差。负值表示该部分在样本内抵消了部分波动。波动为零时不计算占比。</p>
   <details v-if="breakdown.pairs.length" class="mt">
    <summary>每日收益贡献相关性</summary>
    <p class="sub mt mb">使用同一账户里的净损益贡献，包含未持仓日的零贡献，受资金配置影响。单独运行的策略收益相关性可在实验对比中查看。</p>
    <Grid :rows="breakdown.pairs" :cols="{left:'来源 A',right:'来源 B',corr:'相关系数',samples:'样本日数'}" :format="fmt" :size="6" exportName="收益贡献相关性"/>
   </details>
  </Panel>
  <Panel title="收益最低的交易日" hint="按日净收益率升序取前五个交易日。拖累最大的证券按当日合并净损益统计。">
   <Grid :rows="data.worst" :cols="{date:'交易日',return:'组合净收益',benchmark:'基准收益',pnl:'净损益 (元)',detractor:'最大拖累',contribution:'拖累金额 (元)'}" :format="fmt" :tone="{return:toned,pnl:toned}" exportName="收益最低的交易日"/>
  </Panel>
 </template>
</div>
</template>
