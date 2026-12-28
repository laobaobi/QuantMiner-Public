<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {num,pct,guard,save,owner,clone,say,api,short} from '../client'
import {draft} from '../experiments'
import {line} from '../charts'
import {FolderPlus,Play} from 'lucide-vue-next'
const props=defineProps<{report:any,group:string,run:string}>()
const current=computed(()=>props.report.evaluation[props.group])
const diag=computed(()=>current.value.diagnostics)
const log=computed(()=>current.value.blend)
const factors=computed(()=>props.report.spec.pools[props.group]?.factors?.length?props.report.spec.pools[props.group].factors:props.report.spec.factors)
const keys=computed(()=>Object.keys(current.value.factor_ic))
const labels=computed(()=>Object.fromEntries(keys.value.map(k=>[k,k])))
const title=ref(''),tagText=ref(''),recipes=ref<any[]>([])
const filters=ref<any>({ic:0,ir:0,coverage:0,days:5,max_corr:.85,max_vif:null})
const manual=ref<string[]|null>(null)
const buf=ref(false)
function heat(x:number|null){
 if(x==null)return {}
 return {backgroundColor:'rgba('+(x>0?'230,94,123':'67,137,248')+','+(.02+.36*Math.abs(x))+')'}
}
const rows=computed(()=>keys.value.map(name=>{
 const info=current.value.factor_ic[name],d=diag.value?.features.find(x=>x.name===name)
 return {name,ic:info.mean,ir:info.ir,days:info.n,coverage:info.coverage??current.value.coverage,...d,partial:d?.partial?.mean}
}))
const screened=computed(()=>{
 const f=filters.value
 const keep:string[]=[]
 for(const x of [...rows.value].sort((a,b)=>Math.abs(b.ic)-Math.abs(a.ic))){
  if(x.ic==null||Math.abs(x.ic)<f.ic||x.days<f.days||x.coverage<f.coverage)continue
  if(f.ir>0&&(x.ir==null||Math.abs(x.ir)<f.ir))continue
  if(f.max_vif&&(x.vif==null||x.vif>f.max_vif))continue
  if(keep.some(k=>Math.abs(current.value.correlation[x.name][k])>f.max_corr))continue
  keep.push(x.name)
 }
 return keep
})
watch(filters,()=>manual.value=null,{deep:true})
watch(()=>props.group,()=>manual.value=null)
const chosen=computed(()=>manual.value??screened.value)
const picked=computed(()=>factors.value.filter((f,i)=>chosen.value.includes(current.value.factor_keys?.[i]??(f.name+'_'+f.window))))
function flip(k:string){
 manual.value=chosen.value.includes(k)?chosen.value.filter(x=>x!==k):[...chosen.value,k]
}
const st={name:'因子',coverage:'原始覆盖率',days:'有效日',ic:'Rank IC',ir:'ICIR'}
const fcols=computed(()=>diag.value?{...st,group:'相关簇',vif:'VIF',partial:'偏秩相关',status:'共线性'}:st)
const fmt={ic:v=>num(v,4),vif:v=>num(v,2),partial:v=>num(v,4),coverage:v=>pct(v),ir:v=>num(v,3)}
const stages=computed(()=>log.value?.days.map(d=>({...d,...d.weights})).reverse()||[])
function entries(rows:any){return Object.entries<any>(rows).map(([label,v])=>({label,...v}))}
function use(){
 const next=clone(props.report.spec)
 next.title=title.value||'因子筛选复核'
 next.tuning=null
 if(next.pools[props.group].factors.length||Object.keys(next.pools).length>1)next.pools[props.group].factors=clone(picked.value)
 else next.factors=clone(picked.value)
 draft(next)
}
async function saveNew(){
 buf.value=true
 try{
 await save('recipe',{title:title.value,category:'筛选方案',source:props.run,
   criteria:{...filters.value,max_vif:Number(filters.value.max_vif)||null},notes:'来自 '+props.report.spec.title+'，数据版本 '+short(props.report.version),
   factors:picked.value,tags:tagText.value.split(/[,， ]+/).filter(Boolean)})
 say('候选与筛选条件已保存到因子组合')
 await load()
 }finally{buf.value=false}
}
async function load(){
 recipes.value=(await api('records/recipe')).filter(r=>r.body.criteria)
}
function reapply(e:Event){
 const r=recipes.value.find(r=>r.id===(e.target as HTMLSelectElement).value)
 if(r)filters.value=clone(r.body.criteria)
}
const chart=computed(()=>log.value?line(log.value.days.map(d=>d.date),
 keys.value.map(name=>({name,data:log.value.days.map(d=>d.weights[name])})),'%',true):null)
</script>
<template>
 <Panel title="相关性与候选筛选" hint="日内百分位秩的全样本相关。按绝对 Rank IC 从高到低初选，保留你手动勾选的因子。">
   <div class="heatTable"><table><thead><tr><th>因子</th><th v-for="k in keys">{{k}}</th></tr></thead><tbody>
    <tr v-for="k in keys"><th>{{k}}</th><td v-for="n in keys" :style="heat(current.correlation[k][n])">{{num(current.correlation[k][n],3)}}</td></tr>
   </tbody></table></div>
   <details class="mt" @toggle="e=>(e.target as HTMLDetailsElement).open&&guard(load)">
    <summary>筛选和保存候选 · {{chosen.length}} / {{keys.length}}</summary>
    <div class="fields mt">
      <label>最低 |Rank IC|<input v-model.number="filters.ic" type="number" min="0" max="1" step=".01"></label>
      <label>最低 |ICIR|<input v-model.number="filters.ir" type="number" min="0" step=".01"></label>
      <label>最低有效天数<input v-model.number="filters.days" min="0" type="number"></label>
      <label>最低原始覆盖 (0–1)<input v-model.number="filters.coverage" min="0" max="1" step=".05" type="number"></label>
      <label>最大 |相关系数|<input v-model.number="filters.max_corr" min="0" max="1" step=".05" type="number"></label>
      <label v-if="diag">最高 VIF<input v-model.number="filters.max_vif" type="number" min="1" placeholder="不限"></label>
      <label>套用已存条件<select @change="reapply"><option value="">选择筛选方案</option><option v-for="r in recipes" :value="r.id">{{r.body.title}}</option></select></label>
    </div>
    <div class="row wrap mt"><label v-for="k in keys" class="check"><input type="checkbox" :checked="chosen.includes(k)" @change="flip(k)">{{k}}</label><button class="link" @click="manual=null">恢复初选</button></div>
    <div class="callout caution mt">筛选参考了本报告的全期统计。请另设后续检验区间，避免在同一段数据上反复选优。</div>
    <div class="fields mt"><label>候选集合名称<input v-model.trim="title" placeholder="输入名称后可保存" maxlength="80"></label><label>标签<input v-model="tagText" placeholder="逗号分隔"></label></div>
    <div class="tool mt"><button :disabled="!owner||!picked.length||!title||buf" @click="guard(saveNew)"><FolderPlus/>保存筛选方案</button>
     <button class="primary" :disabled="!picked.length" @click="use"><Play/>带入新实验</button></div>
   </details>
   <Grid class="mt" :rows="rows" :cols="fcols" :format="fmt" exportName="相关与增量检验"/>
 </Panel>
 <Panel title="主成分与增量检验" v-if="diag" :hint="diag.note">
   <div class="metrics compact">
     <Stat label="五组减一组" :value="pct(diag.spread)" detail="分组平均未来收益之差，未扣费"/>
     <Stat label="分组单调性" :value="num(diag.monotone,3)" detail="组号与平均收益的秩相关"/>
     <Stat label="第一主成分" :value="pct(diag.pca[0]?.variance)" detail="解释的截面秩方差份额"/>
   </div>
   <Grid class="mt" :rows="diag.pca.map((r,i)=>({pc:'PC '+(i+1),...r,...r.loadings}))"
      :cols="{pc:'主成分',variance:'解释率',cumulative:'累计',...labels}" :format="{variance:v=>pct(v),cumulative:v=>pct(v)}" exportName="主成分载荷"/>
   <details class="mt"><summary>因子分布与稳定性</summary>
    <Grid class="mt" :rows="rows" :cols="{name:'因子',count:'观测',q05:'5% 分位',median:'中位数',q95:'95% 分位'}"/>
    <Grid class="mt" :rows="[...entries(diag.years),...entries(diag.regimes)]" :cols="{label:'年度或环境',n:'有效日',mean:'Rank IC',ir:'ICIR',positive:'正向占比'}" :format="{mean:v=>num(v,4),ir:v=>num(v,3),positive:v=>pct(v)}"/>
   </details>
 </Panel>
 <Panel v-if="log" title="因子权重路径" :hint="log.note">
   <Plot v-if="chart" :option="chart" :height="240"/>
   <Grid :rows="stages" :cols="{date:'决策日',from:'估计起点',last_exit:'最后到期日',n:'可用截面',fallback:'方法',...labels}" :format="{fallback:v=>v?'初始权重':'动态估计'}" :size="7" exportName="逐期因子权重"/>
 </Panel>
</template>
<style scoped>
.heatTable{overflow:auto;max-width:100%}
.heatTable table{width:100%;font-size:12px;border-collapse:separate;border-spacing:3px}
.heatTable th,.heatTable td{padding:9px 14px;text-align:center;border-radius:5px;min-width:87px;white-space:nowrap}
.heatTable th{color:#9facbf;font-weight:500}
.heatTable tbody th{text-align:left;position:sticky;left:0;background:#151d2c}
.heatTable td{font-variant-numeric:tabular-nums;color:#f2f5ff}
</style>
