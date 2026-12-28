<script setup lang="ts">
import {root} from '../client'
import {factor} from '../experiments'
import {Plus,Trash2} from 'lucide-vue-next'
const props=defineProps<{values:any[],optional?:boolean}>()
function add(){
 const name=root.dict.factors.find(x=>!props.values.some(v=>v.name===x.name))?.name||'momentum'
 props.values.push(factor(name))
}
function options(f:any){
 return Object.entries<any>(root.dict.factors.find(x=>x.name===f.name)?.parameters||{})
}
function setNumber(f:any,key:string,e:Event){
 const input=e.target as HTMLInputElement
 const params={...f.params}
 if(!input.value)delete params[key]
 else params[key]=input.valueAsNumber
 f.params=params
}
</script>
<template>
<div class="stack gap6">
 <div v-for="(f,i) in values" :key="i" class="stack gap6 input-block">
 <div class="row">
  <label class="grow">因子<select v-model="f.name" @change="f.params={}" class="max" style="width:100%"><option v-for="x in root.dict.factors" :value="x.name" :key="x.name">{{x.title}} · {{x.name}}</option></select></label>
  <label style="width:21%">窗口<input type="number" min="2" max="252" v-model.number="f.window"/></label>
  <label style="width:21%">权重<input type="number" step="0.1" min="-100" max="100" v-model.number="f.weight"/></label>
  <button style="align-self:end" class="icon" :disabled="!optional&&values.length===1" @click="values.splice(i,1)" title="移除因子"><Trash2/></button>
 </div>
 <div class="params" v-if="options(f).length">
   <label v-for="[key,p] of options(f)" :key="key">{{p.title}}
    <input type="number" :min="p.low" :max="p.high" :step="p.integer?1:'any'" :placeholder="String(p.default)"
        :value="f.params?.[key]??p.default" @input="setNumber(f,key,$event)"/>
    <small>{{key}} · {{p.low}} – {{p.high}} · 默认 {{p.default}}</small>
   </label>
 </div>
 </div>
 <div class="row mt"><button class="sm" @click="add" :disabled="values.length>=15"><Plus/>添加因子</button><small v-if="!values.length">沿用公共因子</small></div>
</div>
</template>
<style scoped>
.input-block{min-width:0}
.params{display:grid;grid-template-columns:repeat(auto-fit,minmax(116px,1fr));gap:10px;border-left:2px solid var(--line);margin:4px 0 6px 3px;padding-left:12px}
.params label,.params input{min-width:0;width:100%}
.params small{font-size:11px}
</style>
