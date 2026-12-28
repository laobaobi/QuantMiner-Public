<script setup lang="ts">
import {Inbox} from 'lucide-vue-next'
defineProps<{title?:string,detail?:string}>()
</script>
<template><div class="blank"><Inbox :size="25"/><b>{{title||'暂无记录'}}</b><p v-if="detail">{{detail}}</p><slot/></div></template>
