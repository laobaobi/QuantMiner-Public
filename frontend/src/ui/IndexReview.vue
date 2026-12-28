<script setup lang="ts">
import {computed,ref} from 'vue'
import {ChevronDown,ChevronUp} from 'lucide-vue-next'
import {go,short} from '../client'
import {useReview} from './useReview'

const props=defineProps<{version:string}>()
const {open,data,issue}=useReview(()=>props.version,'index-review')
const selected=ref(''),search=ref('')
const suppliers={eastmoney:'东方财富',exchange:'交易所 / 中证',cni:'国证',cni_weights:'国证权重'}
const source=x=>suppliers[x]||x
function outcome(r){
 if(r.duplicates)return '重复或空代码'
 if(r.comparison==='absent')return '无名单'
 if(r.comparison==='stale')return '未更新至截止日'
 if(r.comparison==='unchecked')return '无配套复核材料'
 return (r.comparison==='same_day'?'同日名单':'公告推演')+(r.matches?'一致':'有差异')
}
const summary=computed(()=>(data.value?.rows||[]).map(r=>({...r,
 result:outcome(r),snapshot:source(r.source),previous_source:source(r.prior_source),
 urls:r.sources?.map(d=>d.url).join(' '),hashes:r.sources?.map(d=>d.sha256).join(' ')})))
const references=computed(()=>summary.value.filter(r=>r.sources?.length))
const diffs=computed(()=>{
 const key=search.value.trim().toUpperCase()
 return (data.value?.differences||[]).filter(r=>
   (!selected.value||r.index===selected.value)&&(!key||r.symbol.includes(key)||r.name?.toUpperCase().includes(key))
 ).map(r=>({...r,scope:r.type==='other'?'未分类':r.type+' 股',direction:r.side==='missing'?'仅对照表有':'仅研究版有'}))
})
const safe=(s:string)=>/^https:\/\/oss-ch\.csindex\.com\.cn\/static\/html\/csindex\/public\/uploads\/file\/autofile\/cons\/\d{6}cons\.xls$/.test(s)
 ||/^https:\/\/www\.cnindex\.com\.cn\/(sample-detail\/download-history\?indexcode=\d{6}|zh_information\/notices_news\/\d{4}\/\d{6}\/P\d+\.pdf)$/.test(s)
</script>
<template>
 <Panel title="指数成分与权重" hint="分开看研究版相邻两期的增减，以及同一日与外部依据的差异。成分表和指数点位是两套数据。">
  <div class="index-review">
   <button class="sm" :aria-expanded="open" @click="open=!open">
    <ChevronUp v-if="open"/><ChevronDown v-else/>{{open?'收起':'核对'}}成分来源
   </button>
   <template v-if="open">
    <p v-if="issue" class="callout caution mt">{{issue}}</p>
    <Blank v-else-if="!data" title="正在核对指数成分和来源"/>
    <template v-else>
     <p class="sub mt mb">截至 {{data.cutoff}}，仅列 DaTa 跟踪的成分名单。对照表和月末权重均不回填到其他日期。</p>
     <p v-if="data.anchor && data.anchor!==data.version" class="sub mb">复核依据来自 {{short(data.anchor,8)}}。交易日、指数成分与证券主表均与当前版本 {{short(data.version,8)}} 相同，已逐只复核名单。</p>
     <Grid :rows="summary"
      :cols="{name:'指数',snapshot:'本期来源',count:'本期只数',result:'复核结论',reference_count:'对照只数',missing:'仅对照有',extra:'仅本期有',urls:'依据',weighted:'有权重行',last_weight:'最近全表含权重日',latest:'本期日期',captured:'采集日',previous:'上期日期',previous_source:'上期来源',previous_count:'上期只数',plus:'较上期增加',minus:'较上期减少',swaps:'公告调换对数',effective:'调换日',observations:'有记录日期数',duplicates:'重复或空码行',code:'指数代码',hashes:'依据摘要'}"
      :exportName="'指数核对-'+data.cutoff+'-'+short(data.version,8)">
      <template #result="{row,value}">
       <Tag :code="row.matches?'info':'review'">{{value}}</Tag>
      </template>
      <template #urls="{row}">
       <span class="row" v-if="row.sources?.length">
        <template v-for="(doc,i) in row.sources" :key="doc.sha256">
         <a v-if="safe(doc.url)" :href="doc.url" class="link" target="_blank" rel="noopener noreferrer" :title="doc.date+' 采集原件摘要 '+doc.sha256">{{row.comparison==='same_day'?'原表':Number(i)?'调样':'月末'}} ↗</a>
        </template>
       </span>
       <span v-else>—</span>
      </template>
      <template #hashes="{value}">{{value?short(value,12):'—'}}</template>
     </Grid>
     <p class="sub mt" v-if="references.length">同日名单按官方表内日期逐只比对。公告推演从月末成分应用已核对的调样，可能遗漏临时调整。原表链接会更新，本次文件摘要随 CSV 导出。</p>
     <p v-else class="callout caution mt">本版本没有对应的对照材料或校验未通过。仅展示已发布名单和相邻两期变动。</p>
     <template v-if="data.differences.length">
      <div class="line wrap mt mb">
       <div class="row wrap">
        <select aria-label="成分差异指数" v-model="selected">
         <option value="">全部差异</option>
         <option v-for="r in references.filter(r=>!r.matches)" :key="r.code" :value="r.code">{{r.name}}</option>
        </select>
        <input class="selectShort" aria-label="成分差异证券" placeholder="代码或证券简称" v-model="search"/>
       </div>
       <small>{{diffs.length}} 只 · A 股 {{diffs.filter(r=>r.type==='A').length}} · B 股 {{diffs.filter(r=>r.type==='B').length}}</small>
      </div>
      <Grid :rows="diffs" :size="5" :key="selected+'-'+search"
       :cols="{index:'指数代码',symbol:'成分代码',name:'证券简称',scope:'类别',direction:'差异',listed:'上市日'}"
       :exportName="'指数成分差异-'+data.cutoff+'-'+short(data.version,8)" empty="未找到相应证券">
       <template #symbol="{row}"><button class="link" v-if="row.type==='A'" @click="go('market',row.symbol)">{{row.symbol}}</button><span v-else>{{row.symbol}}</span></template>
      </Grid>
     </template>
     <details class="mt">
      <summary>如何区分名单变化与来源差异</summary>
      <p class="sub mt">本期和上期取研究版中最近的两个成分日期。来源改变也可能使数量改变，不能直接解释为正式调入调出。对照只数只与同一天的研究版比较。B 股可出现在指数对照中，不纳入沪深 A 股研究池。</p>
      <p class="sub mt">权重列统计非空值，0 行代表权重缺失。月份不同不得直接套用。采集日按北京时间统计本期最后一次抓取，数据所属日不代表当日已能查到。</p>
     </details>
    </template>
   </template>
  </div>
 </Panel>
</template>
