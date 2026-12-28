<script setup lang="ts">
import {computed,onMounted,ref} from 'vue'
import {BookOpen, Copy, ArrowRight} from 'lucide-vue-next'
import {api,root,owner,copy,short,guard,go} from '../client'
import Markdown from './Markdown.vue'
const examples=ref<any[]>([])
const ops=ref<any[]>([])
const query=ref(''),chosen=ref('demo.py')
const matches=(input:any)=>String(input).toLowerCase().includes(query.value.trim().toLowerCase())
const filtered=computed(()=>examples.value.filter(row=>matches([row.title,row.path,row.purpose,row.body])))
const sample=computed(()=>filtered.value.find(row=>row.path===chosen.value)||filtered.value.at(0))
const operations=computed(()=>ops.value.filter(row=>matches([row.name,row.desc,row.code])))
const fields=computed(()=>root.dict.fields.filter(row=>matches(Object.values(row))))
onMounted(()=>guard(async()=>{
 if(!owner.value){ops.value=Object.entries(root.dict.operators).map(([name,desc])=>({name,desc}));return}
 const data=await api('research/handbook')
 examples.value=data.examples
 ops.value=data.operations
}))
</script>
<template>
 <div class="line wrap">
   <div><b>开发手册</b><p class="sub">在仓库根目录运行示例。</p></div>
   <input v-model="query" placeholder="搜索示例、公共算法与字段">
 </div>
 <Panel v-if="owner&&sample" title="从代码开始">
   <template #tools>
    <button class="link" @click="copy(sample.body)"><Copy/>复制全文</button>
    <button class="link" @click="go('lab','new')">打开实验 <ArrowRight/></button>
   </template>
   <div class="samples">
    <nav class="files">
     <button v-for="s in filtered" :key="s.path" :class="{active:sample.path===s.path}" @click="chosen=s.path">
      <BookOpen :size="15"/>{{s.title}}
     </button>
    </nav>
    <div class="source">
     <div class="row wrap"><code>{{sample.path}}</code><small>SHA-256 · {{short(sample.sha,12)}}</small></div>
     <p class="sub mt mb">{{sample.purpose}}</p>
     <div class="row wrap mb"><code>{{sample.command}}</code><button class="link" @click="copy(sample.command)"><Copy/>复制命令</button></div>
     <Markdown v-if="sample.path.endsWith('.md')" :body="sample.body"/>
     <pre v-else class="example" tabindex="0">{{sample.body}}</pre>
    </div>
   </div>
 </Panel>
 <Panel title="公共算法" hint="quantminer.factors · 输入为 Polars 表达式和窗口长度。按证券分组、交易日升序，窗口缺值时保留空值。以下例子在所属证券内计算。">
   <Grid :rows="operations" :cols="{name:'函数',desc:'含义',sha:'实现版本'}" :format="{sha:s=>short(s,10)}"/>
   <template v-if="owner">
    <details v-for="row in operations" :key="row.name">
     <summary>{{row.name}}{{row.signature}} · {{row.desc}}</summary>
     <pre>from quantminer.factors import {{row.name}}
import polars as pl

# panel 含多只证券时先按代码、交易日升序排列
expr = {{row.name}}(pl.col("adj_close"), 20).over("symbol")</pre>
     <pre>{{row.code}}</pre>
    </details>
   </template>
 </Panel>
 <Panel title="逻辑字段字典">
  <Grid :rows="fields" :cols="{key:'字段',title:'含义',source:'来源',unit:'单位',note:'说明'}"/>
 </Panel>
</template>
<style scoped>
.samples{display:grid;grid-template-columns:185px minmax(0,1fr);gap:19px}
.files{display:flex;flex-direction:column;gap:6px}
.files button{justify-content:flex-start;text-align:left;background:transparent;color:var(--dim);border:1px solid transparent}
.files button.active,.files button:hover{background:#1d2b47;border-color:#344674;color:#cbd4ff}
.source{min-width:0;overflow-wrap:anywhere}
.source .example{max-height:555px;line-height:1.8;white-space:pre;overflow:auto}
.source code{white-space:normal}
details{margin:10px 0} summary{cursor:pointer;font-size:13px;color:#c3cff6}
@media(max-width:960px){.samples{grid-template-columns:minmax(0,1fr)}.files{flex-direction:row;flex-wrap:wrap}}
</style>
