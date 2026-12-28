<script setup lang="ts">
defineProps<{label:string,value:any,unit?:string,detail?:any,tone?:string}>()
</script>
<template>
<div class="stat"><div class="line"><span>{{label}}</span><slot name="icon"/></div>
<div :class="['number',tone]">{{value??'—'}} <small v-if="unit">{{unit}}</small></div>
<div class="sub" v-if="detail!=null||$slots.default"><slot>{{detail}}</slot></div>
</div>
</template>
