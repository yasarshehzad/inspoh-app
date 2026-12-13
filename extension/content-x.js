(function(){'use strict';
 if(!globalThis.InspohCapture||!globalThis.InspohHistory)return;
 let active=null;
 const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
 const msg=async data=>{try{return await chrome.runtime.sendMessage(data);}catch{return {ok:false,errorCode:'NETWORK'};}};
 function selectedBookmarks(){
  if(/^\/i\/bookmarks(?:\/|$)/.test(location.pathname))return true;
  const tab=document.querySelector('[role="tab"][aria-selected="true"]');
  return /^\/i\/history\/?$/.test(location.pathname)&&/^bookmarks$/i.test((tab?.innerText||tab?.textContent||'').trim());
 }
 function counts(r){return {scanned:r.seen.size,new:r.created,existing:r.existing,failed:r.failed,pending:r.pending.size};}
 function remember(r,record){
  if(!record||!/^\d+$/.test(String(record.id)))return;
  if(!r.seen.has(record.id)){r.seen.add(record.id);r.order.push(record.id);if(r.known.has(record.id)){r.existing++;r.overlap++;}else r.overlap=0;}
  if(!r.known.has(record.id)&&!r.delivered.has(record.id))r.pending.set(record.id,record);
 }
 // Page-world messages can come from any script on x.com: accept only well-formed post records.
 function validRecord(r){
  if(!r||typeof r!=='object'||!/^\d{1,30}$/.test(String(r.id)))return false;
  const status=InspohCapture.canonicalStatus(r.url||r.originalUrl);
  return !!status&&status.id===String(r.id)&&(typeof r.text!=='string'||r.text.length<=25000);
 }
 window.addEventListener('message',event=>{
  if(event.source!==window||event.origin!==location.origin||event.data?.source!=='inspoh-history-response'||!active||!selectedBookmarks())return;
  const p=event.data;if(p.path!==location.pathname||!Array.isArray(p.records)||p.records.length>500||!p.records.every(validRecord))return;
  active.networkSeen=true;active.pages++;active.lastNetworkAt=Date.now();active.cursor=p.cursor||null;
  for(const record of p.records)remember(active,record);
  // Only X's own ordinary bookmark response can provide terminal evidence.
  active.terminal=p.complete===true;
 });
 async function progress(r,reason){const result=await msg({type:'SYNC_PROGRESS',runId:r.runId,counts:counts(r),reason,orderedIds:r.order.slice(-12000),pages:r.pages,cursor:r.cursor,viewport:r.viewport,scope:location.pathname});
  if(!result?.ok)throw Object.assign(new Error('The local capture was interrupted.'),{code:result?.errorCode||'INTERRUPTED'});
 }
 async function flush(r){while(r.pending.size){const batch=[...r.pending.values()].slice(0,20);
  const result=await msg({type:'CAPTURE_BATCH',runId:r.runId,records:batch,mode:r.mode});
  if(!result?.ok)throw Object.assign(new Error('Inspoh could not save this batch.'),{code:result?.errorCode||'BACKEND'});
  const accepted=new Set((result.accepted||[]).map(x=>x.id));
  for(const record of batch)if(accepted.has(record.id)){r.delivered.add(record.id);r.pending.delete(record.id);}
  r.created+=+(result.counts?.created||0);r.existing+=+(result.counts?.existing||0);r.failed+=+(result.counts?.failed||0);
  if(batch.some(record=>!accepted.has(record.id))||r.failed)throw Object.assign(new Error('A batch is incomplete.'),{code:'BACKEND'});
 }}
 async function scan(r){
  const until=Date.now()+30*60*1000;let unchanged=0;let previousCount=0;let previousTop=-1;let loadingSince=Date.now();let reason='time_limit';let emptyWait=0;
  while(active===r&&Date.now()<until){
   if(!selectedBookmarks()){
    if(Date.now()-loadingSince>30000)throw Object.assign(new Error('Select Bookmarks in X History.'),{code:'X_UNAVAILABLE'});
    await progress(r,'waiting_for_bookmarks');await sleep(1000);continue;
   }
   const articles=[...document.querySelectorAll('article[data-testid="tweet"]')];
   for(const article of articles)remember(r,InspohCapture.extractArticle(article));
   await flush(r);
   await progress(r,'scanning');
   if(r.terminal&&r.networkSeen){reason='x_terminal_response';break;}
   if(!articles.length&&!r.terminal){emptyWait++;if(emptyWait>12){reason='loading_gap';break;}await sleep(Math.min(1000*emptyWait,8000));continue;}else emptyWait=0;
   if(r.mode==='recent'&&r.overlap>=20){reason='recent_overlap';break;}
   const root=InspohHistory.scrollRoot(articles[0],document,getComputedStyle);
   if(!root)throw Object.assign(new Error('No bookmark scrolling region found.'),{code:'X_UNAVAILABLE'});
   r.viewport={top:root.scrollTop,height:root.clientHeight,total:root.scrollHeight,tag:root.tagName,id:root.id||''};
   const before=root.scrollTop;const height=root.clientHeight||window.innerHeight;
   if(r.seen.size!==previousCount||Math.abs(before-previousTop)>8)unchanged=0;else unchanged++;
   previousCount=r.seen.size;previousTop=before;
   if(unchanged>=9){reason=r.networkSeen?'older_page_unavailable':'end_not_verified';break;}
   // Scroll the owning region, not the window: X History uses a nested list.
   root.scrollTo({top:before+Math.max(300,height*0.75),behavior:'instant'});
   if(unchanged>2){root.scrollTo({top:Math.max(0,before-200),behavior:'instant'});await sleep(250);root.scrollTo({top:before+height,behavior:'instant'});}
   await sleep(unchanged?Math.min(1000*2**unchanged,12000):1000);
  }
  if(active!==r)return;
  await flush(r);await progress(r,reason);active=null;
  const complete=reason==='x_terminal_response';
  await msg({type:'SYNC_COMPLETE',runId:r.runId,reason,complete,mode:r.mode,counts:counts(r),orderedIds:r.order.slice(-12000),pages:r.pages,scope:location.pathname});
 }
 async function start(incoming){
  if(active)return;
  const r={runId:incoming.runId,mode:incoming.mode==='recent'?'recent':'full',known:new Set(incoming.knownIds||[]),seen:new Set(),order:[],delivered:new Set(),pending:new Map(),created:0,existing:0,failed:0,pages:0,terminal:false,networkSeen:false};active=r;
  const first=document.querySelector('article[data-testid="tweet"]');const root=InspohHistory.scrollRoot(first,document,getComputedStyle);root?.scrollTo({top:0,behavior:'instant'});
  window.postMessage({source:'inspoh-history-request'},location.origin);
  try{await scan(r);}catch(error){if(active===r){active=null;await msg({type:'SYNC_ERROR',runId:r.runId,errorCode:error.code||'INTERRUPTED',counts:counts(r)});}}
 }
 chrome.runtime.onMessage.addListener((incoming,sender,reply)=>{
  if(incoming?.type==='START_SYNC'){
   if(!/^\/i\/(?:bookmarks|history)(?:\/|$)/.test(location.pathname)){reply({ok:false,errorCode:'X_UNAVAILABLE'});return false;}
   start(incoming);reply({ok:true});
  }else if(incoming?.type==='STOP_SYNC'){const r=active;active=null;if(r)msg({type:'SYNC_ERROR',runId:r.runId,errorCode:'INTERRUPTED',counts:counts(r)});reply({ok:true});}
  return false;
 });
})();
