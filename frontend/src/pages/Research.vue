<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {FlaskConical,BookOpen,Copy,Plus,ArrowRight,Code2,Save,Folder,Layers,Archive,GitBranch,BarChart3,ChartNoAxesCombined} from 'lucide-vue-next'
import {root,complete,owner,routeArg,go,api,guard,num,dt,pct,short,toned,copy,alias,benchmarks,pools,save,inspect,clone,selectResult,fetchResult,models,poolName,tradingDay,say} from '../client'
import {scratch,preset,factor,draft,linkNote} from '../experiments'
import Factors from '../ui/Factors.vue'
import PaperLinks from '../ui/PaperLinks.vue'
import Challenger from '../ui/Challenger.vue'
import DraftReview from '../ui/DraftReview.vue'
import Handbook from '../ui/Handbook.vue'
import Views from '../ui/Views.vue'
const tabs=computed(()=>({factors:'因子库',...(owner.value?{drafts:'个人草稿'}:{}),recipes:'因子组合',models:'模型库',strategy:'策略库',pool:'标的池',views:'研究观点',ops:'公共算法'}))
const tab=ref('factors'),filter=ref(''),category=ref(''),selected=ref('momentum'),panel=ref('intro')
const factors=computed(()=>root.dict.factors||[])
const fieldMap=computed(()=>Object.fromEntries(root.dict.fields.map(x=>[x.key,x])))
const categories=computed<any[]>(()=>[...new Set(factors.value.map(f=>f.category))])
const filtered=computed(()=>factors.value.filter(x=>(!category.value||x.category===category.value)&&
 (x.name+x.title+x.category).toLowerCase().includes(filter.value.toLowerCase())))
const active=computed(()=>factors.value.find(x=>x.name===selected.value)||factors.value[0])
const activeRows=computed(()=>complete.value.flatMap(j=>Object.entries<any>(j.summary?.evaluations||{}).map(([g,v])=>({
  id:j.id,title:j.title,created:j.created,model:j.summary.model,version:j.summary.version,
  code:j.summary.code,g,coverage:v.coverage,days:v.rank_ic?.n,score:v.rank_ic?.mean,date:v.date,mse:v.validation_mse,features:v.feature_ic
}))))
const factorHistory=computed(()=>activeRows.value.flatMap(x=>Object.entries<any>(x.features||{}).filter(([name])=>name.startsWith(selected.value+'_')).map(([name,r])=>({...x,name,ic:r.mean,n:r.n,ir:r.ir}))))
const recipe=ref<any>({title:'',category:'个人组合',notes:'',factors:[factor(),factor('low_vol')]})
const recipes=ref<any[]>([]),strategies=ref<any[]>([]),users=ref<any[]>([]),selection=ref<any>()
const fmt={created:v=>dt(v),version:v=>short(v),coverage:v=>pct(v),g:poolName,ic:v=>num(v,4),ir:v=>num(v,3),score:v=>num(v,4),mse:v=>num(v,8),code:v=>short(v,7),model:v=>models[v]}
const statuses={draft:'草稿',testing:'验证中',paper:'已选模拟',retired:'已停用'}
async function load(){
 const [a,b,c]=await Promise.all([api('records/recipe'),api('records/strategy'),api('records/watch')])
 recipes.value=a;strategies.value=b;users.value=c
}
function start(fs:any[],title:string){
 const spec=preset()
 spec.title=title
 spec.factors=clone(fs)
 draft(spec)
}
async function remember(){
 await save('recipe',recipe.value)
 await load()
}
function add(){
 if(!recipe.value.factors.some(r=>r.name===selected.value))recipe.value.factors.push(factor(selected.value))
 tab.value='recipes'
}
async function saveStrategy(){
 await save('strategy',selection.value.body,selection.value)
 await load()
 selection.value=null
}
function watchIntent(){
 const s=preset()
 const groups:Record<string,any>={}
 const missing=[]
 for(const code of users.value[0]?.body?.symbols||[]){
   const key=root.market.data.find(x=>x.symbol===code)?.pool
   if(!root.dict.pools[key]){missing.push(code);continue}
   if(!groups[key])groups[key]={...clone(s.pools.stock),symbols:[],count:0}
   groups[key].symbols.push(code);groups[key].count=Math.min(10,groups[key].symbols.length)
 }
 const n=Object.keys(groups).length
 if(!n)throw Error('没有属于当前四个研究池的自选标的')
 if(missing.length)throw Error('请先在自选中移除未登记研究资产 '+missing.join('、'))
 for(const g of Object.values(groups))g.budget=1/n
 s.pools=groups;s.title='自选样本验证'
 draft(s)
}
watch(routeArg,value=>{
 if(Object.hasOwn(tabs.value,value))tab.value=value
 else if(factors.value.some(f=>f.name===value)){selected.value=value;tab.value='factors';panel.value='intro'}
},{immediate:true})
watch([routeArg,strategies],([s,options])=>{
 if(!s.startsWith('strategy~'))return
 tab.value='strategy'
 const target=options.find(x=>x.id===s.slice(9))
 if(target)selection.value={...clone(target),title:target.body.title}
},{immediate:true})
onMounted(()=>guard(load))
</script>
<template>
<div class="stack">
 <div class="pageHead"><div><h1>投研中心</h1><p class="sub">维护 Python 因子、模型、策略模板与观点，实验统一在回测中心执行。</p></div>
 <div class="tool"><button @click="tab='ops'"><BookOpen/>开发手册</button><button class="primary" @click="go('lab','new')"><FlaskConical/>新建实验</button></div></div>
 <Tabs v-model="tab" :items="tabs"/>
 <DraftReview v-if="tab==='drafts'&&owner"/>
 <div class="rows reverse" v-if="tab==='factors'">
  <Panel title="已注册因子" :hint="factors.length+' 个 · 按研究类别浏览'">
   <input v-model="filter" type="search" placeholder="名称、标识或类别">
   <div class="row wrap mt mb"><button class="sm" :class="{primary:!category}" @click="category=''">全部</button><button class="sm" v-for="c in categories" :class="{primary:c===category}" @click="category=c">{{c}}</button></div>
   <div class="factorList"><button v-for="f in filtered" :key="f.name" class="factor" :class="{on:f.name===selected}" @click="selected=f.name">
    <div><b>{{f.title}}</b><code>{{f.name}}</code></div><Tag>{{f.category}}</Tag>
   </button></div>
   <Blank v-if="!filtered.length" title="无匹配因子"/>
  </Panel>
  <div class="stack" v-if="active">
   <Panel :title="active.title" :hint="active.name+' · '+active.category">
    <template #tools><Tag :code="active.private?'primary':''">{{active.private?'个人 · 私有':'内置'}}</Tag><button @click="add"><Plus/>组合</button><button class="primary" @click="start([factor(selected)],active.title)"><FlaskConical/>带入实验</button></template>
    <div class="formula">{{active.formula}}</div>
    <div class="tool mt" v-if="Object.keys(active.parameters||{}).length">
      <Tag v-for="(p,k) in active.parameters" :key="k">{{p.title}} · {{k}} = {{p.default}} · {{p.low}} 至 {{p.high}}</Tag>
      <small>可在组合和实验中独立配置</small>
    </div>
    <Tabs small v-model="panel" :items="{intro:'Python 源码',records:'检验历史'}"/>
    <template v-if="panel==='intro'">
     <pre>{{active.source}}</pre><div class="tool"><button class="link" @click="copy(active.source)"><Copy/>复制代码</button><button class="link" @click="linkNote(active.note_key,active.title,'note')">关联研究笔记 <ArrowRight/></button></div>
     <PaperLinks :subject="'factor:'+active.name" :pin="active.note_key"/>
     <h4 class="mt mb">数据依赖</h4>
     <Grid :rows="active.inputs.map(k=>fieldMap[k])" :cols="{key:'逻辑字段',title:'含义',source:'数据来源',unit:'单位',note:'口径'}"/>
    </template>
    <Grid class="mt" v-else :rows="factorHistory" :cols="{name:'参数',g:'池',date:'截止',ic:'Rank IC',n:'有效期数',ir:'ICIR',code:'代码版'}" :format="fmt" selectable @choose="r=>selectResult(r.id)" empty="还没有包含此因子的已完成检验"/>
   </Panel>
   <Panel title="如何新增个人因子" hint="草稿写在 VS Code，只有经你核验和安装的代码可以参与实验。">
    <ol><li>公开示例仅使用仓库内置因子。自建环境请单独配置草稿目录。</li>
    <li>参考 <code>quantminer/factors.py</code>，使用唯一标识、中文分类和输入字段声明。</li>
    <li>自建环境才可安装扩展。公开演示不会加载任何个人因子。</li></ol>
    <button class="link" v-if="owner" @click="tab='drafts'">打开个人草稿 <ArrowRight/></button> <button class="link" @click="tab='ops'">查看完整 Python 模板 <ArrowRight/></button>
   </Panel>
  </div>
 </div>
 <template v-if="tab==='recipes'">
  <Panel title="创建私有因子组合" hint="截面权重可以为负。使用机器学习时，所选因子作为特征。">
   <div class="rows two"><div class="stack"><label>组合名称<input v-model.trim="recipe.title" placeholder="例如，动量与低波动"></label><label>类别<input v-model="recipe.category"></label><label>研究假设<textarea v-model="recipe.notes" rows="3"/></label></div>
   <Factors :values="recipe.factors"/></div>
   <div class="tool mt"><button :disabled="!owner||!recipe.title" @click="guard(remember)"><Save/>保存组合</button><button class="primary" @click="start(recipe.factors,recipe.title||'多因子实验')">带入实验 <ArrowRight/></button></div>
  </Panel>
  <Panel title="已保存的因子组合"><Grid :rows="recipes.map(r=>({id:r.id,...r.body,updated:r.updated}))" :cols="{title:'名称',category:'分类',factors:'因子',notes:'假设',updated:'更新时间'}" :format="{updated:v=>dt(v),factors:v=>v.map(f=>[f.name+' ('+f.window+')',...Object.entries(f.params||{}).map(([k,v])=>k+'='+v)].join(' ')).join(' + ')}">
   <template #actions="{row}"><button class="link" @click="start(row.factors,row.title)">带入实验</button></template>
  </Grid></Panel>
 </template>
 <template v-if="tab==='models'">
  <Challenger/>
  <div class="rows three">
   <Panel v-for="(label,k) in models" :title="label" :hint="({rank:'因子按截面百分位加权',ridge:'线性模型 · L2 正则',trees:'直方图梯度提升树',logit:'分类 · 未来收益为正的概率',lightgbm:'树模型回归 · 样本外特征贡献',lambdarank:'按交易日分组的相对排序',custom_elastic:'本地 Python 扩展 · L1 与 L2 正则'})[k]">
    <b class="accent">{{activeRows.filter(j=>j.model===k).length}}</b> <small>条分池汇总</small>
    <div class="mt"><button class="link" @click="draft({...preset(k==='rank'?'market':'ml'),model:k,title:label+' 研究'})">新建研究 <ArrowRight/></button></div>
   </Panel>
  </div>
  <Panel title="模型运行记录" hint="每行对应一次已完成实验的一个资产池。选择记录可查看验证集、重训窗口与样本外检验。">
   <Grid :rows="activeRows.filter(r=>r.model!=='rank')" :cols="{title:'实验',g:'资产池',model:'模型',date:'预测截至',coverage:'覆盖率',mse:'验证 MSE',score:'样本外 Rank IC',version:'数据版',code:'代码版'}" :format="fmt" selectable @choose="r=>selectResult(r.id)"/>
  </Panel>
 </template>
 <template v-if="tab==='strategy'">
  <Panel title="策略模板" hint="策略保存参数与数据版本。修改后需重新检验，已运行的模拟账户不随模板变更。">
   <template #tools><button @click="go('lab','mix')"><Layers/>跨策略预算</button><button class="primary" @click="go('lab','new')"><Plus/>新建模板</button></template>
   <Grid :rows="strategies.map(x=>({...x,title:x.body.title,model:x.body.spec.model,pools:Object.keys(x.body.spec.pools).map(poolName).join(' / '),status:x.body.status}))"
     :cols="{title:'模板',model:'模型',pools:'资产池',status:'阶段',rev:'修订',updated:'最后修改'}" :format="{updated:v=>dt(v,true),model:v=>models[v],status:v=>statuses[v]}">
    <template #actions="{row}"><button class="link" @click="selection=clone(row)">详情</button><button class="link" @click="draft(row.body.spec)">带入实验</button></template>
   </Grid>
  </Panel>
  <Panel v-if="selection" :title="selection.title" :hint="selection.id">
   <div class="stack"><label>研究阶段<select v-model="selection.body.status"><option v-for="(v,k) in statuses" :value="k">{{v}}</option></select></label>
    <label>备注<textarea v-model="selection.body.notes" rows="4"></textarea></label>
    <div class="tool"><button @click="linkNote('strategy:'+selection.id+'@'+selection.rev,selection.title,'note')">记录思路</button><button class="primary" @click="guard(saveStrategy)" :disabled="!owner">保存修订</button></div>
    <PaperLinks :subject="'strategy:'+selection.id" :pin="'strategy:'+selection.id+'@'+selection.rev"/>
    <details><summary>实验配置</summary><pre>{{JSON.stringify(selection.body.spec,null,2)}}</pre></details>
   </div>
  </Panel>
  <Panel title="策略复盘"><p class="sub">在具体报告的「复盘与文献」中记录假设、结果、保留或修改意见。在知识中心可以再关联论文与笔记。</p><button class="link mt" @click="go('lab','history')">查看实验记录 <ArrowRight/></button></Panel>
 </template>
 <template v-if="tab==='pool'">
   <div class="rows two">
    <Panel v-for="(name,k) in root.dict.pools" :title="name" :hint="'快照 '+tradingDay+' · 日线有记录'">
     <div class="line"><h2>{{num(root.market.pools[k],0)}} <small>只</small></h2><button class="link" @click="go('market','pool-'+k)">查看证券 <ArrowRight/></button></div>
     <p class="sub mt">{{k==='stock'?'依交易日对上市、退市、风险状态、成交与历史长度逐项判断。':'逐日使用当时已获取的目录，最长沿用 7 个自然日。缺少历史分类时阻断。'}}</p>
    </Panel>
   </div>
   <Panel title="我的自选" hint="自选用作指定样本研究，不作为历史市场的完整成分。">
    <template #tools><button class="link" @click="go('market','watch')">修改自选</button><button :disabled="!users[0]?.body.symbols.length" @click="guard(watchIntent)">带入实验</button></template>
    <div class="row wrap"><button v-for="c in users[0]?.body.symbols" @click="go('market',c)">{{c}} · {{alias(c)}}</button></div>
    <Blank v-if="!users[0]?.body.symbols.length" title="尚无自选证券" detail="在市场行情里点击星标添加。"/>
   </Panel>
 </template>
 <Views v-if="tab==='views'"/>
 <Handbook v-if="tab==='ops'"/>
</div>
</template>
<style scoped>
.factorList{display:grid;gap:4px;max-height:730px;overflow:auto}
.factor{width:100%;justify-content:space-between;text-align:left;white-space:normal;background:transparent;border-color:transparent;padding:10px}
.factor code{display:block;color:var(--dim);margin-top:2px;overflow-wrap:anywhere}
.factor.on{background:#202d4e;border-color:#354772}.formula{border-radius:9px;padding:21px;background:#0e1523;border:1px solid var(--line);font-size:18px;font-family:var(--mono);color:#becaff;margin:12px 0 18px;text-align:center}
ol{padding-left:22px;line-height:2.1;font-size:13px;color:#c1cce2}
</style>
