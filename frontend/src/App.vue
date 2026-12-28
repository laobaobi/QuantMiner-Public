<script setup lang="ts">
import { computed,defineAsyncComponent,onBeforeUnmount,onMounted,ref,watch } from 'vue'
import { PanelLeft,Search,RefreshCcw,Layers3,X,ArrowRight,Cloud,ShieldCheck,Bell,LoaderCircle,ChevronRight } from 'lucide-vue-next'
import {nav,root,route,routeArg,go,active,daily,owner,enter,refresh,guard,inspect,storage,short,tradingDay,say,api,dt,symbols,selectResult,titleOf} from './client'
import Tasks from './ui/Tasks.vue'
const pages={
 home:defineAsyncComponent(()=>import('./pages/Home.vue')),market:defineAsyncComponent(()=>import('./pages/Market.vue')),
 data:defineAsyncComponent(()=>import('./pages/Data.vue')),research:defineAsyncComponent(()=>import('./pages/Research.vue')),
 lab:defineAsyncComponent(()=>import('./pages/Lab.vue')),account:defineAsyncComponent(()=>import('./pages/Accounts.vue')),
 library:defineAsyncComponent(()=>import('./pages/Library.vue')),settings:defineAsyncComponent(()=>import('./pages/Settings.vue'))
}
const current=computed(()=>nav.find(n=>n.id===route.value))
const code=ref(''),search=ref(''),searchInput=ref<HTMLInputElement>()
const matches=computed(()=>{
 const s=search.value.trim().toLowerCase()
 const filtered=(x:string)=>x.toLowerCase().includes(s)
 const out=nav.filter(n=>filtered(n.title)).map(x=>({name:x.title,tag:'导航',action:()=>go(x.id)}))
 if(!s)return out
 for(const x of root.dict.factors||[])if(filtered(x.title+x.name))out.push({name:x.title+'  /  '+x.name,tag:'因子',action:()=>go('research',x.name)})
 for(const [symbol,r] of symbols.value){
    if(filtered(symbol+r.name))out.push({name:r.name+'  ·  '+symbol,tag:'行情',action:()=>go('market',symbol)})
    if(out.length>=10)break
 }
 for(const j of root.jobs.slice(0,100))if(j.state==='succeeded'&&['evaluate','backtest','portfolio'].includes(j.kind)&&filtered(titleOf(j)))out.push({name:titleOf(j),tag:'实验',action:()=>selectResult(j.id)})
 return out.slice(0,14)
})
function openSearch(){
 root.modal=true;search.value=''
 setTimeout(()=>searchInput.value?.focus(),30)
}
function handle(e:KeyboardEvent){
 if(e.key==='Escape'){root.drawer=false;root.modal=false}
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&root.role){e.preventDefault();openSearch()}
}
let timer=0,ws:WebSocket|null=null
async function tick(){
 if(!root.role)return
 if(document.visibilityState==='visible')await refresh().catch(()=>{})
 if(!ws||ws.readyState===WebSocket.CLOSED)events()
 window.clearTimeout(timer)
 timer=window.setTimeout(tick,active.value.length||root.drawer?3500:20000)
}
function events(){
 if(!root.role||!('WebSocket' in window))return
 ws=new WebSocket('ws://'+location.host+'/api/events')
 ws.onmessage=()=>refresh().catch(()=>{})
 ws.onclose=()=>{root.event=''}
 ws.onopen=()=>{root.event='在线'}
}
async function login(ticket?:string){
 root.loading=true
 try{
   await enter(ticket)
   events()
   window.clearTimeout(timer)
   timer=window.setTimeout(tick,12000)
 }catch(e:any){if(ticket||root.role)say(e.message,true)}
 finally{root.loading=false;code.value=''}
}
function toggle(){
 root.collapsed=!root.collapsed
 storage.set('collapsed',root.collapsed)
}
onMounted(()=>{
 window.addEventListener('keydown',handle)
 const token=new URLSearchParams(location.hash.slice(1)).get('ticket')
 if(token)history.replaceState(null,'',location.pathname)
 login(token||undefined)
})
watch(route,()=>{window.scrollTo(0,0);root.modal=false})
watch(()=>root.role,role=>{if(!role){window.clearTimeout(timer);ws?.close()}})
onBeforeUnmount(()=>{window.removeEventListener('keydown',handle);window.clearTimeout(timer);ws?.close()})
</script>
<template>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
 <linearGradient id="brandFill" x2=".7" y2="1"><stop stop-color="#b7c3ff"/><stop offset="1" stop-color="#657beb"/></linearGradient>
 <symbol id="qm" viewBox="0 0 36 36"><path d="M18 1.5 32 9.5v16L18 34 4 25.5v-16Z" fill="url(#brandFill)"/>
 <path d="M10 21 16 13l5 6 6-8M19 25l8 5" stroke="#111827" stroke-linecap="round" stroke-linejoin="round" fill="none" stroke-width="3.1"/></symbol>
</defs></svg>
<div v-if="!root.role||root.loading" class="loginPage">
 <section class="loginBox stack"><div class="brand"><svg class="logo"><use href="#qm"/></svg><b>QuantMiner</b></div>
 <template v-if="root.loading"><div class="row dim"><LoaderCircle :size="18" class="spin"/>正在连接云端研究工作区…</div></template>
 <template v-else>
  <div><h2>连接自建研究服务</h2><p class="sub mt">此页面是界面源码预览。公开仓库没有内置服务器、账户或凭证。</p></div>
  <input v-model.trim="code" autocomplete="off" type="password" @keyup.enter="code&&login(code)" placeholder="一次性登录码" aria-label="一次性登录码">
  <button class="primary" :disabled="!code" @click="login(code)">进入工作台 <ArrowRight/></button>
  <span class="sub row"><ShieldCheck :size="15"/>不需要输入云服务器密码</span>
 </template></section>
</div>
<div v-else :class="['shell',{mini:root.collapsed}]">
 <aside class="sidebar">
  <div class="brand"><svg class="logo"><use href="#qm"/></svg><b>QuantMiner</b></div>
  <div class="cap">工作空间</div>
  <button v-for="n in nav.slice(0,-1)" :key="n.id" :class="['navButton',{here:route===n.id}]" :title="n.title" :aria-label="n.title" @click="go(n.id)">
   <component :is="n.icon"/><span>{{n.title}}</span>
  </button>
  <div class="sidebarFoot">
   <button :class="['navButton',{here:route==='settings'}]" title="系统设置" aria-label="系统设置" @click="go('settings')"><component :is="nav.at(-1).icon"/><span>系统设置</span></button>
   <div class="connection"><div class="line"><b class="row"><i :class="['dot',root.connected?'safe':'red']"/>云端工作区</b><Cloud :size="15" class="muted"/></div>
   <small>私人空间 · {{owner?'管理员':'只读'}}</small><div class="sub">研究版 {{short(root.status.snapshot?.version,8)}}</div></div>
  </div>
 </aside>
 <div class="workspace">
  <header class="topbar">
   <button class="icon hideTablet" @click="toggle" title="收合导航"><PanelLeft/></button>
   <h2>{{current?.title}}</h2><span class="sep hidePhone"/><span class="sub hidePhone">行情截至 {{tradingDay}}</span>
   <span class="grow"/>
   <button class="searchButton" @click="openSearch" title="搜索"><Search/><span>搜索证券、因子</span><kbd>Ctrl K</kbd></button>
   <button class="icon" @click="guard(()=>refresh(true))" aria-label="刷新" title="刷新"><RefreshCcw :class="{spin:root.refreshing}"/></button>
   <button class="icon" aria-label="消息" title="消息" @click="go('settings','alerts')"><Bell :class="{warn:daily?.state==='failed'||root.jobs[0]?.state==='failed'}"/></button>
   <button :class="{tickerBtn:active.length}" @click="guard(()=>inspect())" title="任务中心"><Layers3/><span class="hidePhone">任务中心</span><span v-if="active.length">{{active.length}}</span></button>
  </header>
  <main class="content">
    <div v-if="!root.connected" class="callout caution mb">与工作区的连接中断，当前显示上次成功读取的数据。<button class="link" @click="guard(()=>refresh(true))">重连</button></div>
    <component :is="pages[route]" v-if="root.dict.pools"/>
    <Blank v-else title="尚未读取到数据字典"><button @click="guard(()=>refresh(true))">重试</button></Blank>
  </main>
 </div>
 <Tasks v-if="root.drawer"/>
 <div v-if="root.modal" class="veil center" @click.self="root.modal=false"><div class="dialog stack">
  <div class="line"><h3>快速打开</h3><button class="icon" @click="root.modal=false"><X/></button></div>
  <input ref="searchInput" v-model="search" @keyup.enter="matches.length&&(matches[0].action(),root.modal=false)" placeholder="输入代码、名称、页面或实验">
  <button class="pure" v-for="(x,i) in matches" :key="i" @click="x.action();root.modal=false"><small>{{x.tag}}</small><span class="grow" style="text-align:left">{{x.name}}</span><ChevronRight/></button>
  <Blank title="没有找到匹配项" v-if="!matches.length"/>
 </div></div>
</div>
<div v-if="root.toast" role="status" class="toast" :class="{err:root.toast.err}">{{root.toast.text}}<button class="icon sm" @click="root.toast=null"><X/></button></div>
</template>
