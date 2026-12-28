<script setup lang="ts">
import {computed,ref,watch} from 'vue'
import {Archive,Check,History} from 'lucide-vue-next'
import {act,dt,guard,models,owner,save,selectResult,short} from '../client'
const props=defineProps<{pair:any}>()
const emit=defineEmits<{refresh:[]}>()
const board=computed(()=>props.pair.board)
const action=computed(()=>board.value.actions[0])
const label={register:'登记研究基线',adopt:'将候选设为研究基线',restore:'恢复上次研究基线'}
const caption={register:'登记',adopt:'改用候选',restore:'恢复'}
const busy=ref(false),confirmed=ref(false),reason=ref(''),notice=ref('')
const target=computed(()=>action.value==='restore'?board.value.restore.name:props.pair.roles[action.value==='adopt'?1:0].title)
watch(()=>props.pair,()=>{reason.value='';confirmed.value=false;notice.value=''})
async function archive(i:number){
 if(busy.value)return
 const start=props.pair
 busy.value=true
 try{
  await act(i?start.candidate:start.baseline,'archive')
  if(props.pair===start)emit('refresh')
 }finally{busy.value=false}
}
async function change(){
 if(busy.value||!confirmed.value||!reason.value.trim()||!action.value)return
 busy.value=true
 const pair=props.pair
 try{
  await save('model_event',{baseline:pair.baseline,candidate:pair.candidate,
   proof:pair.board.proof,previous:pair.board.previous,confirmed:true,
   reason:reason.value.trim(),action:action.value})
  if(props.pair===pair){
   notice.value='审核已登记，原模拟账户保持不变。'
   confirmed.value=false
   reason.value=''
   emit('refresh')
  }
 }finally{busy.value=false}
}
</script>
<template>
 <section v-if="board" class="model-board stack">
   <div class="line wrap"><h4>研究基线记录</h4><small>方案组 {{short(pair.track,10)}} · 证据 {{short(board.proof,12)}}</small></div>
   <div v-if="board.active" class="row wrap">
    <Tag>已登记</Tag>
    <button class="link" @click="selectResult(board.active.id)">{{board.active.name}} · {{models[board.active.model]||board.active.model}} · {{short(board.active.id,8)}}</button>
    <small>样本外截止 {{board.active.through}}</small>
   </div>
   <p class="sub">登记用于后续研究对照。只引用手动归档的实验，不会改写已运行的策略或账户。每个池至少 {{board.minimum}} 个共同有效调仓日才可改用候选。重复使用同一测试期可能高估表现，仍需跟踪新交易日。</p>
   <div class="row wrap" v-if="owner">
    <template v-for="i in [0,1]" :key="i">
     <Tag v-if="pair.archived[i]">{{i?'候选':'基线'}}已归档</Tag>
     <button v-else :disabled="busy" @click="guard(()=>archive(i))"><Archive/>长期归档{{i?'候选':'基线'}}</button>
    </template>
    <small v-if="busy">正在核验实验与版本文件…</small>
   </div>
   <p v-for="msg in board.blockers" :key="msg" class="sub">{{msg}}</p>
   <details v-if="owner&&action" :key="board.previous||board.proof">
    <summary>{{label[action]}}</summary>
    <div class="stack mt">
     <p>将登记为 <strong>{{target}}</strong>。审核以服务器保存时间为准，历史版本与意见都会保留。</p>
     <label>决定依据<textarea v-model.trim="reason" rows="2" maxlength="1800" placeholder="记录观察区间、局限与选择依据"/></label>
     <label class="row scope"><input type="checkbox" v-model="confirmed"/>已核对两份实验，仅变更研究基线</label>
     <div><button class="primary" :disabled="busy||!confirmed||!reason" @click="guard(change)"><Check/>确认{{caption[action]}}</button></div>
    </div>
   </details>
   <small v-if="notice">{{notice}}</small>
   <details v-if="board.history.length">
    <summary><History/> 最近的审核记录</summary>
    <Grid class="mt" :rows="board.history.map(e=>({...e,chosen:e.active.name,id:e.active.id}))" :cols="{step:'次序',at:'生效时间',action:'操作',chosen:'研究基线',reason:'决定依据',proof:'核对摘要'}"
     :format="{at:v=>dt(v,true),action:v=>caption[v],proof:v=>short(v,12)}" selectable @choose="r=>selectResult(r.id)" exportName="研究基线记录"/>
   </details>
 </section>
</template>
<style scoped>
.model-board{border-top:1px solid var(--line);border-bottom:1px solid var(--line);padding:16px 0;min-width:0;overflow-wrap:anywhere}
.scope{display:flex;align-items:center;gap:8px}.scope input{width:auto}
summary{cursor:pointer}summary svg{vertical-align:middle;width:16px}
</style>
