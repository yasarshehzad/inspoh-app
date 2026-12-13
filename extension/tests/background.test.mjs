import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

function harness({unavailable=false, session={}, local={}, hanging=false}={}) {
  const data={token:'synthetic-token',knownIds:[],...local};
  const tabs=new Map(); const intents=[]; const alarms=new Map(); let listener; let alarmListener; let nextId=10;
  const storage=(values)=>({get:async defaults=>({...defaults,...values}),set:async v=>Object.assign(values,v),remove:async keys=>{for(const k of Array.isArray(keys)?keys:[keys])delete values[k];}});
  const ctx=vm.createContext({URL,Date,crypto:{randomUUID:()=>`run-${nextId}`},AbortSignal,AbortController,
    setTimeout:(fn,ms)=>ms===1000?setTimeout(fn,0):setTimeout(fn,ms),clearTimeout,
    fetch:async(url,options)=>{
      if(hanging)return new Promise((resolve,reject)=>options.signal?.addEventListener('abort',()=>reject(new Error('timeout'))));
      const body=JSON.parse(options.body); if(url.endsWith('/intent'))intents.push(body);
      return {ok:true,json:async()=>({state:'running'})};
    },chrome:{storage:{local:storage(data),session:storage(session)},
      alarms:{get:async n=>alarms.get(n),create:async(n,a)=>alarms.set(n,a),onAlarm:{addListener:fn=>alarmListener=fn}},
      runtime:{onInstalled:{addListener(){}},onStartup:{addListener(){}},onMessage:{addListener:fn=>listener=fn}},
      tabs:{query:async({url})=>url.some(p=>p.startsWith('https:'))?[...tabs.values()]:[],
        create:async({url})=>{const tab={id:nextId++,url,status:'complete'};tabs.set(tab.id,tab);return tab;},
        get:async id=>{if(!tabs.has(id))throw new Error('No tab');return tabs.get(id);},
        remove:async id=>tabs.delete(id),reload:async()=>{},onUpdated:{addListener(){},removeListener(){}},onRemoved:{addListener(){}},
        sendMessage:async()=>{if(unavailable)throw new Error('No receiver');return {ok:true};}}
    }});
  vm.runInContext(fs.readFileSync(new URL('../background.js',import.meta.url),'utf8'),ctx);
  return {tabs,data,session,intents,alarms,send:(msg,sender={})=>new Promise(resolve=>listener(msg,sender,resolve)),alarm:async name=>alarmListener({name}),ctx};
}

test('failed content startup closes the tab it created and pauses automatic retries',async()=>{
 const h=harness({unavailable:true}); const result=await h.send({type:'SYNC_NOW'});
 assert.equal(result.ok,false); assert.equal(h.tabs.size,0);
 await h.alarm('inspoh-x-sync'); await new Promise(r=>setTimeout(r,20));
 assert.equal(h.tabs.size,0);
});
test('simultaneous sync requests open only one bookmarks tab',async()=>{
 const h=harness(); await Promise.all([h.send({type:'SYNC_NOW'}),h.send({type:'SYNC_NOW'})]);
 assert.equal(h.tabs.size,1);
});
test('a stale worker run is recovered and a manual retry can start',async()=>{
 const h=harness({session:{activeRun:{runId:'old',startedAt:'2026-01-01T00:00:00Z',createdTabId:null,counts:{},mode:'full'}}});
 await h.send({type:'SYNC_NOW'}); assert.equal(h.tabs.size,1);
 assert.ok(h.intents.some(i=>i.phase==='error'));
});
test('worker watchdog stops a stalled capture and closes its own tab',async()=>{
 const h=harness();await h.send({type:'SYNC_NOW'});
 h.session.activeRun.lastProgressAt=Date.now()-10*60*1000;
 await h.alarm('inspoh-x-watchdog');await new Promise(r=>setTimeout(r,20));
 assert.equal(h.tabs.size,0); assert.ok(h.intents.some(i=>i.phase==='error'));
});
test('disconnect cleans up its capture tab',async()=>{
 const h=harness();await h.send({type:'SYNC_NOW'});await h.send({type:'DISCONNECT'});
 assert.equal(h.tabs.size,0);
});
test('an unavailable local server does not open an X tab',async()=>{
 const h=harness();vm.runInContext('fetch = async () => { throw new Error("offline"); }',h.ctx);
 const result=await h.send({type:'SYNC_NOW'});assert.equal(result.ok,false);assert.equal(h.tabs.size,0);
});
test('late messages from an unrelated X tab cannot finish a run',async()=>{
 const h=harness();await h.send({type:'SYNC_NOW'});
 await h.send({type:'SYNC_COMPLETE',runId:h.session.activeRun.runId,counts:{}},{tab:{id:999,url:'https://x.com/i/bookmarks'}});
 assert.equal(h.tabs.size,1);assert.ok(h.session.activeRun);
});
