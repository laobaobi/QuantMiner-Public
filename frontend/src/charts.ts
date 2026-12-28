import {num,pct,compact} from './client'
export const colors=['#899cff','#37d5b2','#f6be69','#c398fc','#52b9f6','#eb7b91','#a7b9cd']
export const rise='#f47683',fall='#4ac7a1',blue='#65a3fa'
const axisLabel={color:'#8995aa',fontSize:11,hideOverlap:true}
const splitLine={lineStyle:{color:'#222c3b',type:'dashed'}}
const legend={top:0,left:0,itemWidth:14,itemHeight:7,textStyle:{color:'#a7b2c9',fontSize:11},icon:'roundRect'}
const tooltip={trigger:'axis',confine:true,renderMode:'richText',backgroundColor:'#1b2435',borderWidth:1,borderColor:'#344360',textStyle:{color:'#eef3ff',fontSize:12}}
export const common={animation:false,color:colors,textStyle:{fontFamily:'Inter, Microsoft YaHei, sans-serif'},tooltip}
export function line(dates:any[],series:any[],unit='%',zoom=false){
 const percent=unit==='%'
 const small=unit==='decimal'
 const fmt=(v:any)=>v==null?'—':percent?pct(v):small?num(v,4):num(v,2)
 return {...common,tooltip:{...tooltip,valueFormatter:fmt},
 legend:series.length>1?legend:undefined,
 grid:{top:series.length>1?42:14,left:8,right:14,bottom:zoom?52:8,containLabel:true},
 xAxis:{type:'category',boundaryGap:series.some(s=>s.type==='bar'),data:dates,axisTick:{show:false},axisLabel,
 axisLine:{lineStyle:{color:'#303b50'}}},
 yAxis:{type:'value',scale:true,splitNumber:4,axisLabel:{...axisLabel,formatter:(v:number)=>percent?pct(v,1):small?num(v,3):compact(v)},splitLine},
 dataZoom:zoom?[{type:'inside',zoomOnMouseWheel:'ctrl'},{type:'slider',height:17,bottom:6,borderColor:'#253146',fillerColor:'#778efd2b',textStyle:{color:'#929eb3'},showDetail:false}]:[],
 series:series.map((s,i)=>({type:'line',symbol:'none',showSymbol:false,lineStyle:{width:1.9},barMaxWidth:25,
  emphasis:{focus:'series'},itemStyle:{color:colors[i%colors.length]},...s}))}
}
export function area(dates:any[],data:any[],name:string,unit='%',color=colors[0],zoom=false){
 return line(dates,[{name,data,itemStyle:{color},areaStyle:{color:{type:'linear',x:0,y:0,x2:0,y2:1,
 colorStops:[{offset:0,color:color+'45'},{offset:1,color:color+'02'}]}}}],unit,zoom)
}
export function spark(values:number[],color=colors[0]){
 return {...common,tooltip:{show:false},grid:{top:4,left:1,right:1,bottom:2},
 xAxis:{type:'category',show:false,boundaryGap:false},yAxis:{type:'value',show:false,scale:true},
 series:[{type:'line',symbol:'none',showSymbol:false,lineStyle:{width:1.6,color},areaStyle:{color:color+'15'},data:values}]}
}
export function ring(rows:any[]){
 return {...common,tooltip:{...tooltip,trigger:'item'},legend:{...legend,orient:'vertical',top:'center',left:'56%'},
 series:[{type:'pie',center:['28%','50%'],radius:['55%','78%'],label:{show:false},padAngle:3,
 itemStyle:{borderRadius:4},data:rows}]}
}
export function candles(rows:any[],trades:any[]=[],label='原价'){
 const stamps=rows.map(x=>String(x.stamp).replace('T',' ').slice(0,16))
 const bar=rows.map(r=>[r.open,r.close,r.low,r.high])
 const axis={type:'category',data:stamps,axisTick:{show:false},axisLine:{lineStyle:{color:'#303b50'}}}
 const price=(n:number)=>rows.map((r,i)=>i<n-1?null:+(rows.slice(i-n+1,i+1).reduce((a,b)=>a+b.close,0)/n).toFixed(3))
 return {...common,legend,axisPointer:{link:[{xAxisIndex:'all'}]},tooltip:{...tooltip,axisPointer:{type:'cross'}},
 grid:[{top:45,left:73,right:12,height:'55%'},{top:'72%',left:73,right:12,height:'13%'}],
 xAxis:[{...axis,axisLabel:{show:false}},{...axis,gridIndex:1,axisLabel}],
 yAxis:[{scale:true,axisLabel,splitLine},{gridIndex:1,axisLabel:{...axisLabel,formatter:compact},splitNumber:2,splitLine}],
 dataZoom:[{type:'inside',xAxisIndex:[0,1],start:55,end:100,zoomOnMouseWheel:'ctrl'},{type:'slider',height:18,bottom:2,xAxisIndex:[0,1],start:55,end:100,showDetail:false}],
 series:[{type:'candlestick',name:label,data:bar,itemStyle:{color:rise,color0:fall,borderColor:rise,borderColor0:fall},
 markPoint:{symbolSize:32,data:trades.filter(x=>stamps.includes(x.date)).map(t=>({name:t.qty>0?'买入':'卖出',value:t.qty>0?'买':'卖',coord:[t.date,t.price],itemStyle:{color:t.qty>0?rise:blue}}))}},
 ...[5,20,60].map((n,i)=>({type:'line',name:'MA'+n,showSymbol:false,data:price(n),lineStyle:{width:1},itemStyle:{color:colors[i]}})),
 {type:'bar',name:'成交量',xAxisIndex:1,yAxisIndex:1,data:rows.map(r=>({value:r.volume,itemStyle:{color:r.close>=r.open?rise:fall}}))}]}
}
