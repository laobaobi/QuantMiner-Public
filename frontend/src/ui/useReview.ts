import {ref,shallowRef,watch} from 'vue'
import {api} from '../client'

/** Read an immutable, version-bound report only when its section is opened. */
export function useReview(version:()=>string, resource:'fund-review'|'index-review'|'action-gaps',
                          validate?:(value:any)=>void) {
 const open=ref(false),data=shallowRef<any>(),issue=ref('')
 watch(version,()=>{data.value=null;issue.value=''},{flush:'sync'})
 watch([open,version],async([show,pin],_,cleanup)=>{
  let stale=false
  cleanup(()=>{stale=true})
  if(!show||!pin||data.value?.version===pin)return
  issue.value=''
  try{
   const next=await api('research/'+resource+'?version='+encodeURIComponent(pin))
   if(stale||pin!==version())return
   if(next.version!==pin||!Array.isArray(next.rows))throw Error('数据明细与当前研究版本不一致，请刷新。')
   validate?.(next)
   data.value=next
  }catch(e:any){if(!stale)issue.value=e?.message||'读取核验明细失败'}
 })
 return {open,data,issue}
}
