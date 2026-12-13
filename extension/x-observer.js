/* Observe only responses X itself requests for bookmarks. Never read request
   headers, credentials, cookies or issue any request to X. */
(function(){'use strict';
 if(!globalThis.InspohHistory)return;
 const recent=[];
 function allowed(value){try{const u=new URL(value,location.origin);return /^(www\.)?x\.com$/.test(u.hostname)&&/\/graphql\/[^/]+\/[^/?]*Bookmark[^/?]*$/i.test(u.pathname);}catch{return false;}}
 function publish(payload){const data=InspohHistory.decodeTimeline(payload);if(!data.recognized)return;
  const msg={source:'inspoh-history-response',path:location.pathname,...data};recent.push(msg);if(recent.length>4)recent.shift();window.postMessage(msg,location.origin);}
 const originalFetch=window.fetch;
 window.fetch=async function(...args){const response=await Reflect.apply(originalFetch,this,args);
  const url=typeof args[0]==='string'?args[0]:args[0]?.url;
  if(allowed(url))response.clone().json().then(publish).catch(()=>{});return response;};
 const open=XMLHttpRequest.prototype.open;const send=XMLHttpRequest.prototype.send;const routes=new WeakMap();
 XMLHttpRequest.prototype.open=function(method,url,...rest){routes.set(this,allowed(url));return Reflect.apply(open,this,[method,url,...rest]);};
 XMLHttpRequest.prototype.send=function(...args){if(routes.get(this))this.addEventListener('load',()=>{try{if(this.status===200)publish(this.responseType==='json'?this.response:JSON.parse(this.responseText));}catch{}},{once:true});return Reflect.apply(send,this,args);};
 window.addEventListener('message',event=>{if(event.source===window&&event.origin===location.origin&&event.data?.source==='inspoh-history-request')for(const msg of recent)if(msg.path===location.pathname)window.postMessage(msg,location.origin);});
})();
