<script setup lang="ts">
import {computed} from 'vue'
import {num,pct,models,short,toned} from '../client'
const props=defineProps<{info:any,study:any}>()
const m=computed(()=>props.info)
const loss=computed(()=>({classification:'Brier',ranking:'1 − NDCG@10',regression:'MSE'})[m.value?.task]||'MSE')
const timeRows=computed(()=>m.value?.windows.map(w=>({...w,peak:w.psi?Math.max(...Object.values<number>(w.psi)):null})))
const health=computed(()=>m.value?.score_audit)
const statusLabel={reference:'基准',observed:'已比较',review:'需复核',short:'样本不足'}
const first=computed(()=>m.value?.initial)
const latest=computed(()=>m.value?.windows?.at(-1)?.explain)
const metrics={mse:'均方误差',mae:'平均绝对误差',r2:'R²',accuracy:'方向准确率',auc:'ROC AUC',brier:'Brier',ndcg10:'NDCG@10'}
const rows=computed(()=>Object.entries(metrics).filter(([k])=>k in (m.value?.validation||{})).map(([k,title])=>({title,valid:m.value.validation[k],test:m.value.metrics[k]})))
</script>
<template>
 <Panel v-if="study" title="验证集选参" :hint="study.note">
   <div class="line wrap"><strong>{{study.method.toUpperCase()}} · {{study.goal}}</strong><small>{{study.trials.length}} 次试验 · 标签最晚 {{study.end}}</small></div>
   <div class="callout mt">入选参数　{{Object.entries(study.parameters).map(([k,v])=>k+' = '+v).join(' · ')}}　得分 {{num(study.score,5)}}{{study.time_limited?' · 达到预算':''}}</div>
   <Grid class="mt" :rows="study.trials.map(t=>({...t,...t.params}))" :cols="{trial:'试验',window:'候选窗口',l2:'正则化',score:'验证得分',status:'状态',reason:'说明'}" :format="{score:v=>num(v,5)}" exportName="参数试验"/>
 </Panel>
 <Panel v-if="m" title="训练与验证" :hint="models[m.algorithm]+' · 固定随机种子 '+m.seed+' · 验证损失 '+loss">
   <div class="metrics compact mb">
     <Stat label="训练样本" :value="num(m.train_rows,0)" :detail="first?'跨期剔除 '+num(first.purged,0)+' 行':''"/>
     <Stat label="验证样本" :value="num(m.validation_rows,0)"/>
     <Stat :label="'验证 '+loss" :value="num(m.validation_loss??m.validation_mse,6)"/>
     <Stat v-if="m.metrics" label="已到期预测" :value="num(m.metrics.observed,0)" :detail="'未到期 '+num(m.pending,0)+' · 缺失 '+num(m.missing,0)"/>
   </div>
   <Grid class="mb" v-if="rows.length" :rows="rows" :cols="{title:'指标',valid:'初始验证',test:'最终样本外'}" :format="{valid:v=>num(v,7),test:v=>num(v,7)}"/>
   <h4>样本外预测批次</h4>
   <p v-if="m.notice" class="sub mt">{{m.notice}}</p>
   <Grid class="mt mb" :rows="timeRows" :cols="{id:'模型版本',begin:'训练始',end:'训练末',max_exit:'最晚收益',label_cutoff:'截止日',first:'首次预测',last:'预测末',n:'训练行数',peak:'特征最高 PSI',alert:'特征漂移'}"
     :format="{id:v=>short(v,10),peak:v=>num(v,3),alert:v=>v?'关注':'—'}" exportName="样本外预测批次"/>
   <template v-if="health">
    <div class="row wrap mb"><h4>预测分布漂移</h4><Tag>{{health.alerts}} 个区间需复核</Tag></div>
    <p class="sub">按 {{health.days}} 个交易日分段，至少 {{health.min_rows}} 条预测且每天有分数才比较。{{health.reference?'以截至 '+health.reference+' 的首个完整区间为基准。':'目前没有合格的基准区间。'}}PSI 高于 {{health.threshold}} 提醒复核。分数分布受训练批次与证券池影响，不能单凭漂移确定模型失效。</p>
    <Grid class="mt mb" :rows="health.rows" :cols="{first:'区间始',last:'区间末',days:'有效日',n:'预测数',low:'P10',median:'中位数',high:'P90',psi:'预测 PSI',status:'状态',refitted:'训练批次变化',models:'模型版本'}" :format="{low:v=>num(v,6),median:v=>num(v,6),high:v=>num(v,6),psi:v=>num(v,3),status:v=>statusLabel[v],refitted:v=>v?'有变化':'—',models:v=>v.map(id=>short(id,10)).join(' / ')}" exportName="样本外预测分布"/>
   </template>
   <p v-else class="sub mb">此报告没有分数分布记录。要查看预测漂移，请用新版本重跑。</p>
   <h4>验证集置换重要度</h4><small>随机打乱一项特征后，验证损失相对原模型的变化。正值表示误差增大。</small>
   <Grid class="mt" :rows="Object.entries(m.importance).map(([name,v])=>({name,v}))" :cols="{name:'模型输入',v:'损失变化'}" :format="{v:v=>num(v,9)}"/>
   <details v-if="latest" class="mt"><summary>最新样本的特征贡献 · {{latest.symbol}} · {{latest.date}}</summary>
     <p class="sub mt">模型基线 {{num(latest.baseline,6)}} 加上各项贡献为预测值 {{num(latest.score,6)}}。仅解释这次预测，无法据此认定因果关系。</p>
     <Grid class="mt" :rows="Object.entries(latest.contrib).map(([name,v])=>({name,v}))" :cols="{name:'特征',v:'贡献'}" :format="{v:v=>num(v,8)}" :tone="{v:toned}"/>
   </details>
   <details class="mt" v-if="first"><summary>训练版本、输入摘要与漂移明细</summary>
    <pre>{{JSON.stringify({初始模型:first,特征版本:m.feature_code,训练参数:m.params,重训批次:m.windows},null,2)}}</pre>
   </details>
 </Panel>
</template>
