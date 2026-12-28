<script setup lang="ts">
defineProps<{modelValue:string,items:Record<string,any>,small?:boolean}>()
defineEmits(['update:modelValue'])
</script>
<template>
<div :class="['tabs',{small}]">
 <button v-for="(label,k) in items" :key="k" :class="{chosen:modelValue===k}" @click="$emit('update:modelValue',k)">{{label}}</button>
</div>
</template>
