/** Exact overlap only. Returns and drawdown both start at the first common close. */
export type Mark = {
 date:string, version:string, equity:number, cash:number, receivable:number,
 fees:number, slippage:number
}

export function pairedHistory(primary:Mark[], other:Mark[]){
 if(!primary.length || !other.length) return {error:'双方尚无可供比较的日终记录。'}
 for(const series of [primary, other]){
   if(series.some((r,i)=>!r.date||!r.version||(i>0&&series[i-1].date>=r.date)||
      ![r.equity,r.cash,r.receivable,r.fees,r.slippage].every(Number.isFinite)||r.equity<=0)){
     return {error:'账本日期、金额或版本异常，暂缓比较。'}
   }
 }
 const from=primary[0].date>other[0].date?primary[0].date:other[0].date
 const to=primary.at(-1)!.date<other.at(-1)!.date?primary.at(-1)!.date:other.at(-1)!.date
 const crop=(rows:Mark[])=>rows.filter(r=>r.date>=from&&r.date<=to)
 const a=crop(primary), b=crop(other)
 if(a.length<2||b.length<2)return {error:'至少需要两个共同的交易日收盘记录。'}
 if(a.length!==b.length||a.some((v,i)=>v.date!==b[i].date)){
   return {error:'重合区间的交易日记录不齐，无法逐日对齐。请先核对缺失日期。'}
 }
 function summary(x:Mark[]){
   const start=x[0].equity, end=x.at(-1)!
   let peak=start, trough=0, cost=0
   for(const r of x.slice(1)){
     peak=Math.max(peak,r.equity)
     trough=Math.min(trough,r.equity/peak-1)
     cost+=r.fees+r.slippage
   }
   return {start,end:end.equity,pnl:end.equity-start,net:end.equity/start-1,dd:trough,
      exposure:(end.equity-end.cash-end.receivable)/end.equity,cost,
      line:x.map(r=>r.equity/start-1)}
 }
 const left=summary(a), right=summary(b)
 return {from,to,dates:a.map(r=>r.date),left,right,disjoint:a.filter((r,i)=>r.version!==b[i].version).length}
}
