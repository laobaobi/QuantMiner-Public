<script setup lang="ts">
import {ref,computed} from 'vue'
import {Copy,RefreshCcw} from 'lucide-vue-next'
import {api,copy,go} from '../client'
const state=ref<any>(),error=ref(''),busy=ref(false)
const changed=ref(true)
const names={missing:'缺源文件',indexed:'已同步',new:'新笔记',edited:'待更新'}
const changes=computed(()=>state.value?.rows.filter(r=>r.state!=='indexed')||[])
async function check(){
 if(busy.value)return
 busy.value=true;error.value=''
 try{state.value=await api('research/notebook')}
 catch(e:any){error.value=e.message;state.value=null}
 finally{busy.value=false}
}
function opened(e:Event){if((e.currentTarget as HTMLDetailsElement).open)check()}
</script>
<template>
 <details class="note-files" @toggle="opened">
  <summary>在 VS Code 编辑 Markdown 笔记</summary>
  <p class="sub">工作台与编辑器使用同一份 Markdown。移动文件时保留文件头中的 id。修改后先预览差异，再提交索引。源文件缺失不会删除历史引用。</p>
  <div class="tool mt mb">
   <button class="sm" @click="check" :disabled="busy"><RefreshCcw/>{{busy?'正在读取…':'重新检查'}}</button>
   <button v-if="state" class="link" @click="copy(state.root)"><Copy/>复制目录</button>
   <span v-if="state">{{state.rows.length}} 份笔记 · {{changes.length}} 份待处理</span>
  </div>
  <p v-if="error" class="callout caution">{{error}}</p>
  <template v-if="state">
   <code>{{state.root}}</code>
   <div v-for="issue in state.errors" class="callout caution mt">{{issue[0]}} · {{issue[1]}}</div>
   <div class="mt mb" v-if="state.rows.length">
    <label class="row"><input type="checkbox" v-model="changed">仅看待处理</label>
    <Grid :rows="changed?changes:state.rows" :cols="{title:'标题',state:'状态',path:'相对路径'}" :size="6" :format="{state:v=>names[v]}" empty="没有待处理的笔记">
     <template #actions="{row}">
      <button class="link" v-if="row.paper" @click="go('library',row.paper)">已索引版</button>
      <button class="link" @click="copy('[[note:'+row.id+']]')">复制引用</button>
     </template>
    </Grid>
   </div>
   <small class="sub">在云端项目目录执行，第二行才会提交更新。文献原件、实验和策略不会被重写。</small>
   <pre>公开版不提供个人资料库的同步脚本。</pre>
  </template>
 </details>
</template>
<style scoped>
.note-files{min-width:0;overflow-wrap:anywhere}
.note-files input{width:auto}
.note-files pre{white-space:pre-wrap;overflow-wrap:anywhere}
</style>
