<script setup lang="ts">
defineProps<{title?:string,hint?:string}>()
</script>
<template>
<section class="panel">
 <div v-if="title||$slots.head||$slots.tools" class="panelHead">
  <div><slot name="head"><h3>{{title}}</h3><div class="sub" v-if="hint">{{hint}}</div></slot></div>
  <div v-if="$slots.tools" class="tool"><slot name="tools"/></div>
 </div>
 <slot/>
</section>
</template>
