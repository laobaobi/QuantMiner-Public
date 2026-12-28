<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {ArrowRight,ArrowLeft} from 'lucide-vue-next'
import {api,go,say,selectResult,short,root} from '../client'
const props=defineProps<{subject:string,pin?:string,document?:boolean}>()
const emit=defineEmits(['newer'])
const data=ref<any>(),warning=ref('')
const recent=computed(()=>root.jobs.find(j=>j.kind==='document'&&j.state==='succeeded')?.id)
watch([()=>props.subject,recent],async ([subject],_,cleanup)=>{
 let closed=false
 cleanup(()=>{closed=true})
 data.value=null;warning.value=''
 if(!subject)return
 try{
  const res=await api('research/links?subject='+encodeURIComponent(subject))
  if(!closed&&res.subject===props.subject){
    data.value=res
    if(res.next)emit('newer')
  }
 }catch(e:any){if(!closed)warning.value=e.message}
},{immediate:true})
const labels:Record<string,string>={factor:'因子',strategy:'策略',experiment:'实验',account:'模拟账户',paper:'资料',view:'观点',recipe:'因子组合',review:'复盘'}
function factor(r:any){return root.dict.factors?.find(f=>f.name===r.id)}
function target(r:any){
 const label=labels[r.kind]
 if(!label)return '待关联 · '+r.key
 let detail=r.title||r.id
 if(r.kind==='factor'){
  const item=factor(r)
  detail=(item?.title||r.id)+(r.pin?' · '+short(r.pin,7):'')
  if(r.pin&&r.key!==item?.note_key)detail+=' · 当前定义不同或不可用'
 }
 if(r.kind==='strategy'&&r.pin)detail+=' · 第 '+r.pin+' 版'+(+r.pin===r.rev?'':'，当前第 '+r.rev+' 版')
 return label+' · '+detail
}
function follow(r:any){
 if(r.kind==='factor'){
  if(!factor(r)||r.pin&&r.key!==factor(r).note_key)return say('该因子的关联版本与当前版本不符，请到原实验核对。',true)
  return go('research',r.id)
 }
 if(r.kind==='strategy'){
  if(r.pin&&+r.pin!==r.rev)return say('此笔记关联旧策略。请核对原实验或归档，不能用当前策略替代。',true)
  return go('research','strategy~'+r.id)
 }
 if(r.kind==='paper')go('library',r.id)
 else if(r.kind==='experiment')selectResult(r.id)
 else if(r.kind==='account')go('account',r.id)
 else if(r.kind==='recipe')go('research','recipes')
 else if(r.kind==='view')go('research','views')
 else say('暂未找到目标记录，请核对标识和原始实验。',true)
}
function pinLabel(r:any){
 if(!props.pin)return ''
 if(r.matches.includes(props.pin))return ' · 本版'
 if(r.matches.some(k=>k.includes('@')))return ' · 其他版本'
 return ' · 未限定版本'
}
</script>
<template>
 <p v-if="warning" class="sub mt">关联暂不可用 · {{warning}}</p>
 <div v-if="data" class="paperLinks">
  <div v-if="document&&(data.previous||data.next)" class="row wrap mt">
    <button v-if="data.previous" class="link" @click="go('library',data.previous)"><ArrowLeft/>上一修订</button>
    <button v-if="data.next" class="link" @click="go('library',data.next.id)">查看后续修订 <ArrowRight/></button>
  </div>
  <div v-if="document&&data.links.length" class="row wrap mt">
   <small>引用</small>
   <button class="link" v-for="r in data.links" :key="r.key" @click="follow(r)">{{target(r)}} <ArrowRight/></button>
  </div>
  <div v-if="data.inbound.length" class="row wrap mt">
   <small>引用这里的笔记和资料</small>
   <button class="link" v-for="r in data.inbound" :key="r.id" @click="go('library',r.id)">{{r.title}}{{pinLabel(r)}} <ArrowRight/></button>
   <small v-if="data.more">显示最近 500 条</small>
  </div>
 </div>
</template>
<style scoped>
.paperLinks button{white-space:normal;text-align:left;overflow-wrap:anywhere;max-width:100%;height:auto;line-height:1.6}
</style>
