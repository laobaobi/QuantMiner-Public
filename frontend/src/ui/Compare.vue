<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {GitCompareArrows,ArrowUp,ChartPie,Play} from 'lucide-vue-next'
import {root,complete,owner,api,guard,submit,num,pct,toned,short,selectResult,dt,alias,taskId,clone,benchmarks,save,go,say} from '../client'
import {compareList as ids,costs,optimizers} from '../experiments'
import {line} from '../charts'
import Costs from './Costs.vue'
import TargetDifferences from './TargetDifferences.vue'
const props=defineProps<{mix?:boolean}>()
const result=ref<any[]>(),curves=ref<any>(),settings=ref<any>({title:'跨策略资金配置',capital:1000000,costs:costs(),mode:'shared',budget_method:'fixed',window:60,every:20,anchor:.15,covariance:'shrink',max_weight:1,max_exposure:1,drawdown_stop:null})
const priority=ref(false)
const weights=ref<Record<string,number>>({}),busy=ref(false),mode=ref('summary')
const rows=computed(()=>complete.value.filter(j=>j.kind==='backtest'||!props.mix&&j.kind==='portfolio'))
const selected=computed(()=>ids.value.map(id=>rows.value.find(x=>x.id===id)).filter(Boolean))
const total=computed(()=>selected.value.reduce((sum,x)=>sum+Number(weights.value[x.id]||0),0))
const ready=computed(()=>selected.value.length===ids.value.length&&ids.value.length>=2&&ids.value.length<=8)
function distribute(){
 const n=selected.value.length
 weights.value=Object.fromEntries(selected.value.map((x,i)=>[x.id,(i===n-1?10000-(n-1)*Math.floor(10000/n):Math.floor(10000/n))/100]))
}
watch(()=>ids.value.join(),()=>{distribute();result.value=undefined;curves.value=undefined},{immediate:true})
function first(id:string){
 ids.value=[id,...ids.value.filter(k=>k!==id)]
}
function clean(){
 ids.value=selected.value.map(x=>x.id)
}
const cols={title:'实验',return:'净收益率',excess:'超额',max_drawdown:'最大回撤',sharpe:'夏普',win_rate:'盈利日占比',avg_win:'盈利日均涨幅',avg_holdings:'日均持仓',avg_turnover:'双边换手',cost:'成本'}
const format={return:v=>pct(v),excess:v=>pct(v),max_drawdown:v=>pct(v),win_rate:v=>pct(v),avg_win:v=>pct(v),avg_turnover:v=>pct(v),cost:v=>num(v),sharpe:v=>num(v),avg_holdings:v=>num(v,1)}
const difference=computed(()=>result.value?.flatMap((r,i)=>Object.entries<any>(r.difference).map(([key,value])=>({title:r.title,key,value}))).filter((_,i)=>i>=Object.keys(result.value[0].difference).length)||[])
const choices=computed(()=>result.value?.flatMap(r=>mode.value==='summary'?[{title:r.title,...r.summary}]:Object.entries<any>(r[mode.value]||{}).map(([bin,row])=>({title:r.title+' · '+bin,...row})))||[])
async function run(){
 busy.value=true
 try{
  if(props.mix){
    const d={...clone(settings.value),weights:Object.fromEntries(selected.value.map(x=>[x.id,Number(weights.value[x.id])/100]))}
    if(d.mode==='independent')Object.assign(d,{budget_method:'fixed',max_weight:1,max_exposure:1,drawdown_stop:null})
    if(priority.value&&d.mode==='shared')d.priority=selected.value.map(x=>x.id)
    await submit('portfolio',d)
  }else{
   const order=[...ids.value]
   const data=await api('compare',{ids:order})
   if(order.join()!==ids.value.join())return
   const series=data.map((r:any,i:number)=>({name:r.title+' · '+short(order[i],4),data:r.curve}))
   curves.value=line(data[0].dates,series,'%',true)
   result.value=data
  }
 }finally{busy.value=false}
}
</script>
<template>
<div class="stack">
 <Panel :title="mix?'组合策略预算':'多实验对比'" hint="选择 2 至 8 个同版本、同交易区间、同基准的回测。第一项用作收益差异归因的基线。">
  <template #tools><button @click="ids=[]">清空选择</button><span class="pill">{{ids.length}} / 8</span></template>
  <Grid :rows="rows" :cols="{checked:'选择',title:'实验名称',version:'研究版',range:'交易区间',return:'累计收益率',excess:'超额'}" :size="10"
    :format="{version:v=>short(v,8),range:(_,r)=>r.summary.start+' → '+r.summary.end,return:(_,r)=>pct(r.summary.return),excess:(_,r)=>pct(r.summary.excess)}">
   <template #checked="{row}"><input type="checkbox" :aria-label="'选择 '+row.title" v-model="ids" :value="row.id" :disabled="!ids.includes(row.id)&&ids.length>=8"></template>
   <template #title="{row}"><button class="link" @click="selectResult(row.id)">{{row.title}}</button></template>
  </Grid>
  <div class="callout mt" v-if="ids.length>selected.length">部分所选实验还未完成、已过期或类型不适用。<button class="link" @click="clean">仅保留可用项</button></div>
  <div v-if="selected.length"><hr>
   <div v-for="(j,i) in selected" class="line mb">
    <div class="row"><Tag :code="i?'':'primary'">{{i?'对照 '+i:'基线'}}</Tag><span>{{j.title}}</span><code>{{short(j.id,5)}}</code></div>
    <label v-if="mix" class="row">策略预算 (%)<input style="width:100px" type="number" min="0.01" max="100" step="0.01" v-model.number="weights[j.id]"></label>
    <button class="link" v-else-if="i>0" @click="first(j.id)"><ArrowUp/>用作基线</button>
   </div>
  </div>
  <div v-if="mix&&selected.length" class="line"><button @click="distribute">平均分配</button><b :class="{warn:Math.abs(100-total)>.00001}">合计 {{num(total)}}%</b></div>
  <div v-if="!mix" class="tool mt"><button class="primary" :disabled="busy||!ready" @click="guard(run)"><GitCompareArrows/>{{busy?'正在计算…':'比较实验'}}</button></div>
 </Panel>
 <Panel v-if="mix" title="组合回放规则" hint="读取策略历史目标并重新撮合，组合的资金和成本单独设置。">
  <div class="fields mb"><label>组合名称<input v-model="settings.title"></label><label>总资金 (元)<input type="number" v-model.number="settings.capital"></label>
   <label>资金模式<select v-model="settings.mode"><option value="shared">共享账户 · 合并目标</option><option value="independent">独立账户 · 分别计费</option></select></label></div>
  <label v-if="settings.mode==='shared'" class="check mb"><input type="checkbox" v-model="priority">部分成交按上方策略顺序优先分配，默认按净需求比例分配</label>
  <template v-if="settings.mode==='shared'">
    <div class="fields mb">
    <label>策略资金分配<select v-model="settings.budget_method"><option value="fixed">固定比例</option><option v-for="(label,key) in optimizers" :value="key">{{label}}</option></select></label>
    <label>证券权重上限 (%)<input type="number" min=".1" max="100" :value="settings.max_weight*100" @change="e=>settings.max_weight=Number((e.target as HTMLInputElement).value)/100"></label>
    <label>总仓位上限 (%)<input type="number" min=".1" max="100" :value="settings.max_exposure*100" @change="e=>settings.max_exposure=Number((e.target as HTMLInputElement).value)/100"></label>
    <label>组合回撤停止 (%)<input type="number" min=".1" max="100" placeholder="留空不触发" :value="settings.drawdown_stop?settings.drawdown_stop*100:''" @change="e=>settings.drawdown_stop=Number((e.target as HTMLInputElement).value)/100||null"></label>
    </div>
    <template v-if="settings.budget_method!=='fixed'">
      <div class="fields mb">
        <label>收益估计期 (交易日)<input type="number" v-model.number="settings.window" min="20" max="252"></label>
        <label>重配间隔 (交易日)<input type="number" v-model.number="settings.every" min="1" max="252"></label>
        <label>初始预算保留比例 (%)<input type="number" min="1" max="90" :value="settings.anchor*100" @change="e=>settings.anchor=Number((e.target as HTMLInputElement).value)/100"></label>
        <label>协方差估计<select v-model="settings.covariance"><option value="shrink">Ledoit–Wolf 收缩</option><option value="sample">样本协方差</option><option value="ewma">指数加权</option></select></label>
      </div>
      <p class="sub mb">先按初始比例运行，用已经结算的各策略损益估计风险。重配只影响之后的目标，不会修改历史成交。</p>
    </template>
  </template>
  <Costs :value="settings.costs"/>
  <div class="tool mt"><button class="primary" :disabled="busy||!ready||!owner||Math.abs(total-100)>1e-6" @click="guard(run)"><Play/>运行组合回测</button></div>
 </Panel>
 <template v-if="result&&!mix">
  <Panel title="累计净收益率" v-if="curves"><Plot :option="curves" :height="330"/></Panel>
  <Panel title="表现对照">
   <template #tools><Tabs small v-model="mode" :items="{summary:'总体',regimes:'环境',sensitivity:'成本'}"/></template>
   <Grid :cols="cols" :rows="choices" :format="format" :tone="{return:toned,excess:toned}" exportName="实验表现对照" empty="原实验未开启该专项测算"/>
  </Panel>
  <TargetDifferences :results="result"/>
  <Panel v-if="result[0].correlations?.length" title="策略净收益相关性" hint="对齐相同交易日的各份独立回测，使用扣费后的每日收益率。保留空仓日。少于 20 日或任一组波动为零时不估算。">
   <Grid :rows="result[0].correlations" :cols="{left:'实验 A',right:'实验 B',days:'共同交易日',corr:'相关系数'}" :format="{corr:v=>num(v,3)}" :size="5" exportName="策略净收益相关性"/>
  </Panel>
  <Panel title="相对基线的净收益差异" hint="各项为对照组减基线，按各自初始资金归一。加总后等于两组区间净收益率之差。">
   <Grid :rows="difference" :cols="{title:'实验',key:'来源',value:'差异 (百分点)'}" :format="{key:v=>({cost:'交易成本',unexplained:'未解释',stock:'A 股',equity:'股票 ETF',bond:'债券 ETF',gold:'黄金 ETF'})[v]||v,value:v=>num(v*100,4)}" :tone="{value:toned}"/>
  </Panel>
 </template>
</div>
</template>
