<script setup lang="ts">
import {computed,ref,onMounted,watch} from 'vue'
import {RefreshCw,Copy,Database,HardDrive,Archive} from 'lucide-vue-next'
import {api,guard,copy,short,num,bytes,dt,pct,snapshot} from '../client'
const view=ref<any>(),busy=ref(false)
const cold=computed(()=>view.value?.cold),cache=computed(()=>view.value?.cache)
const last=computed(()=>view.value?.drill)
const hitRate=computed(()=>{
 const h=cache.value.hits||0,n=h+(cache.value.misses||0)
 return n?pct(h/n):'暂无访问'
})
const states={verified:'已确认',partial:'部分复用',unconfirmed:'暂无完整回执',invalid:'回执异常'}
const format={version:v=>short(v,12),objects:v=>num(v,0),bytes,overlap:bytes,created:v=>dt(v,true)}
async function load(){
 if(busy.value)return
 busy.value=true
 try{view.value=await api('storage/retention')}
 finally{busy.value=false}
}
onMounted(()=>guard(load))
watch(()=>snapshot.value.version,()=>guard(load))
</script>
<template>
<div v-if="view" class="stack">
 <div class="line wrap">
  <p class="sub">{{dt(view.checked,true)}} 核对 · 云端目录和本地回执分别计算</p>
  <button class="sm" :disabled="busy" @click="guard(load)"><RefreshCw/>刷新存储状态</button>
 </div>
 <div v-if="cold.version!==snapshot.version" class="callout caution">研究版已切换，以下为上次检查结果，请刷新。</div>
 <div class="metrics">
  <Stat label="可重建因子缓存" :value="bytes(cache.bytes||0)" :detail="'上限 '+bytes(cache.limit)+' · 命中 '+hitRate"><template #icon><Database/></template></Stat>
  <Stat label="当前研究版" :value="bytes(cold.bytes)" :detail="num(cold.objects,0)+' 个不可变对象'"><template #icon><Archive/></template></Stat>
  <Stat label="数据盘可用" :value="bytes(view.disk.free)" :detail="'发布预留 '+bytes(view.reserve)" :tone="view.disk.free<view.reserve?'warn':''"><template #icon><HardDrive/></template></Stat>
  <Stat label="系统盘可用" :value="bytes(view.system.free)" :detail="'总计 '+bytes(view.system.total)"/>
  <Stat label="冷归档待确认" :value="bytes(cold.pending_bytes)" :detail="num(cold.pending_objects,0)+' 个对象'"/>
 </div>
 <div class="rows two">
  <Panel title="本地冷归档" hint="仅统计通过完整校验并回传的版本。分批下载产生的断点保存在本机。">
   <template #tools><Tag :code="cold.state==='verified'?'passed':'review'">{{states[cold.state]}}</Tag></template>
   <div class="line wrap"><b>已确认 {{num(cold.confirmed_objects,0)}} / {{num(cold.objects,0)}}</b><b>{{pct(cold.objects?cold.confirmed_objects/cold.objects:0)}}</b></div>
   <div class="track"><div :style="{width:Math.min(100,100*(cold.confirmed_objects||0)/Math.max(1,cold.objects))+'%'}"></div></div>
   <p v-if="cold.receipt" class="sub">最近回执 {{dt(cold.receipt.received_at,true)}} · 版本 {{short(cold.receipt.version)}} · 传输 {{bytes(cold.receipt.transferred_bytes)}}</p>
   <p class="sub">{{cold.note}}</p>
   <p class="sub mt">云端会保留未确认分区和实验原始引用。这里不执行清理。回执只能证明上次核验，无法证明当前电脑在线。</p>
  </Panel>
  <Panel title="本地归档"><p class="sub">公开示例没有远程同步目标。请使用自建环境的归档方案。</p></Panel>
 </div>
 <Panel title="云端版本引用" hint="使用相同内容摘要的文件只保留一份。与当前版共享的容量已经计入各版逻辑大小。">
  <div class="row wrap mb">
   <Tag>{{view.count}} 个版本</Tag><Tag>去重后 {{bytes(view.unique)}}</Tag><Tag>合计复用 {{bytes(view.saved)}}</Tag>
   <small v-if="view.capped">只统计最近 30 个版本</small>
  </div>
  <Grid :rows="view.versions" :cols="{active:'使用状态',version:'版本',day:'数据截至',created:'创建时间',objects:'分区',bytes:'逻辑大小',overlap:'与当前版共享',total:'有效结果',kept:'已归档',settled:'模拟日结'}" :format="format" :size="8">
   <template #active="{value}"><Tag :code="value?'passed':''">{{value?'当前':'历史'}}</Tag></template>
   <template #version="{row}"><button class="link mono" @click="copy(row.version)">{{short(row.version,12)}}</button></template>
  </Grid>
 </Panel>
 <Panel title="迁移演练" hint="独立恢复、数据核对和回测复跑。演练副本用完即释放，不能用来替代异机备份。">
   <template v-if="last">
    <div class="row wrap"><Tag :code="last.same?'passed':'review'">{{last.same?'结果一致':'需复核'}}</Tag><b>{{last.full?'含原始数据湖':'仅研究版'}}</b>
     <span v-if="last.when">{{dt(last.when,true)}}</span><span>版本 {{short(last.version)}}</span>
    </div>
    <p>{{bytes(last.archive_bytes)}} · {{num(last.files,0)}} 个文件 · {{last.sets}} 张核心表 · {{last.control}} 张控制表</p>
    <p class="sub">解包 {{num(last.unpack_seconds/60,1)}} 分钟，复跑 {{last.days}} 个交易日，{{last.fills}} 笔成交。</p>
   </template>
   <Blank v-else title="尚未发现恢复演练报告"/>
 </Panel>
</div>
<Blank v-else-if="busy" title="核对分区引用与归档回执"/>
<button v-else @click="guard(load)">重试存储检查</button>
</template>
<style scoped>
.track{margin:12px 0;height:7px;border-radius:8px;background:var(--line);overflow:hidden}
.track>div{height:100%;background:#53cbb0}
p{line-height:1.7;overflow-wrap:anywhere}
</style>
