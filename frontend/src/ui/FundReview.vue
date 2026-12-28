<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {useReview} from './useReview'
import {ChevronDown,ChevronUp} from 'lucide-vue-next'
import {go,num,short} from '../client'
import FundLinks from './FundLinks.vue'

const props=defineProps<{version:string}>()
const {open,data,issue}=useReview(()=>props.version,'fund-review',v=>{
 if(v.total!==v.rows.length||v.covered+v.gaps!==v.requested)throw Error('净值明细与汇总不一致，请刷新。')
})
const group=ref('priority'),search=ref('')
const categories={missing:'窗口缺失待核',new:'新上市待首份',liquidation:'清算公告',unclassified:'分类待核',lag:'仅有前期净值',current:'有当日净值',money:'货币类未纳入'}
const rows=computed(()=>{
 const keyword=search.value.trim().toUpperCase(),key=group.value
 return (data.value?.rows||[]).filter(r=>
  (key==='priority'?r.priority:key==='all'||r.group===key)
  &&(!keyword||r.symbol.includes(keyword)||r.name?.toUpperCase().includes(keyword))
 ).map(r=>({...r,basis:categories[r.group],announcement:r.notice?.published,halt:r.notice?.halt,
   liquidation:r.notice?.liquidation,distribution:r.notice?.distribution,
   coverage:r.required?(r.in_window?'有记录':'缺净值'):'范围外',
   documents:[r.notice?.halt_url,r.notice?.url,r.listing_url].filter(Boolean).join(' ')}))
})
const priority=computed(()=>data.value?.rows.filter(r=>r.priority).length||0)

watch(()=>props.version,()=>{group.value='priority';search.value=''},{flush:'sync'})
</script>

<template>
 <Panel title="ETF 净值与交易状态" hint="对照研究版 ETF 目录、单位净值、成交和公告。保留原始缺口，不覆盖日更验收结果。">
  <div class="fund-review">
   <button class="sm" :aria-expanded="open" @click="open=!open">
    <ChevronUp v-if="open"/><ChevronDown v-else/>{{open?'收起':'核对'}}净值覆盖
   </button>
   <template v-if="open">
    <p v-if="issue" class="callout caution mt">{{issue}}</p>
    <Blank v-else-if="!data" title="正在核对 ETF 目录与最近净值"/>
    <template v-else>
     <div class="metrics mt">
      <Stat label="日更范围" :value="num(data.requested,0)" :detail="'目录合计 '+num(data.total,0)+' 只'"/>
      <Stat label="当日净值" :value="num(data.same_day,0)" :detail="data.cutoff+' 所属日'"/>
      <Stat label="仅有前期净值" :value="num(data.covered-data.same_day,0)" :detail="'最早计至 '+data.first"/>
      <Stat label="窗口缺失" :value="num(data.gaps,0)" :detail="'公告与状态冲突 '+num(data.conflicts,0)+' 只'"/>
     </div>
     <p v-if="data.cutoff!==data.profile_date" class="callout caution mt">目录日期早于研究截止日，请先核对目录更新情况。</p>
     <p class="sub mt">按 DaTa 常规日更规则核对 {{data.first}} 至 {{data.cutoff}} 的正净值。其中 {{num(data.covered,0)}} 只基金在窗口内有记录。清算公告和新上市可以帮助排查，缺口仍按原数统计。</p>
     <div class="line wrap mt mb">
      <div class="row wrap">
       <select v-model="group" aria-label="净值核对范围">
        <option value="priority">优先核对 ({{priority}})</option>
        <option value="all">全部目录 ({{data.total}})</option>
        <option v-for="(name,k) in categories" :key="k" :value="k">{{name}} ({{data.groups[k]||0}})</option>
       </select>
       <input v-model="search" aria-label="净值核对证券" placeholder="代码或基金简称" class="selectShort"/>
      </div>
      <small>筛选 {{num(rows.length,0)}} 只 · 版本 {{short(data.version,10)}}</small>
     </div>
     <Grid :rows="rows" :key="group+'-'+search" :size="8"
      :cols="{symbol:'代码',name:'简称',basis:'核对分类',last_nav:'最后净值日',last_trade:'最后成交日',documents:'公告',conflict:'状态复核',coverage:'窗口',stale_days:'距截止日 (天)',status:'原状态',volume:'当日成交量',list_date:'上市日',halt:'停牌日',liquidation:'进入清算',announcement:'清算依据公告日',distribution:'计划发放日',as_of_date:'目录日期',classification_basis:'原始分类'}"
      :exportName="'净值核对-'+data.cutoff+'-'+short(data.version,8)" empty="该范围内没有匹配的 ETF">
      <template #symbol="{row}"><button class="link" @click="go('market',row.symbol)">{{row.symbol}}</button></template>
      <template #basis="{row,value}"><Tag v-if="row.priority" code="review">{{value}}</Tag><span v-else>{{value}}</span></template>
      <template #documents="{row}"><FundLinks v-if="row.documents" :symbol="row.symbol" :notice="row.notice" :listing="row.listing_url"/><span v-else>—</span></template>
     </Grid>
     <details class="mt">
      <summary>哪些问题需要进一步核对</summary>
      <p class="sub mt">日更范围采用最近的目录，排除沪市 05 类和标注为货币市场基金的品种。缺少分类依据且未标明货币类的品种另列。这里复算应查范围，不代表采集当时的请求清单。</p>
      <p class="sub mt">净值日与实际披露日可能不同。前期净值不自动填为今天的净值。最后成交日取有正成交量的最近一天。零成交本身不能证明停牌。</p>
      <p class="sub mt">仅显示已核对的部分公告，按代码、上市日和公告日期匹配。未标注不能证明正常交易，清算日也不代表摘牌日或资金到账日。公告不参与因子、撮合和记账。</p>
     </details>
    </template>
   </template>
  </div>
 </Panel>
</template>
