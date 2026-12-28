<script setup lang="ts">
import {state} from '../client'
defineProps<{code?:string}>()
</script>
<template><span class="tag" :class="code"><slot>{{state(code)}}</slot></span></template>
