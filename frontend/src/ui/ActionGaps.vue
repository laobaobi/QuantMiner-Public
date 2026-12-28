<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {useReview} from './useReview'
import {ChevronDown,ChevronUp} from 'lucide-vue-next'
import {go,num,pct,short} from '../client'

const props=defineProps<{version:string;annual:any[]}>()
const year=ref(''),search=ref('')
const count=computed(()=>props.annual.reduce((n,r)=>n+r.unresolved,0))
const years=computed(()=>[...new Set<string>((data.value?.rows||[]).map(r=>r.trade_date.slice(0,4)))].sort().reverse())
const kind=ref('')
const labels={renamed:'曾用代码',reorganization:'重整参考价',pending:'待查'}
const rows=computed(()=>{
 const wanted=search.value.trim().toUpperCase()
 return (data.value?.rows||[]).filter(r=>r.trade_date.startsWith(year.value)
   &&(!kind.value||(r.review?.kind||'pending')===kind.value)
   &&(r.symbol.includes(wanted)||r.review?.successor?.includes(wanted))).map(r=>{
    const v=r.review
    return {...r,basis:labels[v?.kind||'pending'],successor:v?.successor,ex_date:v?.ex_date,
      reference:v?.price,computed:v?.inferred,error:v?.error,cash:v?.cash,bonus:v?.bonus,
      allocation:v?.allocation==='no_distribution'?'原股东不获分配':v?.allocation==='zero_increment'?'原股东分配增加数为零':undefined,
      documents:v?.sources.map(x=>x.url).join(' '),hashes:v?.sources.map(x=>x.sha256).join(' ')}
   })
})
const safe=(url:string)=>/^https:\/\/static\.cninfo\.com\.cn\/finalpage\/\d{4}-\d{2}-\d{2}\/\d+\.PDF$/i.test(url)
const stockCount=computed(()=>new Set(rows.value.map(r=>r.symbol)).size)
const price=(v:any)=>v==null?'—':num(v,3)
const rate=(v:any)=>pct(v,4,true)

const {open,data,issue}=useReview(()=>props.version,'action-gaps',v=>{
 if(v.total!==count.value)throw Error('复核明细与年度汇总不一致，请刷新研究版本。')
})
watch(()=>props.version,()=>{year.value='';kind.value='';search.value=''},{flush:'sync'})
</script>

<template>
 <div class="event-gaps">
  <button v-if="count" class="sm mt" :aria-expanded="open" @click="open=!open">
    <ChevronUp v-if="open"/><ChevronDown v-else/>{{open?'收起':'展开'}}未匹配明细 · {{num(count,0)}} 条
  </button>
  <template v-if="open">
   <p v-if="issue" class="callout caution mt">{{issue}}</p>
   <Blank v-else-if="!data" title="正在核对两次复权记录与原始收盘价"/>
   <template v-else>
    <div class="callout mt" style="display:block">
      <b>原始同码未匹配 {{num(data.total,0)}} 条</b>
      <p v-if="data.reviewed" class="sub mt">已载入记录中，{{data.reviewed.renamed}} 条可由新代码下的权益解释，{{data.reviewed.reorganization}} 条与重整公告参考价相符，{{data.reviewed.pending}} 条待查。补充依据只作核对，不冲销原始缺口，也不登记到账或送股。</p>
      <p v-if="data.dossier===false" class="sub mt">重整公告索引缺失或校验失败。原始记录仍可查看。</p>
    </div>
    <div class="line wrap mt mb">
      <div class="row wrap">
        <select v-model="year" aria-label="未匹配年份"><option value="">全部年份</option>
         <option v-for="yr in years" :key="yr" :value="yr">{{yr}} 年</option>
        </select>
        <select v-model="kind" aria-label="匹配依据"><option value="">全部依据</option>
          <option v-for="(label,k) in labels" :key="k" :value="k">{{label}}</option>
        </select>
        <input v-model="search" aria-label="未匹配证券代码" placeholder="原代码或连续代码" class="selectShort"/>
      </div>
      <small>当前 {{num(rows.length,0)}} 条 · {{stockCount}} 只 · 版本 {{short(data.version,10)}}</small>
    </div>
    <p v-if="data.truncated" class="callout caution mb">共 {{num(data.total,0)}} 条，仅载入绝对变动最大的 {{num(data.rows.length,0)}} 条。筛选和导出仅覆盖已载入记录。</p>
    <Grid :rows="rows" :size="8" :key="year+'-'+kind+'-'+search"
     :cols="{symbol:'证券代码',trade_date:'本次记录',basis:'补充依据',ex_date:'除权日',successor:'连续代码',documents:'公告原文',allocation:'重整分配',delta:'复权系数变化',reference:'核对价',computed:'反推价',error:'价差 (元)',previous:'上次记录',prior_close:'上次收盘',close:'本次收盘',raw_return:'原价变动',adjusted_return:'复权后变动',calendar_days:'相隔天数',cash:'每股现金',bonus:'每股送转',hashes:'文件摘要'}"
     :format="{delta:rate,raw_return:rate,adjusted_return:rate,prior_close:price,close:price,reference:price,computed:price,error:v=>v==null?'—':num(Math.abs(v)<.0000005?0:v,6),cash:v=>v==null?'—':num(v,7)}"
     :exportName="'复权待核-'+data.cutoff+'-'+short(data.version,8)" empty="未找到对应证券">
      <template #symbol="{row}"><button class="link" @click="go('market',row.symbol)">{{row.symbol}}</button></template>
      <template #documents="{row}">
        <span class="row" v-if="row.review">
          <template v-for="(d,i) in row.review.sources" :key="d.sha256">
            <a class="link" v-if="safe(d.url)" :href="d.url" target="_blank" rel="noopener noreferrer" :aria-label="row.symbol+' 公告 '+(Number(i)+1)">{{row.successor?'换码':'重整'}}{{row.review.sources.length>1?Number(i)+1:''}} ↗</a>
          </template>
        </span>
        <span v-else>—</span>
      </template>
      <template #hashes="{value}">{{value?short(value,12):'—'}}</template>
    </Grid>
    <details class="mt">
     <summary>如何核对价格和公告</summary>
     <p class="sub mt">反推价为上次收盘价除以（1 + 复权系数变化）。换码时按连续代码下当次每股现金和送转数计算（上次收盘价 − 每股现金）÷（1 + 每股送转），公告证明的是换码关系。重整时直接核对公告参考价。两者与反推价的绝对差均须不高于 0.005 元。</p>
     <p class="sub mt">价格显示三位小数，价差用原始精度计算。公告在新窗口打开，导出的 CSV 包含原始数值、公告链接和 SHA-256。重整转增不能直接用于增加持仓。</p>
    </details>
    <p class="sub mt">点击代码查看行情。两次收盘价分别取该日原价。复权后变动同时计入后复权系数变化。日线缺失或重复时留空。价格变化不能证明分红、送股或到账日。此处不改写行情及账本。</p>
   </template>
  </template>
 </div>
</template>
