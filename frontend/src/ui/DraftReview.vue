<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {Copy,RefreshCw,FileCode2,ArrowRight} from 'lucide-vue-next'
import {api,guard,copy,go,short,dt} from '../client'
const model=ref<any>({items:[]}),slot=ref(''),busy=ref(false)
const result=computed(()=>model.value.items.find(r=>r.path===slot.value)||model.value.items[0])
const status={checked:'核验通过',active:'正在使用',installed:'等待载入',invalid:'需修改',draft:'待核验',conflict:'标识已占用'}
const create='参考 quantminer/factors.py 中的注册示例。'
const action=computed(()=>{
 const row=result.value
 if(!row)return ''
 if(['installed','active'].includes(row.state))return row.state==='installed'?'此操作需要独立部署。':''
 if(!['draft','checked'].includes(row.state))return ''
 return '此操作需要自建环境的草稿管理器。'
})
async function refresh(){
 if(busy.value)return
 busy.value=true
 try{model.value=await api('research/drafts')}
 finally{busy.value=false}
}
let interval:number
onMounted(()=>{
 guard(refresh)
 interval=window.setInterval(()=>{if(!document.hidden)guard(refresh)},15000)
})
onUnmounted(()=>window.clearInterval(interval))
</script>
<template>
<div class="stack">
 <Panel title="个人因子草稿" hint="在远程 VS Code 写代码。页面打开时每 15 秒读取文件声明，扫描不会运行草稿。">
  <template #tools>
   <button @click="guard(refresh)" :disabled="busy"><RefreshCw/>重新扫描</button>
   <button class="sm" @click="go('research','ops')">算法与模板 <ArrowRight/></button>
  </template>
  <div class="guide">
   <div><b>01　创建草稿</b><p>在项目根目录复制示例，或按 drafts/factor_标识.py 新建文件。</p></div>
   <div><b>02　核验代码</b><p>确认源文件可信后在终端执行核验。检查多个窗口和追加未来数据后的历史值。</p></div>
   <div><b>03　安装与载入</b><p>队列空闲时安装，执行 make factors 后刷新。修订版请使用新标识。</p></div>
  </div>
  <div class="footline"><code>{{create}}</code><button @click="copy(create)" class="link"><Copy/>复制创建命令</button></div>
 </Panel>
 <div v-if="result" class="rows reverse">
  <Panel :title="'工作目录 · '+model.total+' 份'" :hint="model.truncated?'列出前 100 份，请整理目录':'文件变更后需重新核验'">
   <button v-for="r in model.items" :key="r.path" :class="['entry',{active:result.path===r.path}]" @click="slot=r.path">
    <span><b>{{r.title||'待修复文件'}}</b><small class="mono">{{r.path}}</small></span>
    <Tag :code="r.state==='invalid'||r.state==='conflict'?'review':r.state==='active'?'ok':''">{{status[r.state]}}</Tag>
   </button>
  </Panel>
  <Panel :title="result.title||'文件检查'" :hint="result.path">
   <div v-if="result.error" class="callout caution">{{result.error}}</div>
   <template v-else>
    <div class="row wrap"><Tag>{{result.category}}</Tag><Tag v-for="k in result.inputs" :key="k">{{k}}</Tag>
    <small>SHA-256 {{short(result.sha,12)}}</small></div>
    <h4 class="mt">{{result.formula}}</h4>
    <pre v-if="result.source">{{result.source}}</pre>
    <p v-else>预览总量超限，请在 VS Code 核对文件。</p>
    <p v-if="result.checked" class="sub">上次核验 {{dt(result.checked)}}</p>
    <div class="callout caution" v-if="result.state==='conflict'">这个标识已发布或已被占用。旧版本会保留，请修改文件名、函数名和装饰器中的标识。</div>
    <div class="footline" v-if="action"><code>{{action}}</code>
      <button class="primary sm" @click="copy(action)"><Copy/>复制{{result.state==='checked'?'安装':result.state==='draft'?'核验':'载入'}}命令</button>
    </div>
    <p class="sub mt" v-if="action">核验和安装命令会执行你本人审阅过的本地 Python 代码。请勿直接运行来源不明的代码。</p>
    <button v-if="result.state==='active'" class="primary" @click="go('research',result.name)">打开已发布因子 <ArrowRight/></button>
   </template>
  </Panel>
 </div>
 <Panel v-else>
  <div class="row"><FileCode2/><b>{{busy?'正在读取工作区':'还没有草稿'}}</b></div>
  <p class="sub mt">复制上面的创建命令，在远端项目目录运行。保存修改后，这里会展示字段、公式和待处理的问题。</p>
 </Panel>
</div>
</template>
<style scoped>
.guide{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(220px,100%),1fr));gap:12px}
.guide>div{padding:15px;border-radius:10px;background:#101827;border:1px solid var(--line)}
.guide b{color:#c0ccff}.guide p{color:var(--dim);line-height:1.8;font-size:13px;margin-top:8px}
.entry{width:100%;text-align:left;justify-content:space-between;background:transparent;border-color:transparent;padding:10px}
.entry.active{background:#202d4e;border-color:#354772}
.entry span{min-width:0}.entry b,.entry small{display:block;white-space:normal;overflow-wrap:anywhere}
.entry small{color:var(--dim);margin-top:5px}
code{white-space:normal;overflow-wrap:anywhere;max-width:100%}
</style>
