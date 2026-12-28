import { createApp } from 'vue'
import { ElSelect, ElOption } from 'element-plus/es/components/select/index.mjs'
import { ElSwitch } from 'element-plus/es/components/switch/index.mjs'
import 'element-plus/theme-chalk/base.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import 'element-plus/theme-chalk/el-select.css'
import 'element-plus/theme-chalk/el-option.css'
import 'element-plus/theme-chalk/el-scrollbar.css'
import 'element-plus/theme-chalk/el-popper.css'
import 'element-plus/theme-chalk/el-switch.css'

import './style.css'
import App from './App.vue'
import Panel from './ui/Panel.vue'
import Stat from './ui/Stat.vue'
import Tabs from './ui/Tabs.vue'
import Grid from './ui/Grid.vue'
import Plot from './ui/Plot.vue'
import Blank from './ui/Blank.vue'
import Tag from './ui/Tag.vue'
import { say } from './client'
const app=createApp(App)
for (const component of [ElSelect,ElOption,ElSwitch])app.use(component)
for (const [name,c] of Object.entries({Panel,Stat,Tabs,Grid,Plot,Blank,Tag}))app.component(name,c)
app.config.errorHandler=(err:any)=>{console.error(err);say(err?.message??'组件运行异常',true)}
app.mount('#app')
