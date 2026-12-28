<script setup lang="ts">
import {computed,watch,ref,onMounted} from 'vue'
import {Plus,Save,Play,FileCheck,ChevronDown,GitCompare,AlertTriangle,Grid2X2,Trash2,Clipboard,Table2} from 'lucide-vue-next'
import {root,tradingDay,snapshot,alias,owner,submit,api,guard,num,pct,short,pools,models,benchmarks,save,taskId,inspect,copy,clone,refresh,say,go} from '../client'
import {presets,preset,pool,poolTypes,weights,etfStart,scratch,compareList} from '../experiments'
import Training from './Training.vue'
import Factors from './Factors.vue'
import Costs from './Costs.vue'
const emit=defineEmits(['history'])
const spec=ref<any>(scratch.value||preset('market'))
const ready=ref<any>(),error=ref(''),busy=ref(false),viewbook=ref<any[]>([]),recipes=ref<any[]>([])
const limit=ref(false),factorSet=ref(''),viewId=ref(''),sweep=ref(false),parameter=ref('window'),scenarios=ref('10,20,40'),group=ref('stock')
const advanced=ref(false),draftJson=ref('')
const names=computed(()=>Object.keys(spec.value.pools))
const total=computed(()=>Object.values<any>(spec.value.pools).reduce((s:number,p)=>s+Number(p.budget),0))
const hasEtf=computed(()=>names.value.some(n=>n!=='stock'&&spec.value.pools[n].budget>0&&!spec.value.pools[n].declared))
const etfHint=computed(()=>!spec.value.version||spec.value.version===snapshot.value.version?etfStart():'')
const fixedEtf=computed(()=>names.value.some(n=>spec.value.pools[n].declared))
const warnings=computed(()=>{
 const f=spec.value
 const a=[]
 if(!f.title?.trim())a.push('请填写实验名称')
 if(Math.abs(total.value-1)>.0000001)a.push('各资产池预算之和必须等于 100%')
 if(!f.start||!f.end||f.start>=f.end)a.push('检查研究区间')
 if(hasEtf.value&&etfHint.value&&f.start<etfHint.value)a.push('ETF 目录参考起点 '+etfHint.value+'，不倒推当时成分')
 if(names.value.some(n=>f.pools[n].declared&&!f.pools[n].symbols?.length))a.push('自定义 ETF 分类必须填写证券代码')
 if(f.end>tradingDay.value)a.push('研究区间超出最新版本')
 if((f.model!=='rank'||f.tuning)&&!(f.start<f.train_end&&f.train_end<f.validation_end&&f.validation_end<f.end))a.push('请按顺序划分训练、验证与测试')
 if(f.tuning&&sweep.value)a.push('自动选参与手工多组对比请分开运行')
 if(['views','posterior'].includes(f.target_mode)&&!f.views?.length)a.push('观点调整需要至少一条观点')
 return a
})
function choose(key:string){
 spec.value=preset(key);group.value=Object.keys(spec.value.pools)[0];factorSet.value='';limit.value=false
}
function distribute(){
 const n=names.value.length
 names.value.forEach((k,i)=>spec.value.pools[k].budget=(i===n-1?100-(n-1)*Math.floor(100/n):Math.floor(100/n))/100)
}
function toggle(k:string){
 const target=spec.value.pools
 if(target[k]){
  if(names.value.length===1)return
  delete target[k]
  group.value=names.value[0]
 }else{target[k]=pool(0,k==='stock'?10:2);group.value=k}
 distribute()
}
function adjust(k:string,x:number){spec.value.pools[k].budget=+x/100}
const viewMode=computed(()=>['views','posterior'].includes(spec.value.target_mode))
const availableViews=computed(()=>viewbook.value.filter(v=>spec.value.pools[v.body.view.pool]&&
   (v.body.view.kind||'tilt')===(spec.value.target_mode==='posterior'?'annual_excess':'tilt')))
function limits(p:any,e:Event){
 const raw=(e.target as HTMLTextAreaElement).value
 if(!raw.trim()){p.allocations={};return}
 const parts=raw.split(/[\s,，]+/).filter(Boolean).map(s=>s.toUpperCase().split('='))
 if(parts.some(([code,v])=>!/^\d{6}\.(SH|SZ)$/.test(code)||!Number.isFinite(+v)||+v<0)){say('请填写证券代码和非负权重，如 510300.SH=2',true);return}
 p.allocations=Object.fromEntries(parts.map(([k,w])=>[k,+w]))
}
function addView(){
 const r=availableViews.value.find(v=>v.id===viewId.value)
 if(r&&!spec.value.views.some(x=>x.reference===r.id))spec.value.views.push({...clone(r.body.view),reference:r.id,note:(r.body.title+' · '+short(r.id,10)).slice(0,400)})
}
function loadRecipe(){
 if(factorSet.value)spec.value.factors=clone(recipes.value.find(r=>r.id===factorSet.value).body.factors)
}
function parseJson(){
 const next=JSON.parse(draftJson.value)
 if(!next.pools||!next.costs||!next.factors||!Object.keys(next.pools).length)throw Error('缺少完整配置')
 return api('preflight',next).then(()=>{spec.value=next;group.value=Object.keys(next.pools)[0];advanced.value=false;say('参数已载入')})
}
watch(spec,v=>{scratch.value=v;ready.value=null;error.value=''}, {deep:true,immediate:true})
watch(()=>spec.value.model,v=>{
 if(v!=='rank'&&!spec.value.train_end){
    const d=Date.parse(spec.value.start),days=Date.parse(spec.value.end)-d
    spec.value.train_end=new Date(d+days*.55).toISOString().slice(0,10)
    spec.value.validation_end=new Date(d+days*.75).toISOString().slice(0,10)
 }
})
function payload(){
 const p=clone(spec.value)
 for(const key of ['version','drawdown_stop','train_end','validation_end'])if(!p[key])p[key]=null
 if(!viewMode.value)p.views=[]
 return p
}
async function run(kind:string){
 busy.value=true;error.value=''
 try{
   const p=payload()
   ready.value=await api('preflight',p)
   if(kind==='preflight')return
   p.version=ready.value.version
   if(kind==='save'){
    await save('strategy',{title:p.title,spec:p,notes:'保存自实验配置',status:'testing'})
   }else if(kind==='batch'){
    const values=[...new Set(scenarios.value.split(/[,，\s]+/).filter(Boolean).map(Number))]
    if(values.length<2||values.length>8||values.some(x=>!Number.isFinite(x)))throw Error('请输入 2 至 8 个不同数值，用逗号分隔')
    const plans=values.map(x=>{
      const a=clone(p)
      if(parameter.value==='window')a.factors[0].window=x
      else if(parameter.value==='rebalance')a.rebalance=x
      else if(parameter.value==='slippage')a.costs.slippage_bps=x
      else if(parameter.value==='budget'){
       const remaining=1-a.pools[group.value].budget
       if(remaining<=0||x<=0||x>=100)throw Error('资金比例需在 0 至 100 之间，且至少有两个非零池')
       for(const k of names.value)if(k!==group.value)a.pools[k].budget*=(1-x/100)/remaining
       a.pools[group.value].budget=x/100
      }else a.pools[group.value].count=x
      a.title=a.title.slice(0,54)+' · '+parameter.value+' '+x
      return a
    })
    for(const item of plans)await api('preflight',item)
    const ids=[]
    for(const item of plans)ids.push((await api('jobs',{kind:'backtest',payload:item,request_id:taskId()})).id)
    compareList.value=ids
    say('已提交 '+ids.length+' 组实验。完成后可直接对比。')
    await refresh()
    emit('history')
   }else await submit(kind,p)
 }catch(e:any){error.value=e.message;say(e.message,true)}
 finally{busy.value=false}
}
onMounted(()=>guard(async()=>{
 group.value=names.value[0]
 limit.value=!!spec.value.drawdown_stop
 const [r,v]=await Promise.all([api('records/recipe'),api('records/view')])
 recipes.value=r;viewbook.value=v.data
}))
</script>
<template>
<div class="stack">
 <div class="line">
  <div class="row wrap"><span class="sub">快速载入</span><button v-for="(name,k) in presets" class="sm" @click="choose(k)">{{name}}</button></div>
  <button class="link" @click="advanced=!advanced;draftJson=JSON.stringify(payload(),null,2)">参数 JSON</button>
 </div>
 <Panel v-if="advanced" title="参数 JSON" hint="仅载入已登记的研究参数。自定义 Python 代码请在 VS Code 编辑。">
  <textarea rows="14" class="mono" spellcheck="false" v-model="draftJson"></textarea>
  <div class="tool mt"><button @click="copy(draftJson)"><Clipboard/>复制</button><button @click="guard(parseJson)" class="primary">检查并应用</button></div>
 </Panel>
 <div class="rows setup">
  <div class="stack">
  <Panel title="01　实验设置" hint="收盘后产生信号，最早在下一个交易日执行。">
   <div class="fields">
    <label style="grid-column:span 2">实验名称<input v-model.trim="spec.title" maxlength="80"></label>
    <label>初始资金 (元)<input type="number" v-model.number="spec.capital" min="1000" step="10000"></label>
    <label>大盘基准<select v-model="spec.benchmark"><option v-for="(v,k) in benchmarks" :value="k">{{v}}</option></select></label>
    <label>研究开始<input type="date" v-model="spec.start" :max="spec.end"></label>
    <label>研究结束<input type="date" v-model="spec.end" :max="tradingDay"></label>
    <label>调仓规则<select v-model="spec.period"><option value="sessions">固定间隔</option><option value="week">每周首个交易日</option><option value="month">每月首个交易日</option><option value="quarter">每季首个交易日</option></select></label>
    <label v-if="!spec.period||spec.period==='sessions'">调仓间隔 (交易日)<input type="number" v-model.number="spec.rebalance" min="1"></label>
    <label>因子预测期 (交易日)<input type="number" v-model.number="spec.horizon" min="1"></label>
   </div>
   <div class="line mt"><span class="sub">数据版本 {{spec.version?short(spec.version,12)+' · 固定':'提交时锁定最新研究版'}} </span>
    <button class="link" @click="spec.version=spec.version?null:snapshot.version">{{spec.version?'改用最新版':'固定当前版'}}</button></div>
  </Panel>
  <Panel title="02　选券与资金预算" hint="先确定每个资产池选哪几只、如何配权，再决定池与池之间分多少资金。">
   <template #tools><button class="link" @click="distribute">平均分配</button></template>
   <p class="sub mb" v-if="fixedEtf">目录首次可见前，固定 ETF 池别仅为你的假设，存在事后选样偏差。随后逐日核对，分类冲突、待核或目录过期的当天不入选。LOF 候选号段不可填入。</p>
   <div class="row wrap mb"><button v-for="k in poolTypes" @click="toggle(k)" :class="{primary:!!spec.pools[k]}" :disabled="names.length===1&&!!spec.pools[k]">{{spec.pools[k]?'✓':'+'}} {{pools[k]}}</button></div>
   <div class="allocation" v-for="(p,k) in spec.pools" :key="k">
    <div class="fields smaller">
     <label>{{pools[k]}} 预算 (%)<input type="number" step="0.1" :value="+(p.budget*100).toFixed(6)" @change="e=>adjust(String(k),+(e.target as HTMLInputElement).value)" min="0" max="100"></label>
     <label>持有数量<input type="number" min="1" max="200" v-model.number="p.count"></label>
     <label>池内权重<select v-model="p.weight"><option v-for="(v,key) in weights" :value="key" :disabled="key==='market_cap'&&k!=='stock'">{{v}}</option></select></label>
    </div>
    <details class="mt"><summary>筛选范围与独立因子 · {{p.declared?'自定义分类 · ':''}}{{p.symbols.length?p.symbols.length+' 只指定证券':'历史动态池'}} · {{p.factors.length?p.factors.length+' 个因子':'公共因子'}}</summary>
     <label v-if="k!=='stock'" class="check mt"><input type="checkbox" v-model="p.declared">采用固定 ETF 名单，允许在首个目录出现前按声明研究</label>
     <label>{{p.declared?'固定 ETF 代码（必填）':'指定证券，留空使用历史动态池'}}<textarea rows="2" :value="p.symbols.join(', ')" placeholder="600000.SH, 600036.SH" @change="e=>p.symbols=(e.target as HTMLInputElement).value.toUpperCase().split(/[，,\s]+/).filter(Boolean)"></textarea></label>
     <div class="fields smaller mt mb">
      <label>最低成交额 (元)<input type="number" v-model.number="p.min_amount" min="0"></label>
      <label>个券上限 (% 池内)<input type="number" step="0.1" :value="+(p.max_weight*100).toFixed(6)" min="0" max="100" @change="e=>p.max_weight=+(e.target as HTMLInputElement).value/100"></label>
      <label>保留缓冲名次<input type="number" min="0" max="30" v-model.number="p.retain"></label>
     </div>
     <label class="check mt mb"><input type="checkbox" v-model="p.require_full">要求池内满仓，数量或上限不足时停止</label>
     <label class="mb" v-if="['manual','risk_parity'].includes(p.weight)">证券权重或风险预算，按比例归一
       <textarea rows="2" placeholder="510300.SH=2, 510500.SH=1" :value="Object.entries(p.allocations||{}).map(([k,v])=>k+'='+v).join(', ')" @change="e=>limits(p,e)"></textarea>
     </label>
     <Factors :values="p.factors" optional/>
    </details>
   </div>
   <div v-if="hasEtf" class="callout mt"><span class="grow">{{etfHint?'ETF 目录参考起点 '+etfHint+'。':''}}选定版本按交易日核对完整采集日期，缺日沿用不超过 7 天，不向前回填。</span><button v-if="etfHint&&spec.start<etfHint" @click="spec.start=etfHint">调整起始日</button></div>
   <div class="fields mt">
    <label>跨池分配<select v-model="spec.target_mode" @change="spec.views=[];viewId=''"><option value="fixed">固定预算</option><option value="inverse_vol">预算按波动调整</option><option value="views">调整预算观点</option><option value="posterior">Black–Litterman 预期收益</option></select></label>
    <label>最高总仓位 (%)<input type="number" :value="+(spec.max_exposure*100).toFixed(6)" @change="e=>spec.max_exposure=+(e.target as HTMLInputElement).value/100"></label>
   </div>
   <template v-if="viewMode">
    <div class="row mt"><select v-model="viewId" class="grow"><option value="">从研究观点选择</option><option v-for="v in availableViews" :value="v.id">{{v.body.title}} · {{benchmarks[v.body.benchmark]}} · {{v.prospective?'前瞻':'回填'}} · {{short(v.id)}}</option></select><button :disabled="!viewId" @click="addView">添加观点</button><button @click="go('research','views')">登记</button></div>
    <div v-for="(v,i) in spec.views" class="line mt"><small>{{pools[v.pool]}} · {{v.start}} 至 {{v.end}} · {{v.kind==='annual_excess'?'年化超额':'幅度'}} {{pct(v.expected)}} · 置信度 {{pct(v.confidence)}} · {{v.note}}</small><button class="icon" @click="spec.views.splice(i,1)"><Trash2/></button></div>
    <p class="sub mt">{{spec.target_mode==='posterior'?'仅接收年化超额收益观点。用历史协方差和初始预算建立先验，风险厌恶系数 3，τ 为 0.05。':'按置信度与相对调整幅度改变预算。'}} 策略回测附固定预算对照。置信度为 0 时不参与调整，单池满仓时上调预算可能不改变仓位。观点仅在调仓信号日判断，期满不会撤销已有目标或委托。</p>
   </template>
  </Panel>

  <Panel title="03　因子与模型" hint="使用登记过的 Python 因子。截面排名模型使用权重，机器学习将每个因子作为独立特征。">
   <template #tools><select class="selectShort" v-model="factorSet" @change="loadRecipe"><option value="">载入因子组合</option><option v-for="r in recipes" :value="r.id">{{r.body.title}}</option></select></template>
   <Factors :values="spec.factors"/>
   <div class="line mt" v-if="spec.pools.stock">
    <label>估值口径
     <select :value="spec.valuation_knowledge||'reconstructed'" @change="spec.valuation_knowledge=($event.target as HTMLSelectElement).value">
      <option value="reconstructed">历史重建</option>
      <option value="observed">仅当日采集</option>
     </select>
    </label>
    <p class="sub grow">{{spec.valuation_knowledge==='observed'?'仅保留当日采集的估值，市值还需供应商直接报告。往年可能无样本。':'历史估值可能引用后续披露的股本及修订。'}} 适用于估值因子、市值中性化和市值加权。行情与复权仍按版本重建。</p>
   </div>
   <hr>
   <div class="fields">
    <label>研究模型<select v-model="spec.model"><option v-for="(v,k) in models" :value="k">{{v}}</option></select></label>
    <label>{{spec.model==='rank'?'样本内截止（可选）':'训练截止'}}<input type="date" v-model="spec.train_end" :max="spec.end"></label>
    <label v-if="spec.model!=='rank'||spec.validation_end||spec.tuning">验证截止<input type="date" v-model="spec.validation_end" :max="spec.end"></label>
    <label v-if="spec.model!=='rank'">重训间隔 (日，0 固定)<input type="number" v-model.number="spec.refit_days" min="0" max="504"></label>
   </div>
   <p v-if="spec.model!=='rank'" class="sub mt">按时间顺序训练和验证，成交回放只覆盖验证截止日之后的样本外阶段。仅用当时收益已知的训练标签。</p>
   <Training :value="spec"/>
  </Panel>
  <Panel title="04　成交与风险控制">
   <Costs :value="spec.costs"/>
   <details class="mt"><summary>组合风险估计与调仓容差</summary>
    <div class="fields mt">
      <label>风险估计期 (交易日)<input type="number" v-model.number="spec.risk_window" min="10" max="252"></label>
      <label>协方差估计<select v-model="spec.covariance"><option value="shrink">Ledoit–Wolf 收缩</option><option value="sample">样本协方差</option><option value="ewma">指数加权</option></select></label>
      <label>年化波动目标 (%)<input type="number" placeholder="不限制" :value="spec.vol_target?spec.vol_target*100:''" @change="e=>spec.vol_target=Number((e.target as HTMLInputElement).value)/100||null"></label>
      <label>不交易偏差 (%)<input type="number" min="0" max="50" :value="(spec.trade_band||0)*100" @change="e=>spec.trade_band=Number((e.target as HTMLInputElement).value)/100"></label>
    </div><p class="sub mt">低于容差的非清仓调仓跳过。目标波动率仅用于降低风险，不允许加杠杆。</p>
   </details>
   <hr>
   <div class="fields mb">
    <label>最短行情历史 (交易日)<input type="number" min="2" max="252" v-model.number="spec.min_history"></label>
    <label>组合回撤停止 (%)<input type="number" placeholder="留空不触发" :value="spec.drawdown_stop==null?'':+(100*spec.drawdown_stop).toFixed(6)" @change="e=>spec.drawdown_stop=(e.target as HTMLInputElement).value?+(e.target as HTMLInputElement).value/100:null"></label>
   </div>
   <div class="row wrap gap16">
    <label class="check" v-if="names.some(k=>k!=='stock')"><input type="checkbox" v-model="spec.confirmed_etf_status">仅接受明确可交易的 ETF</label>
    <label class="check"><input type="checkbox" v-model="spec.exclude_st">排除风险警示股票</label>
    <label class="check"><input type="checkbox" v-model="spec.sensitivity">成本敏感性 · 另跑 0.5 倍 / 2 倍</label>
   </div>
   <div v-if="names.some(k=>k!=='stock')" class="row mt">
    <label>ETF 研究价格
     <select data-testid="fund-signal" :value="spec.fund_signal||'unit'" @change="spec.fund_signal=($event.target as HTMLSelectElement).value">
      <option value="unit">份额复权 · 不含现金分红</option>
      <option value="gross">含息 · 假设税前再投资</option>
     </select>
    </label>
    <p class="sub grow">{{spec.fund_signal==='gross'?'现金分红按除息起首个成交收盘价计入研究价格，影响因子、收益标签和风险估计。':'仅按份额折算，现金除息会降低该日价格收益。'}} 撮合均用原价，分红先记应收，有支付证据才能转为现金。</p>
   </div>
   <p v-if="names.some(k=>k!=='stock')" class="sub mt">{{spec.confirmed_etf_status?'当日没有正常交易标记的 ETF 不参与选券和成交。历史可用样本可能很少。':'缺少状态时按有效日线及成交量判定。明确停牌的证券始终排除。'}}</p>
  </Panel>
  <Panel title="05　参数对照" hint="可选。每个参数值独立回放，固定相同数据输入。">
   <template #tools><el-switch v-model="sweep"/></template>
   <template v-if="sweep">
    <div class="fields">
      <label>变化参数<select v-model="parameter">
       <option value="window">公共首因子窗口</option><option value="rebalance">调仓间隔</option>
       <option value="count">池内持有数量</option><option v-if="names.length>1" value="budget">指定池预算 (%)</option>
       <option value="slippage">单边滑点 (bp)</option></select>
      </label>
      <label v-if="['count','budget'].includes(parameter)">目标资产池<select v-model="group"><option v-for="k in names" :value="k">{{pools[k]}}</option></select></label>
      <label>取值，逗号分隔<input v-model="scenarios"></label>
    </div>
    <p class="sub mt">每组 2 至 8 个取值。仅变化所选参数，指定池预算变化时其余池按比例缩放。请在独立样本上复核选择结果。</p>
   </template>
  </Panel>
  </div>
  <div class="stack summaryCol">
   <Panel title="提交前检查">
    <div class="stack">
     <div><div class="line"><small>预算合计</small><b :class="{warn:Math.abs(total-1)>1e-7}">{{pct(total,1)}}</b></div>
      <div class="bar"><i v-for="(p,k,i) in spec.pools" :style="{width:p.budget*100+'%',background:['#8299ff','#62c5e5','#48caaa','#e6b469'][i]}"/></div>
     </div>
     <div class="line" v-for="(p,k) in spec.pools"><small>{{pools[k]}} · {{p.count}} 只</small><b>{{pct(p.budget,1)}}</b></div>
     <div class="line"><small>资金上限</small><b>{{num(spec.capital*spec.max_exposure,0)}} 元</b></div>
     <div class="line"><small>回测引擎</small><span class="pill">vn.py Alpha</span></div>
     <div class="callout caution" v-for="w in warnings"><AlertTriangle :size="15"/>{{w}}</div>
     <div v-if="error" class="callout caution">{{error}}</div>
     <div v-if="ready" class="smallText">
      <b class="safe">依赖声明通过 · {{short(ready.version)}}</b>
      <p class="sub mt">历史预热 {{ready.lookback}} 日</p>
      <p class="sub">逻辑字段 {{ready.fields.join(' / ')}}</p>
      <p class="sub">数据表 {{ready.tables.join(' / ')}}</p>
      <p class="sub">{{ready.note}}</p>
     </div>
     <button @click="run('preflight')" :disabled="busy||warnings.length>0"><FileCheck/>检查数据依赖</button>
     <button @click="run('save')" :disabled="busy||!owner||warnings.length>0"><Save/>保存为策略模板</button>
     <button @click="run('evaluate')" :disabled="busy||!owner||warnings.length>0">仅检验因子</button>
     <button class="primary" :disabled="busy||!owner||warnings.length>0" @click="run(sweep?'batch':'backtest')"><Play/>{{busy?'提交中…':sweep?'批量回测':'运行回测'}}</button>
     <p class="sub">任务在云端执行。未归档结果保留 7 天。提交后可关闭页面，稍后在任务中心查看。</p>
    </div>
   </Panel>
  </div>
 </div>
</div>
</template>
<style scoped>
.setup{grid-template-columns:minmax(0,1fr) minmax(242px,285px);align-items:start}
.summaryCol{position:sticky;top:79px;max-height:calc(100vh - 95px);overflow:auto}
.allocation{background:#111724;border-radius:9px;padding:13px;margin:9px 0 0;border:1px solid var(--hair)}
.allocation summary{font-size:12px}
.bar{display:flex;overflow:hidden;gap:3px;border-radius:5px;height:8px;background:#28344a;margin-top:10px}
@media(max-width:1030px){.setup{grid-template-columns:minmax(0,1fr)}.summaryCol{position:static;max-height:none}}
@media(max-width:470px){.allocation .fields{grid-template-columns:1fr 1fr}}
</style>
