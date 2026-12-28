<script setup lang="ts">
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import {computed} from 'vue'
const props=defineProps<{body:string,linkNotes?:boolean}>()
const emit=defineEmits<{note:[id:string]}>()
const parser=new MarkdownIt({html:false,breaks:true,linkify:false})
parser.renderer.rules.image=(tokens,i)=>{
 const src=tokens[i].attrGet('src')||''
 return /^\/api\/illustration\/[a-f0-9]{64}\.(jpg|png|webp)$/.test(src)?'<img alt="研究插图" src="'+src+'">':'[已隐藏外部图片]'
}
parser.renderer.rules.link_open=(tokens,i)=>{
 const href=tokens[i].attrGet('href')||''
 return /^https?:\/\//.test(href)?'<a rel="noreferrer" target="_blank" href="'+parser.utils.escapeHtml(href)+'">':'<a>'
}
// Inline rules respect code spans and fenced code. No external note URLs are generated.
parser.inline.ruler.before('link','research_note',(state,silent)=>{
 if(!state.src.startsWith('[[note:',state.pos))return false
 const found=/^\[\[note:([a-f0-9]{32})(?:\|([^\]\n]{1,140}))?\]\]/.exec(state.src.slice(state.pos,state.pos+188))
 if(!found)return false
 if(!silent){
  const token=state.push('research_note','',0)
  token.meta={id:found[1]}
  token.content=found[2]||'关联笔记 '+found[1].slice(0,8)
 }
 state.pos+=found[0].length
 return true
})
parser.renderer.rules.research_note=(tokens,i)=>{
 const t=tokens[i],title=parser.utils.escapeHtml(t.content)
 return props.linkNotes?'<button type="button" class="link note-ref" data-note="'+t.meta.id+'">'+title+'</button>':title
}
parser.inline.ruler.before('text','formula',(state,silent)=>{
 if(state.src[state.pos]!=='$')return false
 const found=/^(\${1,2})([^$]{1,4000}?)\1/.exec(state.src.slice(state.pos,state.pos+4004))
 if(!found)return false
 if(!silent){
  const t=state.push('formula','',0)
  t.content=found[2];t.markup=found[1]
 }
 state.pos+=found[0].length
 return true
})
parser.renderer.rules.formula=(tokens,i)=>{
 const t=tokens[i]
 try{return katex.renderToString(t.content,{throwOnError:false,trust:false,output:'html',
   displayMode:t.markup.length===2,maxExpand:150,maxSize:10})}
 catch{return parser.utils.escapeHtml(t.markup+t.content+t.markup)}
}
const rendered=computed(()=>DOMPurify.sanitize(parser.render(props.body),{USE_PROFILES:{html:true},ADD_ATTR:['target']}))
function follow(e:MouseEvent){
 const item=(e.target as HTMLElement)?.closest<HTMLButtonElement>('button[data-note]')
 const key=item?.dataset.note
 if(props.linkNotes&&key&&/^[a-f0-9]{32}$/.test(key))emit('note',key)
}
</script>
<template><article v-html="rendered" class="md" @click="follow"/></template>
<style scoped>
.md{line-height:1.9;font-size:14px;overflow-wrap:anywhere;color:#d4def4}
.md :deep(h1),.md :deep(h2),.md :deep(h3){margin:18px 0 8px;color:#f0f4ff}
.md :deep(.note-ref){display:inline;white-space:normal;overflow-wrap:anywhere;height:auto;padding:0 2px}
.md :deep(img){max-width:100%;max-height:750px;border-radius:6px}
.md :deep(p){margin:9px 0}.md :deep(blockquote){margin:12px 0;padding:12px;border-left:3px solid #6f86ef}
.md :deep(.katex-display){overflow-x:auto;overflow-y:hidden;padding:8px;background:#101723}
</style>
