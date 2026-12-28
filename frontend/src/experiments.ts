import {ref} from 'vue'
import {root,tradingDay,clone,go,snapshot,symbols,RecordMap} from './client'
export const costNames={
 commission_bps:'佣金 (bp)',min_commission:'最低佣金 (元)',sell_tax_bps:'股票卖出税 (bp)',
 transfer_bps:'股票过户费 (bp)',slippage_bps:'单边滑点 (bp)',impact_bps:'冲击系数 (bp)'
}
export const executions={open:'次日开盘',close:'次日收盘',vwap:'次日全日 VWAP',twap:'5 分钟窗口 TWAP',window_vwap:'5 分钟窗口 VWAP',limit:'次日开盘限价'}
export const optimizers={risk_parity:'风险预算 / 风险平价',hrp:'分层风险平价',min_variance:'最小方差',mean_variance:'均值方差',max_sharpe:'最大夏普',max_diversification:'最大分散化',cvar:'最小 CVaR'}
export const weights={equal:'等权',rank:'排名加权',score:'评分 Softmax',market_cap:'总市值加权',inverse_vol:'波动率倒数',manual:'指定证券权重',...optimizers}
export const poolTypes=['stock','equity','bond','gold']
export function costs(){
 return {commission_bps:2.5,min_commission:5,sell_tax_bps:5,transfer_bps:.1,slippage_bps:2,impact_bps:0,
   participation:.02,execution:'open',limit_bps:50,window_from:'09:35',window_to:'10:00'}
}
export function factor(name='momentum',window=20,weight=1){return {name,window,weight}}
export function pool(budget:number,count=10,symbols:string[]=[]):RecordMap{
 return {budget,count,symbols,declared:false,retain:0,weight:'equal',require_full:false,allocations:{},min_amount:0,max_weight:1,factors:[]}
}
export function sample(){
 return [] as string[]
}
export const presets={market:'全市场动量',small:'自定股票池',etf:'股债金 ETF',fixed_etf:'自定 ETF 名单',mixed:'股票 + ETF',ml:'时间切分模型'}
export function preset(type='market'):RecordMap{
 const end=tradingDay.value,year=Number(end.slice(0,4)),start=(year-1)+end.slice(4)
 const data:RecordMap={
  title:presets[type]||'新实验',start,end,version:null,pools:{stock:pool(1)},factors:[factor()],horizon:5,rebalance:5,
  capital:1000000,benchmark:'000300.SH',costs:costs(),model:'rank',train_end:null,validation_end:null,refit_days:0,min_history:20,
  max_exposure:1,period:'sessions',covariance:'shrink',risk_window:60,vol_target:null,trade_band:0,drawdown_stop:null,exclude_st:true,confirmed_etf_status:false,fund_signal:'unit',valuation_knowledge:'reconstructed',views:[],target_mode:'fixed',sensitivity:false
 }
 if(type==='small')data.pools.stock=pool(1,4,sample())
 if(['etf','mixed'].includes(type)){
   const f=type==='mixed'?.5:1
   data.pools={equity:pool(.4*f,2),bond:pool(.4*f,2),gold:pool(.2*f,2)}
   if(type==='mixed')data.pools.stock=pool(.5)
   data.start=etfStart()||start
   data.horizon=1;data.rebalance=2
 }
 if(type==='fixed_etf'){
   data.pools={equity:pool(1/3,1),bond:pool(1/3,1),gold:pool(1/3,1)}
   for(const p of Object.values<any>(data.pools))p.declared=true
   data.start=(year-1)+'-01-02';data.rebalance=20
 }
 if(type==='ml'){
   data.pools.stock=pool(1,4,sample())
   data.model='ridge';data.factors.push(factor('low_vol'))
   data.start=(year-2)+'-01-01';data.train_end=(year-1)+'-06-30';data.validation_end=(year-1)+'-12-31'
   data.refit_days=63
 }
 return data
}
export function etfStart(){
 const t=root.data.panel?.tables?.find(t=>t.name==='etf_profiles')
 return t?.first_observable_session||t?.first_day||''
}
export const scratch=ref<RecordMap>()
export const compareList=ref<string[]>([])
export const paperIntent=ref<any>()
export const knowledgeIntent=ref<any>()
export function draft(spec:RecordMap){
 scratch.value=clone(spec)
 go('lab','new')
}
export function plannedViews(report:any){
 const plans=report?.strategies?Object.values<any>(report.strategies):[report?.spec]
 return plans.flatMap(p=>['views','posterior'].includes(p?.target_mode)
  ?(p.views||[]).map(v=>({...v,strategy:p.title})):[])
}
export function pureDraft(report:any){
 if(!report?.shadow||report.mix)return
 draft({...report.spec,views:[],target_mode:'fixed',sensitivity:false,
    title:('纯量化对照 · '+report.spec.title).slice(0,80)})
}
export function simulate(jobId:string,spec:RecordMap){
 paperIntent.value={jobId,spec:clone(spec)}
 go('account','open')
}
export function linkNote(id:string,title:string,kind='experiment'){
 knowledgeIntent.value={related:[id],title,kind}
 go('library','new')
}
export function compareIntent(id:string){
 compareList.value=[...new Set([...compareList.value,id])].slice(-8)
 go('lab','compare')
}
export function fromSymbol(code:string){
 const group=symbols.value.get(code)?.pool||'stock'
 const spec=preset(group==='stock'?'small':'etf')
 spec.title='观察 · '+code
 spec.pools={[group]:pool(1,1,[code])}
 return spec
}
