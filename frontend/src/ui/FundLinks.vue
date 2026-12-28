<script setup lang="ts">
defineProps<{symbol:string;notice?:any;listing?:string}>()
const allowed=(url:string)=>/^https:\/\/www\.sse\.com\.cn\/disclosure\/(fund\/announcement\/c\/new\/\d{4}-\d{2}-\d{2}\/\d{6}_\d{8}_[A-Z0-9]+\.pdf(#page=\d+)?|announcement\/listing\/c\/c_\d{8}_\d+\.shtml)$/.test(url)||/^https:\/\/wap\.fullgoal\.com\.cn\/noticedetails\/\d+\/index\.html$/.test(url)
</script>
<template>
 <span class="row">
  <template v-for="(url,title) in {'停牌':notice?.halt_url,'清算':notice?.url,'上市':listing}" :key="title">
   <a v-if="url&&allowed(url)" class="link" :href="url" target="_blank" rel="noopener noreferrer" :aria-label="symbol+' '+title+'公告'">{{title}} ↗</a>
  </template>
 </span>
</template>
