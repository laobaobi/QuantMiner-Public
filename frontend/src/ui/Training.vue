<script setup lang="ts">
import {computed,watch} from 'vue'
const props=defineProps<{value:any}>()
const f=computed(()=>props.value)
const training={window:0,max_samples:400000,l2:5,rounds:70,leaves:15,rate:.07,seed:17}
const choices={manual:'自定义权重',equal:'等权 · 保留方向',rolling_ic:'滚动 Rank IC',rolling_ir:'滚动 Rank ICIR',optimal:'IC 协方差收缩优化'}
const stock=computed(()=>Object.keys(f.value.pools).join(',')==='stock')
const learning=computed(()=>f.value.model!=='rank')
const search=computed(()=>f.value.tuning)
const groups=computed(()=>Object.values<any>(f.value.pools).some(p=>p.factors.length>0))
watch(f,v=>{
 v.training={...training,...v.training}
 v.combine??='manual';v.neutralize??='none';v.ic_window??=60;v.ic_min??=20;v.clip_tail??=0
 v.orthogonal??=false;v.full_report??=false
},{immediate:true})
watch(learning,v=>{if(v) f.value.combine='manual'})
watch(stock,v=>{if(!v) f.value.neutralize='none'})
function toggle(){
 const p=f.value
 if(p.tuning){p.tuning=null;return}
 p.tuning={method:'grid',trials:4,seconds:240,windows:learning.value?[]:[5,10,20,40],regularization:[.1,1,5,20]}
 const d=Date.parse(p.start),range=Date.parse(p.end)-d
 if(Number.isFinite(range)){
   p.train_end||=new Date(d+.55*range).toISOString().slice(0,10)
   p.validation_end||=new Date(d+.75*range).toISOString().slice(0,10)
 }
}
function numbers(e:Event,key:string){
 search.value[key]=(e.target as HTMLInputElement).value.split(/[,，\s]+/).filter(Boolean).map(Number)
}
</script>
<template>
 <div class="fields mt">
   <label v-if="!learning">评分权重<select v-model="f.combine"><option v-for="(label,k) in choices" :value="k">{{label}}</option></select></label>
   <label v-if="stock">因子中性化<select v-model="f.neutralize">
     <option value="none">保留原值</option><option value="size">对数市值</option><option value="industry">一级行业</option><option value="both">行业 + 市值</option>
   </select></label>
   <template v-if="!learning&&!['manual','equal'].includes(f.combine)">
     <label>估计期 (有效截面)<input v-model.number="f.ic_window" type="number" min="10" max="756"></label>
     <label>至少到期截面数<input v-model.number="f.ic_min" type="number" min="5" :max="f.ic_window"></label>
   </template>
 </div>
 <small v-if="!learning&&!['manual','equal'].includes(f.combine)">只采用已经到期的收益。估计期不足时沿用手工权重，完整权重路径保存在报告里。</small>
 <div class="callout caution mt" v-if="['industry','both'].includes(f.neutralize)">行业采用当时已采集的一级分类。早期截面缺失时剔除，不允许把今天的行业填入历史。</div>
 <div class="row wrap gap16 mt">
   <label class="check"><input type="checkbox" v-model="f.full_report">扩展诊断 · VIF、聚类、PCA 和偏相关</label>
   <label class="check"><input type="checkbox" v-model="f.orthogonal">按因子顺序正交化</label>
 </div>
 <details class="mt">
  <summary>截面处理{{learning?'与训练参数':''}}</summary>
  <div class="fields mt">
   <label>单侧缩尾 (%)<input type="number" min="0" max="15" step=".5" :value="+(100*f.clip_tail).toFixed(3)" @change="e=>f.clip_tail=Number((e.target as HTMLInputElement).value)/100"></label>
   <template v-if="learning&&f.training">
     <label>训练天数 (0 扩展)<input v-model.number="f.training.window" type="number" min="0" max="2510"></label>
     <label>最多训练样本<input v-model.number="f.training.max_samples" type="number" min="500" max="1500000"></label>
     <label>正则化强度<input v-model.number="f.training.l2" type="number" min=".000001" step=".1"></label>
     <label>随机种子<input v-model.number="f.training.seed" type="number" min="0"></label>
     <template v-if="['trees','lightgbm','lambdarank'].includes(f.model)">
       <label>训练轮次<input v-model.number="f.training.rounds" type="number" min="5" max="450"></label>
       <label>学习率<input v-model.number="f.training.rate" type="number" min=".001" max=".7" step=".01"></label>
       <label>叶子数上限<input v-model.number="f.training.leaves" type="number" min="3" max="127"></label>
     </template>
   </template>
  </div>
 </details>
 <div class="line mt"><h4>验证集选参 <small>Optuna</small></h4><el-switch :model-value="!!search" @change="toggle" aria-label="验证集选参"/></div>
 <template v-if="search">
   <p class="sub mt">仅按验证期 Rank IC 比较。选参后的回测只统计验证截止日之后的交易，预算到达后不再开始新试验。</p>
   <p class="callout caution mt" v-if="groups">请先取消资产池独立因子，或关闭自动选参。</p>
   <div class="fields mt">
    <label>搜索方法<select v-model="search.method"><option value="grid">网格</option><option value="random">随机</option><option value="tpe">TPE</option></select></label>
    <label>试验次数<input v-model.number="search.trials" type="number" min="2" max="25"></label>
    <label>时间预算 (秒)<input v-model.number="search.seconds" type="number" min="15" max="900"></label>
    <label>首个因子候选窗口<input :value="search.windows.join(', ')" @change="e=>numbers(e,'windows')" placeholder="空白即固定"></label>
    <label v-if="learning">候选正则化强度<input :value="search.regularization.join(', ')" @change="e=>numbers(e,'regularization')"></label>
   </div>
 </template>
</template>
