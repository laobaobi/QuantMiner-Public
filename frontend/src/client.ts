import { reactive,ref,computed,markRaw } from 'vue'
import { LayoutDashboard,ChartCandlestick,Database,Blocks,FlaskConical,BriefcaseBusiness,BookOpenText,Settings2 } from 'lucide-vue-next'
export type RecordMap=Record<string,any>
export type Factor={name:string,window:number,weight:number,params?:Record<string,number>}
export const nav=[
 {id:'home',title:'首页总览',icon:LayoutDashboard},
 {id:'market',title:'市场行情',icon:ChartCandlestick},
 {id:'data',title:'数据中心',icon:Database},
 {id:'research',title:'投研中心',icon:Blocks},
 {id:'lab',title:'回测与实验',icon:FlaskConical},
 {id:'account',title:'投资管理',icon:BriefcaseBusiness},
 {id:'library',title:'知识中心',icon:BookOpenText},
 {id:'settings',title:'系统设置',icon:Settings2},
]
export const kinds:RecordMap={backtest:'策略回测',evaluate:'因子检验',portfolio:'组合回测',paper:'模拟结算',paper_open:'建立模拟账户',freeze:'发布研究版本',validate:'校验快照',document:'知识入库',repair:'定向补采',daily:'提交日更'}
export const states:RecordMap={running:'运行中',queued:'排队中',succeeded:'已完成',success:'通过',skipped:'跳过',failed:'失败',cancelled:'已取消',expired:'已到期',closed:'休市',passed:'通过',blocked:'阻断',active:'运行中',paused:'已暂停',stopped:'已停止',degraded:'有缺口',partial:'部分覆盖',upstream_failed:'上游失败',unknown:'待核实',complete:'完整',pending:'等待',normal:'正常',suspended:'停牌',submitted:'已提交'}
export const pools:RecordMap={stock:'沪深 A 股',equity:'股票 ETF',bond:'债券 ETF',gold:'黄金 ETF',cash:'货币 ETF',commodity:'商品 ETF',unknown:'其他及待核验'}
export const models:RecordMap={rank:'截面加权排名',ridge:'岭回归',trees:'梯度提升树',logit:'上涨概率 · 逻辑回归',lightgbm:'LightGBM 回归',lambdarank:'LambdaRank 排序',custom_elastic:'弹性网络 · Python'}
export const benchmarks:RecordMap={'000300.SH':'沪深 300','000905.SH':'中证 500','000852.SH':'中证 1000','399006.SZ':'创业板指','000001.SH':'上证指数','000016.SH':'上证 50','000688.SH':'科创 50','399001.SZ':'深证成指'}
export const storage={
 get(k:string,d:any=null){try{return JSON.parse(localStorage.getItem('qm.'+k)??'null')??d}catch{return d}},
 set(k:string,v:any){try{localStorage.setItem('qm.'+k,JSON.stringify(v))}catch{}}
}
export const route=ref('home')
export const routeArg=ref('')
function resolve(){
 const [r,arg]=location.hash.slice(1).split('/')
 route.value=nav.find(x=>x.id===r)?.id||'home'
 routeArg.value=arg||''
 document.title=(nav.find(x=>x.id===route.value)?.title||'工作台')+' · QuantMiner'
}
window.addEventListener('hashchange',resolve)
export function go(id:string,arg=''){
 location.hash=id+(arg?'/'+arg:'')
 resolve()
}
export const root=reactive<RecordMap>({role:'',me:{},status:{},jobs:[],market:{},dict:{},accounts:[],data:{},drawer:false,detail:null,
  connected:false,refreshing:false,revision:0,loading:true,modal:false,collapsed:storage.get('collapsed',false),event:'',toast:null})
export const owner=computed(()=>root.role==='owner')
export const snapshot=computed(()=>root.status.snapshot||root.me.snapshot||{})
export const tradingDay=computed(()=>snapshot.value.as_of||'')
export const complete=computed(()=>root.jobs.filter(j=>j.state==='succeeded'&&['backtest','portfolio','evaluate'].includes(j.kind)))
export const active=computed(()=>root.jobs.filter(j=>['queued','running'].includes(j.state)))
export const daily=computed(()=>root.status.flow?.runs?.find(x=>x.dag_id==='example_daily'))
export const recent=computed(()=>root.status.flow?.runs?.find(x=>x.dag_id==='example_daily'&&x.steps?.quality_gate&&x.steps?.research_checks!=='skipped'))
export const symbols=computed(()=>new Map<string,RecordMap>((root.market.data||[]).map(x=>[x.symbol,x])))
export const taskId=()=>crypto.randomUUID()
export const clone=(v:any)=>JSON.parse(JSON.stringify(v))
export const num=(n:any,dec=2)=>n==null||n===''||!Number.isFinite(Number(n))?'—':Number(n).toLocaleString('zh-CN',{minimumFractionDigits:dec,maximumFractionDigits:dec})
export const pct=(n:any,dec=2,sign=false)=>n==null||!Number.isFinite(+n)?'—':(sign&&+n>0?'+':'')+num(n*100,dec)+'%'
export const signed=(n:any,dec=2)=>n==null?'—':(n>0?'+':'')+num(n,dec)
export const short=(s:any,n=9)=>s?String(s).slice(0,n):'—'
export const toned=(n:any)=>n>0?'up':n<0?'down':''
export const compact=(n:any)=>n==null?'—':Math.abs(n)>=1e12?num(n/1e12,2)+' 万亿':Math.abs(n)>=1e8?num(n/1e8,2)+' 亿':Math.abs(n)>=1e4?num(n/1e4,2)+' 万':num(n,0)
export const bytes=(n:any)=>n==null?'—':n>=2**30?num(n/2**30,1)+' GiB':num(n/2**20,0)+' MiB'
export const dt=(s:any,year=false)=>!s?'—':new Date(typeof s==='number'?s*1000:String(s).replace(' ','T')).toLocaleString('sv-SE',{timeZone:'Asia/Shanghai'}).slice(year?0:5,16)
export const state=(s:any)=>states[s]||s||'等待'
export const money=(v:any)=>v==null?'—':'¥ '+num(v)
export const when=(s:any)=>String(s||'').slice(0,10)
export const poolName=(s:any)=>pools[s]||s||'—'
export const alias=(code:string)=>symbols.value.get(code)?.name||benchmarks[code]||code
export const titleOf=(j:any)=>j?.title||kinds[j?.kind]||'未命名'
let toastTimer=0
export function say(text:any,err=false){
 root.toast={text:String(text),err}
 window.clearTimeout(toastTimer)
 toastTimer=window.setTimeout(()=>root.toast=null,err?9000:3600)
}
export async function guard(fn:()=>any){
 try {return await fn()}catch(e:any){say(e?.message||'操作未完成',true)}
}
export async function api(path:string,body?:any,raw=false){
 const options:RequestInit={cache:'no-store',headers:{'X-Qm':'workbench'}}
 if(body!==undefined){
   options.method='POST'
   if(body instanceof FormData)options.body=body
   else{options.headers['Content-Type']='application/json';options.body=JSON.stringify(body)}
 }
 let response:Response
 try{response=await fetch('/api/'+path,options)}catch{throw Error('未连接自建服务。离线示例请运行 python demo.py。')}
 if(!response.ok){
   if(response.status===401) root.role=''
   const info=await response.json().catch(()=>null)
   throw Error(info?.detail||'服务响应异常 '+response.status)
 }
 return raw?response.blob():response.json()
}
export async function act(id:string,action:string){
 const v=await api('jobs/'+id,{action,request_id:taskId()})
 await refresh()
 if(!['archive','cancel'].includes(action)) inspect(v.id)
 return v
}
export async function submit(kind:string,payload:any,confirmation?:string){
 const v=await api('jobs',{kind,payload,confirmation,request_id:taskId()})
 await refresh()
 await inspect(v.id)
 return v.id
}
export async function inspect(id?:string){
 root.drawer=true
 root.detail=id?await api('jobs/'+id):null
}
export async function save(kind:string,body:any,row?:RecordMap){
 const result=await api('records/'+kind,{body,id:row?.id,rev:row?.rev})
 say(kind==='model_event'?'已记录第 '+result.body.step+' 次审核，模拟账户未改动':'已保存 · 第 '+result.rev+' 版')
 return result
}
export function exportFile(blob:Blob,name:string){
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob)
 a.download=name
 a.click()
 window.setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}
export function csv(headers:any[],rows:any[][],name:string){
 const escape=(v:any)=>{const s=String(v??'');return '"'+(typeof v==='string'&&/^\s*[=+@\-\t\r]/.test(s)?"'":'')+s.replaceAll('"','""')+'"'}
 exportFile(new Blob(['\ufeff'+[headers,...rows].map(row=>row.map(escape).join(',')).join('\r\n')],{type:'text/csv'}),name+'.csv')
}
export async function copy(s:string){
 try{await navigator.clipboard.writeText(s);say('已复制')}catch{say('浏览器未允许复制，请手动选择文本',true)}
}
export async function loadMarket(){
 const [market,data]=await Promise.all([api('market'),api('data')])
 root.market=markRaw(market)
 root.data=markRaw(data)
}
export async function refresh(all=false){
 if(root.refreshing||!root.role)return
 root.refreshing=true
 try{
   const [jobs,status,accounts]=await Promise.all([api('jobs?limit=250'),api('status'),api('paper')])
   const before=daily.value
   root.jobs=markRaw(jobs)
   root.status=markRaw(status)
   const flowChanged=before?.run_id!==daily.value?.run_id||before?.state!==daily.value?.state||
     JSON.stringify(before?.steps)!==JSON.stringify(daily.value?.steps)
   if(JSON.stringify(accounts.map(x=>x.revision))!==JSON.stringify(root.accounts.map(x=>x.revision)))root.accounts=markRaw(accounts)
   if(root.drawer&&root.detail)root.detail=await api('jobs/'+root.detail.job.id)
   root.connected=true
   if(all||root.market?.version!==status.snapshot?.version){
     const [dict]=await Promise.all([api('dictionary'),loadMarket()])
     root.dict=markRaw(dict)
     root.revision++
   }else if(flowChanged){
     root.data=markRaw(await api('data'))
   }
 }catch(e){root.connected=false;throw e}
 finally{root.refreshing=false}
}
export async function enter(code?:string){
 if(code)await api('login',{ticket:code})
 root.me=await api('me')
 root.role=root.me.role
 resolve()
 await refresh(true)
}
export function selectResult(id:string){
 root.drawer=false
 go('lab',id)
}
export const selectedJob=computed(()=>root.detail?.job)
export function tasksTitle(id:string){return titleOf(root.jobs.find(j=>j.id===id))}
export async function fetchResult(id:string){
 return await api('jobs/'+id+'/result')
}
