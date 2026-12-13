(function(root){
 'use strict';
 function scrollRoot(article,doc,style){
  for(let e=article?.parentElement;e&&e!==doc.body;e=e.parentElement){
   const s=style(e);if(/auto|scroll/.test(s.overflowY)&&e.scrollHeight>e.clientHeight+8)return e;
  }
  return doc.scrollingElement||doc.documentElement;
 }
 function post(result,depth=0){
  if(!result||depth>1)return null;const t=result.tweet||result;const l=t.legacy||{};
  const id=String(t.rest_id||l.id_str||'');if(!/^\d+$/.test(id))return null;
  const u=t.core?.user_results?.result||{};const user=u.core?.screen_name||u.legacy?.screen_name||'';
  const display=u.core?.name||u.legacy?.name||user;
  const text=t.note_tweet?.note_tweet_results?.result?.text||l.full_text||'';
  const media=(l.extended_entities?.media||l.entities?.media||[]).slice(0,10);
  const images=media.filter(m=>m.type==='photo').map(m=>m.media_url_https).filter(v=>/^https:\/\/pbs\.twimg\.com\//.test(v||''));
  const videos=media.filter(m=>m.type!=='photo').map(m=>({thumbnailUrl:m.media_url_https,postUrl:`https://x.com/i/web/status/${id}`}));
  const quoted=post(t.quoted_status_result?.result,depth+1);
  return {id,url:`https://x.com/i/web/status/${id}`,originalUrl:`https://x.com/${user||'i/web'}/status/${id}`,
   text:String(text).slice(0,30000),author:{username:user,displayName:display},postCreatedAt:l.created_at||null,
   media:{images,videos},quotedPosts:quoted?[quoted]:[],capturedAt:new Date().toISOString(),origin:'Inspoh Chrome extension'};
 }
 function decodeTimeline(payload){
  let instructions=null;let visited=0;
  function find(o,depth=0){if(!o||typeof o!=='object'||depth>16||++visited>10000)return;
   if(Array.isArray(o.instructions)&&o.instructions.some(i=>/^Timeline/.test(i.type||''))){instructions=o.instructions;return;}
   for(const [k,v]of Object.entries(o)){if(/user_results|tweet_results/.test(k))continue;find(v,depth+1);if(instructions)return;}}
  find(payload);if(!instructions)return {recognized:false,records:[],complete:false,cursor:null};
  const entries=instructions.flatMap(i=>i.entries||(i.entry?[i.entry]:[]));const records=[];let cursor=null;let bottomSeen=false;
  function entry(e){const c=e?.content||{};
   if(c.cursorType==='Bottom'){bottomSeen=true;cursor=c.value||null;}
   const r=post(c.itemContent?.tweet_results?.result||c.tweet_results?.result);if(r){if(/^\d+$/.test(String(e.sortIndex||"")))r.bookmarkSortIndex=String(e.sortIndex);records.push(r);}
   for(const item of c.items||[])entry({content:item.item||item});
  }entries.forEach(entry);
  const terminal=instructions.some(i=>i.type==='TimelineTerminateTimeline'&&/bottom/i.test(i.direction||''));
  const complete=terminal||(bottomSeen&&!cursor)||(!records.length&&!cursor&&instructions.some(i=>i.type==='TimelineAddEntries'&&Array.isArray(i.entries)&&!i.entries.length));
  return {recognized:true,records,complete,cursor};
 }
 const api={scrollRoot,decodeTimeline,post};root.InspohHistory=api;
 if(typeof module!=='undefined'&&module.exports)module.exports=api;
})(typeof globalThis!=='undefined'?globalThis:this);
