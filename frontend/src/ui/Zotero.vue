<script setup lang="ts">
import {computed,ref} from 'vue'
import {Upload,Check,CircleAlert} from 'lucide-vue-next'
import {api,taskId,refresh,owner,guard,inspect,root} from '../client'

const rows=ref<any[]>([]),issues=ref<string[]>([]),busy=ref(false),approved=ref(false)
const jobs=ref<string[]>([])
const plain=(v:unknown,limit=180)=>typeof v==='string'?v.replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim().slice(0,limit):''
const count=computed(()=>rows.value.filter(r=>r.pick&&!r.task).length)
const completed=computed(()=>root.jobs.filter(j=>jobs.value.includes(j.id)&&j.state==='succeeded').length)
function item(doc:any){
 const title=plain(doc?.title)
 if(!title)throw Error('缺少标题')
 const authors=Array.isArray(doc.author)?doc.author.slice(0,40).map((a:any)=>plain(a?.literal)||[a?.given,a?.family].map(t=>plain(t)).filter(Boolean).join(' ')).filter(Boolean).join(', ').slice(0,500):''
 const doi=plain(doc.DOI,500).replace(/^https?:\/\/(dx\.)?doi\.org\/|^doi:\s*/i,'')
 const url=plain(doc.URL,560)
 const key=String(doc.id||'').match(/^(?:https?:\/\/zotero\.org\/users\/[^/]+\/items\/|zotero:\/\/select\/library\/items\/)?([A-Z0-9]{8})$/)
 const link=/^10\.\d{4,9}\/[^\s]+$/.test(doi)?'doi:'+doi:/^https?:\/\//i.test(url)?url:key?'zotero://select/library/items/'+key[1]:''
 const year=String(doc.issued?.['date-parts']?.[0]?.[0]||'')
 const abstract=plain(doc.abstract,12000)
 const tags=['Zotero',abstract?'仅摘要':'仅书目',/^\d{4}$/.test(year)?year:'',plain(doc['container-title'],80)].filter(Boolean)
 return {title,authors,link,tags,kind:'paper',body:abstract?'## 导入摘要（未经全文核对）\n\n'+abstract:'',progress:'inbox'}
}
async function preview(ev:Event){
 const input=ev.target as HTMLInputElement
 const f=input.files?.[0]
 if(!f)return
 input.value='';approved.value=false;rows.value=[];issues.value=[];jobs.value=[]
 if(f.size>5242880)throw Error('每次最多 5 MiB，请分批导出')
 let data
 try{data=JSON.parse((await f.text()).replace(/^\uFEFF/,''))}catch{throw Error('请导出 UTF-8 编码的 CSL JSON 文件')}
 if(!Array.isArray(data)||data.length>100||!data.length)throw Error('每次请选择 1 至 100 条 CSL JSON 记录')
 const seen=new Set<string>()
 data.forEach((doc,i)=>{
   try{
     const card=item(doc)
     const key=(card.link||card.title+' '+card.authors).toLowerCase()
     if(seen.has(key)){issues.value.push('第 '+(i+1)+' 条重复');return}
     seen.add(key)
     rows.value.push({pick:true,card,title:card.title,authors:card.authors,link:card.link,scope:card.tags[1],task:'',rid:taskId()})
   }catch{issues.value.push('第 '+(i+1)+' 条缺少有效标题')}
 })
}
async function submit(){
 if(busy.value||!approved.value)return
 busy.value=true
 try{
  for(const row of rows.value.filter(v=>v.pick&&!v.task)){
    const form=new FormData()
    form.append('request_id',row.rid)
    form.append('card',JSON.stringify(row.card))
    const reply=await api('library',form)
    row.task=reply.id
    jobs.value.push(reply.id)
  }
 }finally{busy.value=false;approved.value=false;await refresh()}
}
</script>
<template>
<Panel title="从 Zotero 导入" hint="选择文献后导出为 CSL JSON。仅在当前浏览器预览，确认后提交所选书目和摘要。">
 <div class="row wrap"><label>选择文件<input type="file" accept=".json,application/json" :disabled="busy||!owner" @change="e=>guard(()=>preview(e))"></label>
 <span class="sub">上限 100 篇 · 5 MiB · 不访问 Zotero 账户、附件路径或外部网站</span></div>
 <p class="callout mt">仅有书目信息的记录不能作为论据。需要全文时打开卡片，保存新修订并附上有权使用的 PDF。</p>
 <p class="sub mt" v-if="issues.length"><CircleAlert :size="14"/> 已跳过 {{issues.length}} 条 · {{issues.slice(0,5).join('，')}}</p>
 <template v-if="rows.length">
  <Grid class="mt" :rows="rows" :cols="{pick:'选择',title:'标题',authors:'作者',link:'关联链接',scope:'原文范围',task:'入库任务'}" :size="12">
    <template #pick="{row}"><input type="checkbox" :aria-label="'选择 '+row.title" v-model="row.pick" :disabled="busy||!!row.task" @change="approved=false"></template>
    <template #task="{row}"><button v-if="row.task" class="link" @click="inspect(row.task)">查看任务</button><span v-else class="sub">待确认</span></template>
  </Grid>
  <div class="line mt">
   <label class="check"><input type="checkbox" v-model="approved" :disabled="busy||!count">已核对所选信息，导入私人知识库</label>
   <button class="primary" :disabled="busy||!approved||!count||!owner" @click="guard(submit)"><Upload/>{{busy?'正在提交…':'导入 '+count+' 篇'}}</button>
  </div>
  <div v-if="jobs.length" class="row mt"><Check/>已提交 {{jobs.length}} 篇，已完成 {{completed}} 篇。完全相同的记录会复用原卡片。</div>
 </template>
</Panel>
</template>
