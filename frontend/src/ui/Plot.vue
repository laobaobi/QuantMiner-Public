<script setup lang="ts">
import {onMounted,onBeforeUnmount,watch,shallowRef,ref,nextTick} from 'vue'
import {init,use} from 'echarts/core'
import {CanvasRenderer} from 'echarts/renderers'
import {LineChart,BarChart,PieChart,CandlestickChart,ScatterChart,HeatmapChart} from 'echarts/charts'
import {GridComponent,LegendComponent,TooltipComponent,DataZoomComponent,MarkLineComponent,VisualMapComponent,MarkPointComponent} from 'echarts/components'
use([CanvasRenderer,LineChart,BarChart,PieChart,CandlestickChart,ScatterChart,HeatmapChart,
 GridComponent,LegendComponent,TooltipComponent,DataZoomComponent,MarkLineComponent,VisualMapComponent,MarkPointComponent])
const props=withDefaults(defineProps<{option:any,height?:number,group?:string}>(),{height:270})
const emit=defineEmits(['select'])
const el=ref<HTMLElement>(),chart=shallowRef<any>()
let observer:ResizeObserver
function apply(){
 if(!el.value||!el.value.clientWidth||!props.option)return
 if(!chart.value){
   chart.value=init(el.value,null,{renderer:'canvas',devicePixelRatio:Math.min(window.devicePixelRatio||1,2)})
   chart.value.on('click',(p:any)=>emit('select',p))
 }
 chart.value.setOption(props.option,{notMerge:true,lazyUpdate:false})
}
onMounted(()=>{
 observer=new ResizeObserver(()=>{
   if(!chart.value)apply()
   if(el.value?.clientWidth)chart.value?.resize()
 })
 observer.observe(el.value!)
 nextTick(apply)
})
watch(()=>props.option,()=>nextTick(apply))
onBeforeUnmount(()=>{observer?.disconnect(); chart.value?.dispose()})
</script>
<template><div ref="el" class="plot" :style="{height:height+'px'}"/></template>
