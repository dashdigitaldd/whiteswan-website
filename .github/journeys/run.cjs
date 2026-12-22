#!/usr/bin/env node
'use strict';
// Explicit local previews only. Profiles are data, never imported as code.
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const http = require('node:http');
const {parseArgs} = require('node:util');
const profiles = JSON.parse(fs.readFileSync(path.join(__dirname, 'profiles.json'), 'utf8'));
const devices = {desktop: {width:1440,height:900}, mobile: {width:375,height:812}};
const mime = {html:'text/html; charset=utf-8',js:'text/javascript',mjs:'text/javascript',css:'text/css',
  webmanifest:'application/manifest+json',json:'application/json',svg:'image/svg+xml',wasm:'application/wasm',
  jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',gif:'image/gif',avif:'image/avif',webp:'image/webp',
  ico:'image/x-icon',woff:'font/woff',woff2:'font/woff2',ttf:'font/ttf',otf:'font/otf',
  webm:'video/webm',mp4:'video/mp4',mp3:'audio/mpeg',wav:'audio/wav',vtt:'text/vtt'};
const interactions = {click:1,press:2,fill:2,check:1,uncheck:1,select:2};
const checks = {visible:1,hidden:1,value:2,text:2,valid:1,invalid:1,checked:1,unchecked:1,
  enabled:1,disabled:1,attr:3,url:1};
const own = (obj,key) => Object.hasOwn(obj,key);
const isObject = v => !!v && !Array.isArray(v) && typeof v === 'object';
const problems = new Set();
function requireThat(condition, message) {
  if (!condition) { problems.add(message); throw Error(message); }
}
function localUrl(value, base) {
  let u;
  try { u = new URL(value,base); } catch { requireThat(false,'invalid-url'); }
  requireThat(u.protocol==='http:' && ['127.0.0.1','[::1]','localhost'].includes(u.hostname) &&
    Number(u.port)>=1024 && !u.username && !u.password && (!base || u.origin===base.origin), 'use-local-http-with-port');
  return u;
}
function validate(profile) {
  requireThat(isObject(profile) && Object.keys(profile).every(k=>['start','success','recovery','responses'].includes(k)), 'invalid-profile');
  requireThat(!own(profile,'start') || (typeof profile.start==='string' && /^\/(?!\/)/.test(profile.start)), 'invalid-start');
  for (const name of ['success','recovery']) {
    const steps=profile[name];
    requireThat(Array.isArray(steps) && steps.length>=2 && steps.length<=40, 'missing-steps');
    let action=false, evidence=false, correction=false;
    for (const step of steps) {
      requireThat(Array.isArray(step) && step.every(s=>typeof s==='string' && s.length<512) && step[1], 'invalid-step');
      const [op] = step;
      requireThat((own(interactions,op) || own(checks,op)) && (interactions[op] ?? checks[op])===step.length-1, 'unknown-operation');
      if (own(interactions,op)) {if (evidence) correction=true; action=true;}
      if (own(checks,op) && action) evidence=true;
      if (op==='text' || op==='attr') requireThat(Boolean(step[2]?.trim()), 'empty-check');
    }
    requireThat(evidence && own(checks,steps.at(-1)[0]) && (name!=='recovery' || correction), 'need-action-proof-and-recovery');
  }
  requireThat(JSON.stringify(profile.success)!==JSON.stringify(profile.recovery), 'duplicate-journey');
  const responses=profile.responses??{};
  requireThat(isObject(responses), 'invalid-mocks');
  for (const [key,mock] of Object.entries(responses)) {
    requireThat(/^(GET|POST|PUT|PATCH|DELETE) \/[^#]*$/.test(key) && isObject(mock) &&
      Number.isInteger(mock.status) && mock.status>=200 && mock.status<=599 && own(mock,'json'), 'invalid-mock');
  }
  return profile;
}
// Deliver whitelisted public build assets. Never serve a repository wholesale over the network.
function staticRead(root,u) {
  const pieces=decodeURIComponent(u.pathname).split('/').filter(Boolean);
  if (pieces.some(p=>p.startsWith('.') || p.includes('\\') || /^(node_modules|secrets?|credentials?|private|data|backups?|imports|records|exports|config|auth|tokens?)(\.|$)/i.test(p))) return {status:403};
  let file=path.join(root,...pieces);
  if (fs.statSync(file,{throwIfNoEntry:false})?.isDirectory()) file=path.join(file,'index.html');
  if (!fs.existsSync(file)) return {status:404};
  file=fs.realpathSync(file);
  const ext=path.extname(file).slice(1).toLowerCase();
  const stat=fs.statSync(file);
  if (!file.startsWith(root+path.sep) || !stat.isFile() || !own(mime,ext) || stat.size>32*1024*1024) return {status:403};
  return {status:200, contentType:mime[ext],body:fs.readFileSync(file)};
}
// Read only the specified development port. Avoid redirects, system proxy settings and ambient credentials.
function localRead(u,method,resource) {
  return new Promise((resolve,reject)=>{
    const req=http.request({protocol:'http:',hostname:u.hostname==='[::1]'?'::1':'127.0.0.1',port:Number(u.port),
      method,path:u.pathname+u.search,headers:{host:u.host,accept:resource==='document'?'text/html':'*/*'},agent:false},
      response=>{
        const parts=[];let length=0;
        response.on('error',reject);
        response.on('data',part=>{
          length+=part.length;
          if (length>32*1024*1024) {response.destroy(Error('response-too-large'));return;}
          parts.push(part);
        });
        response.on('end',()=>{
          const headers={};
          for (const key of ['content-type','content-encoding','content-security-policy','cross-origin-opener-policy','cross-origin-embedder-policy','location']) {
            if (response.headers[key]) headers[key]=response.headers[key];
          }
          if (headers.location) {
            try { localUrl(headers.location,u); } catch { resolve({status:403});return; }
          }
          resolve({status:response.statusCode,headers,body:Buffer.concat(parts)});
        });
      });
    req.setTimeout(7500,()=>req.destroy(Error('local-preview-timeout')));
    req.on('error',reject);
    req.end();
  });
}
async function step(page,[op,selector,arg,last],base) {
  if (op==='url') {
    await page.waitForURL(localUrl(selector,base).href,{waitUntil:'domcontentloaded'});
    return;
  }
  const loc=page.locator(selector);
  if (own(interactions,op)) {
    if (op==='select') await loc.selectOption({value:arg});
    else if (arg!==undefined) await loc[op](arg);
    else await loc[op]();
    return;
  }
  await loc.waitFor({state:op==='hidden'?'hidden':'visible'});
  if (op==='visible' || op==='hidden') return;
  const end=Date.now()+3000;
  do {
    const pass=await loc.evaluate((e,[op,arg,last])=>{
      switch (op) {
        case 'value':return e.value===arg;
        case 'text':return (e.innerText??'').replace(/\s+/g,' ').includes(arg);
        case 'valid':return e.willValidate && e.validity.valid;
        case 'invalid':return e.willValidate && !e.validity.valid;
        case 'attr':return e.getAttribute(arg)===last;
        case 'checked':return e.checked===true;
        case 'unchecked':return e.checked===false;
        case 'enabled':return e.matches(':enabled');
        case 'disabled':return e.matches(':disabled');
        default:return false;
      }
    },[op,arg,last]);
    if (pass) return;
    await new Promise(r=>setTimeout(r,60));
  } while (Date.now()<end);
  requireThat(false,'assertion-failed');
}
async function scenario(browser,profile,start,root,kind,device,motion) {
  const viewport=devices[device], mobile=device==='mobile';
  const result={kind,device,motion,status:'fail',steps:0,blockedExternal:0,blockedWrites:0,mocked:0,pageErrors:0};
  const context=await browser.newContext({viewport,hasTouch:mobile,isMobile:mobile,locale:'en-US',reducedMotion:motion,
    serviceWorkers:'block',acceptDownloads:false,permissions:[]});
  try {
    context.setDefaultTimeout(4500);
    context.setDefaultNavigationTimeout(10000);
    await context.routeWebSocket('**/*',socket=>{result.blockedExternal++;socket.close().catch(()=>{});});
    await context.route('**/*',async route=>{
      try {
        const req=route.request(),u=new URL(req.url()),method=req.method();
        if (u.origin!==start.origin || u.protocol!=='http:' || u.username || u.password) {
          result.blockedExternal++;
          await route.abort('blockedbyclient');return;
        }
        const key=method+' '+u.pathname+u.search;
        if (own(profile.responses??{},key)) {
          result.mocked++;
          const {status,json}=profile.responses[key]; await route.fulfill({status,json});return;
        }
        if (!['GET','HEAD'].includes(method)) {
          result.blockedWrites++;
          await route.abort('blockedbyclient');return;
        }
        const data=root?staticRead(root,u):await localRead(u,method,req.resourceType());
        await route.fulfill(data);
      } catch {await route.abort('failed').catch(()=>{});}
    });
    const page=await context.newPage();
    page.on('pageerror',()=>result.pageErrors++);
    page.on('dialog',d=>d.dismiss().catch(()=>{}));
    await context.addInitScript(()=>{for(const key of ['RTCPeerConnection','webkitRTCPeerConnection']) {
      try {Object.defineProperty(globalThis,key,{value:undefined});} catch {}
    }});
    const res=await page.goto(start.href,{waitUntil:'domcontentloaded'});
    requireThat(res?.ok(), 'preview-unavailable');
    requireThat(await page.evaluate(([small,reduced])=>
      (navigator.maxTouchPoints>0)===small && matchMedia('(prefers-reduced-motion: reduce)').matches===reduced,
      [mobile,motion==='reduce']), 'device-mismatch');
    for (const command of profile[kind]) {
      result.operation=command[0];
      await step(page,command,start);
      requireThat(new URL(page.url()).origin===start.origin, 'left-preview');
      result.steps++;
    }
    delete result.operation;
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    const dimensions=await page.evaluate(()=>[document.documentElement.scrollWidth,innerWidth]);
    result.width=dimensions[1];result.contentWidth=dimensions[0];
    requireThat(dimensions[0]<=dimensions[1]+2 && dimensions[1]<=viewport.width+2, 'horizontal-overflow');
    requireThat(!result.blockedWrites,'unexpected-write');
    requireThat(!result.pageErrors,'uncaught-page-error');
    result.status='pass';
  } catch(e) {
    result.error=problems.has(e.message)?e.message:e.name==='TimeoutError'?'step-timeout':result.steps===0&&!result.operation?'preview-unavailable':'step-failed';
  } finally {await context.close().catch(()=>{});}
  return result;
}
async function main() {
  const result={status:'blocked',success:false,recovery:false,scenarios:[]};
  let browser;
  try {
    const opts=parseArgs({options:{list:{type:'boolean'},...Object.fromEntries(['project','profile','root','url','out'].map(k=>[k,{type:'string'}]))}}).values;
    if (opts.list) {
      Object.values(profiles).forEach(validate);
      console.log(JSON.stringify(Object.keys(profiles).sort()));return;
    }
    requireThat(/^[a-z0-9][a-z0-9-]{0,79}$/.test(opts.project??''),'invalid-project-id');
    requireThat(opts.root && !opts.url && !opts.profile && !opts.out, 'static-build-only');
    result.project=opts.project;
    requireThat(!!opts.url!==!!opts.root,'choose-url-or-root');
    if (opts.out) requireThat(opts.out.endsWith('.json')&&!fs.existsSync(opts.out),'choose-new-json-output');
    let profile=profiles[opts.project];
    if (opts.profile) {
      requireThat(fs.statSync(opts.profile).size<65536,'profile-too-large');
      profile=JSON.parse(fs.readFileSync(opts.profile,'utf8'));
    }
    requireThat(profile,'provide-profile');
    validate(profile);
    const root=opts.root?fs.realpathSync(opts.root):null;
    if (root) requireThat(fs.statSync(root).isDirectory() && root!=='/' && root!==os.homedir(),'choose-public-preview-directory');
    const base=localUrl(opts.url??'http://127.0.0.1:41000/');
    if (opts.project==='ceo-dashboard') requireThat(!root && base.port==='8766','use-synthetic-dashboard-8766');
    const start=profile.start?localUrl(profile.start,base):base;
    result.mode=root?'static':'local-read';
    const pw=require('playwright-core');
    try {
      browser=await pw.chromium.launch({channel:'chrome',headless:true,timeout:15000,args:[
        '--disable-background-networking','--disable-quic','--host-resolver-rules=MAP * ~NOTFOUND',
        '--proxy-server=http://127.0.0.1:9','--proxy-bypass-list=<-loopback>','--force-webrtc-ip-handling-policy=disable_non_proxied_udp'
      ]});
    } catch { requireThat(false,'chromium-launch-blocked'); }
    result.chromium=browser.version();
    for (const device of Object.keys(devices)) for (const motion of ['no-preference','reduce']) {
      result.scenarios.push(...await Promise.all(['success','recovery'].map(
        kind=>scenario(browser,profile,start,root,kind,device,motion))));
    }
    for (const kind of ['success','recovery']) result[kind]=result.scenarios.filter(r=>r.kind===kind && r.status==='pass').length===4;
    result.status=result.success && result.recovery?'pass':'fail';
    if (opts.out) fs.writeFileSync(opts.out,JSON.stringify(result,null,2)+'\n',{flag:'wx',mode:0o600});
  } catch (e) {
    result.status='blocked';
    result.error=problems.has(e.message)?e.message:'check-arguments-profile-and-browser';
  } finally {if (browser) await browser.close().catch(()=>{});}
  console.log(JSON.stringify(result));
  process.exitCode={pass:0,fail:1,blocked:2}[result.status];
}
main();
