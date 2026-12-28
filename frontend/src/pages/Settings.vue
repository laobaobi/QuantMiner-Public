<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {Bell,Cpu,HardDrive,Radio,RotateCw,LogOut,Check,ChevronRight,Database,ShieldCheck,Cloud,Clock,Server} from 'lucide-vue-next'
import {root,active,owner,storage,routeArg,api,guard,dt,go,num,pct,bytes,refresh,inspect,titleOf,daily,short,snapshot,copy} from '../client'
const tab=ref('system'),seen=ref<string[]>(storage.get('alerts',[])),showRead=ref(false)
watch(routeArg,v=>{tab.value=['system','alerts','access'].includes(v)?v:'system'},{immediate:true})
const sys=computed(()=>root.status.system||{})
const alerts=computed(()=>{
 const rows=[]
 for(const j of root.jobs.filter(x=>x.state==='failed'||x.archived===false&&x.state==='succeeded'&&x.expires&&Date.parse(x.expires)-Date.now()<86400000&&['backtest','evaluate','portfolio'].includes(x.kind))){
    rows.push({id:j.id,when:j.finished,title:titleOf(j),message:j.error||'未归档实验将在 24 小时内到期',open:()=>inspect(j.id)})
 }
 for(const r of root.status.flow?.runs||[])if(r.dag_id==='example_daily'&&r.state==='failed'){
   rows.push({id:r.run_id,when:r.end_date,title:'Airflow 日更未通过',message:'查看源端回执和研究检查 · '+r.run_id,open:()=>go('data','pipeline')})
 }
 for(const a of root.accounts)if(a.book.stopped||a.book.date<snapshot.value.as_of&&a.state!=='stopped'){
   rows.push({id:a.id+'-'+a.revision+'-'+snapshot.value.as_of,when:a.updated,title:a.name,message:a.book.stopped?'回撤限制已触发':'账本截至 '+a.book.date+'，已有新行情，等待模拟结算',open:()=>go('account',a.id)})
 }
 if(sys.value.disk?.percent>75)rows.push({id:'disk-'+Math.floor(sys.value.disk.percent),when:sys.value.time,title:'数据盘空间提醒',message:'剩余 '+bytes(sys.value.disk.free),open:()=>go('data')})
 if(!sys.value.workers?.length)rows.push({id:'worker-'+String(sys.value.time).slice(0,13),when:sys.value.time,title:'研究进程未就绪',message:'按最近 75 秒心跳统计，工作进程可能正在重启或离线。',open:()=>go('settings','system')})
 return rows.sort((a,b)=>Date.parse(b.when)-Date.parse(a.when)).filter(x=>showRead.value||!seen.value.includes(x.id))
})
function mark(ids:string[]){
 seen.value=[...new Set([...seen.value,...ids])].slice(-500)
 storage.set('alerts',seen.value)
}
async function logout(){await api('logout',{});root.role='';history.replaceState(null,'',location.pathname);location.reload()}
</script>
<template>
<div class="stack">
 <div class="pageHead"><div><h1>系统设置</h1><p class="sub">云端工作区 · {{owner?'私人管理员':'只读访问'}} · 北京时间</p></div>
  <div class="tool"><button @click="guard(()=>refresh(true))"><RotateCw/>刷新</button><button @click="guard(logout)"><LogOut/>退出登录</button></div>
 </div>
 <Tabs v-model="tab" :items="{system:'运行状态',alerts:'消息中心',access:'访问与维护'}"/>
 <template v-if="tab==='system'">
  <div class="metrics">
   <Stat label="处理器" :value="num(sys.cpu,1)+'%'" :detail="sys.cpus+' 个虚拟核心'"><template #icon><Cpu/></template></Stat>
   <Stat label="可用内存" :value="bytes(sys.memory?.available)" :detail="'总计 '+bytes(sys.memory?.total)"><template #icon><Server/></template></Stat>
   <Stat label="数据盘可用" :value="bytes(sys.disk?.free)" :detail="'总计 '+bytes(sys.disk?.total)"><template #icon><HardDrive/></template></Stat>
   <Stat label="进度推送" :value="root.event?'已连接':'定时刷新'" :detail="dt(sys.time,true)"><template #icon><Radio/></template></Stat>
  </div>
  <Panel title="共享因子缓存" hint="相同代码、窗口、数据和证券范围可跨实验复用。最长保留 7 天，超限先清理最久未用的缓存。">
   <div class="row"><span>命中 {{num(sys.factor_cache?.hits||0,0)}} 次</span><span>· 计算 {{num(sys.factor_cache?.misses||0,0)}} 次</span><span>· {{num(sys.factor_cache?.items||0,0)}} 份因子值</span><span class="sub">{{bytes(sys.factor_cache?.bytes||0)}} / {{bytes(sys.factor_cache?.limit)}}</span></div>
   <p v-for="(error,file) in sys.factor_errors" :key="file" class="warning mt">因子文件加载失败 · {{file}} · {{error}}</p>
  </Panel>
  <div class="rows two">
   <Panel title="研究进程" hint="最近 75 秒有心跳的 Worker">
    <Grid :rows="sys.workers||[]" :cols="{name:'实例',heartbeat:'最近心跳'}" :format="{heartbeat:t=>dt(t,true)}"/>
   </Panel>
   <Panel title="任务状态" hint="控制库全量任务">
    <template #tools><button class="link" @click="inspect()">任务中心 <ChevronRight/></button></template>
    <Grid :rows="sys.tasks||[]" :cols="{state:'状态',n:'数量'}"><template #state="{value}"><Tag :code="value"/></template></Grid>
   </Panel>
   <Panel title="日更调度"><div class="line mb" v-for="r in root.status.flow?.dags"><code>{{r.dag_id}}</code><Tag :code="r.is_paused?'paused':'active'">{{r.is_paused?'已暂停':'已启用'}}</Tag></div>
    <p class="sub">example_daily 每天 19:30 触发。example_acceptance 是手动验收流程，通常暂停。</p></Panel>
   <Panel title="网络计数" hint="服务器接口累计字节，含内网和本机。不能用于核算公网流量。">
    <div class="line mb"><span class="dim">收到</span><b>{{bytes(sys.network?.bytes_recv)}}</b></div><div class="line"><span class="dim">发出</span><b>{{bytes(sys.network?.bytes_sent)}}</b></div>
   </Panel>
  </div>
  <Panel title="研究版本"><div class="line"><code>{{snapshot.version}}</code><button class="link" @click="copy(snapshot.version)">复制版本</button></div><p class="sub mt">研究截止 {{snapshot.as_of}} · 创建于 {{dt(snapshot.created,true)}} · {{num(snapshot.partitions,0)}} 个内容分区</p></Panel>
 </template>
 <template v-if="tab==='alerts'">
  <Panel title="站内提醒" hint="任务失败、归档到期、账本与行情不同步等。已读状态保存在本浏览器。">
   <template #tools><label class="check"><input type="checkbox" v-model="showRead">显示已读</label><button :disabled="!alerts.length" @click="mark(alerts.map(x=>x.id))"><Check/>全部已读</button></template>
   <div class="line item" v-for="a in alerts" :key="a.id">
    <Bell :class="seen.includes(a.id)?'muted':'warn'" :size="17"/>
    <div class="grow"><b>{{a.title}}</b> <small>{{dt(a.when,true)}}</small><p class="sub">{{a.message}}</p></div>
    <div class="tool"><button class="link" v-if="!seen.includes(a.id)" @click="mark([a.id])">已读</button><button @click="a.open()">查看 <ChevronRight/></button></div>
   </div>
   <Blank v-if="!alerts.length" title="没有待处理提醒"/>
  </Panel>
 </template>
 <template v-if="tab==='access'">
  <Panel title="公开源码版" hint="此界面不带云主机、连接配置或账户。">
    <p>可从仓库根目录运行合成数据示例。接入自有数据前需单独部署后端并配置访问权限。</p>
  </Panel>
 </template>
</div>
</template>
<style scoped>
.item{padding:15px 0;border-bottom:1px solid var(--line);gap:15px}
</style>
