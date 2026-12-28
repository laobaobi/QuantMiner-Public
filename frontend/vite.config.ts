import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({
  plugins: [vue()],
  build:{assetsInlineLimit:0,target:'es2022',sourcemap:false,chunkSizeWarningLimit:900,rollupOptions:{
    output:{manualChunks(id:string){
      if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) return 'charts'
      if (id.includes('node_modules/katex')) return 'math'
      if (id.includes('node_modules/element-plus')) return 'element'
      if (id.includes('node_modules/@vue/') || id.includes('node_modules/vue/')) return 'vue'
    }}
  }}
})
