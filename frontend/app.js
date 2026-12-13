const $ = id => document.getElementById(id);
const el = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const colors = ['#78dfef', '#8ee0bc', '#f1bd7a'];
const views = {iso:[-.65,.59], top:[0,Math.PI/2], side:[0,0]};
const canvas = $('canvas'), ctx = canvas.getContext('2d');
let data, sceneView, selected=0, point=-1, yaw=views.iso[0], tilt=views.iso[1], zoom=1, hits=[], drag, tween, serial=0;
const coordinate = p => p.map(n => Number(n.toFixed(4))).join(', ');
const fmt = n => Number(n).toFixed(3);
const milliseconds = n => n === undefined ? '—' : n >= 1000 ? (n/1000).toFixed(2)+' s' : n.toFixed(1)+' ms';
let configuration={live:false,reason:'Checking local server…'}, active=false, animation=0, traveler=null;
const browser=sessionStorage.navigatorSession??=crypto.randomUUID().replaceAll('-','');
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const current = () => data?.result.routes[selected];
function draw(){
  const {width:w,height:h}=canvas.getBoundingClientRect(), dpr=Math.min(devicePixelRatio,2);
  if (!w || !h) return;
  if (canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);}
  ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,w,h);
  hits=[];
  const s=sceneView;
  if (!s) return;
  const r=data?.result, lo=s.bounds.min, hi=s.bounds.max;
  const cap=r?.constraints_applied?.max_altitude??s.max_altitude;
  const visibleTop=Math.max(lo[2]+1, Math.min(hi[2], cap), s.start[2], s.goal[2],
    ...s.obstacles.map(o=>o.max[2]), ...(r?.routes??[]).flatMap(route=>route.waypoints.map(p=>p[2])));
  const fitHi=[hi[0],hi[1],visibleTop];
  const center=lo.map((n,i)=>(n+fitHi[i])/2);
  const size=Math.max(...hi.map((n,i)=>n-lo[i]),1);
  let scale=1;
  const corners=Array.from({length:8},(_,i)=>lo.map((n,j)=>i&(1<<j)?fitHi[j]:n));
  const unit=corners.map(project);
  const extent=i=>Math.max(...unit.map(p=>p[i]))-Math.min(...unit.map(p=>p[i]));
  scale=Math.min((w-34)/Math.max(extent(0),1),(h-58)/Math.max(extent(1),1))*zoom;
  function project(p){
    const [x,y,z]=p.map((n,i)=>n-center[i]);
    const a=x*Math.cos(yaw)-y*Math.sin(yaw), b=x*Math.sin(yaw)+y*Math.cos(yaw);
    return [w*.50+a*scale,h*.49+(b*Math.sin(tilt)-z*Math.cos(tilt))*scale,
      b*Math.cos(tilt)+z*Math.sin(tilt)];
  }
  function poly(points,color,width=1,fill) {
    ctx.beginPath();
    points.map(project).forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));
    if(fill){ctx.closePath();ctx.fillStyle=fill;ctx.fill();}
    ctx.strokeStyle=color;ctx.lineWidth=width;ctx.stroke();
  }
  function label(text,x,y,color='#a0b2bf'){
    ctx.font='10px monospace';ctx.fillStyle=color;ctx.fillText(text,x,y);
  }
  const step=10**Math.floor(Math.log10(size/5));
  const interval=step*Math.ceil(size/(10*step)) || 1;
  for(let i=0;i<2;i++){
    const other=1-i;
    for(let k=0;k<=10;k++){
      const n=lo[i]+k*interval;if(n>hi[i]) break;
      const a=[...lo], b=[...lo];a[i]=b[i]=n;b[other]=hi[other];
      poly([a,b],k%2?'#233541':'#354a58');
      if(k%2===0){const [x,y]=project(b);label(Number(n.toPrecision(4)),x+4,y+10);}
    }
  }
  for(let i=0;i<3;i++){
    const p=[...lo];p[i]=fitHi[i];poly([lo,p],['#edab91','#8ee0bc','#78dfef'][i],1.7);
    const [x,y]=project(p);label('XYZ'[i],x+6,y-6);
  }
  const floor=z=>[[lo[0],lo[1],z],[hi[0],lo[1],z],[hi[0],hi[1],z],[lo[0],hi[1],z]];
  if(cap>=lo[2]&&cap<=hi[2]){
    ctx.setLineDash([5,5]);poly(floor(cap),'#9a795a',1,'#eab37d08');ctx.setLineDash([]);
    const [x,y]=project(floor(cap)[0]);label('CAP '+cap+' m',x+12,y+12,'#f1bd7a');
  }
  const faces=[];
  for(const o of s.obstacles){
    const v=Array.from({length:8},(_,i)=>o.min.map((n,j)=>i&(1<<j)?o.max[j]:n));
    for(const ids of [[0,1,3,2],[4,5,7,6],[0,1,5,4],[2,3,7,6],[0,2,6,4],[1,3,7,5]]){
      const p=ids.map(i=>v[i]);faces.push([p,p.reduce((a,b)=>a+project(b)[2],0)]);
    }
    const clearance=r?.constraints_applied?.clearance??s.clearance;
    if($('clearance').checked&&clearance>0){
      const z=(o.min[2]+o.max[2])/2, ring=[];
      const corners=[[o.max[0],o.max[1]],[o.min[0],o.max[1]],[o.min[0],o.min[1]],[o.max[0],o.min[1]]];
      corners.forEach(([x,y],k)=>{for(let j=0;j<=6;j++){
        const a=(k+j/6)*Math.PI/2;ring.push([x+clearance*Math.cos(a),y+clearance*Math.sin(a),z]);
      }});
      ctx.setLineDash([3,4]);poly([...ring,ring[0]],'#f1bd7a',1.3);ctx.setLineDash([]);
    }
    const [x,y]=project([ (o.min[0]+o.max[0])/2,(o.min[1]+o.max[1])/2,o.max[2]]);
    label(o.id,x+4,y-8,'#f1bd7a');
  }
  faces.sort((a,b)=>a[1]-b[1]).forEach(([p])=>poly(p,'#e8b180',1.4,'#9f725436'));
  const routes=(r?.routes??[]).map((route,i)=>[route,i]).sort((a,b)=>(a[1]===selected)-(b[1]===selected));
  ctx.lineJoin='round';ctx.lineCap='round';
  for(const [route,i] of routes){
    if($('isolate').checked&&i!==selected)continue;
    ctx.globalAlpha=i===selected?1:.54;
    poly(route.waypoints,colors[i],i===selected?3.3:1.8);
    ctx.globalAlpha=1;
  }
  for (const [i,p] of (current()?.waypoints??[]).entries()){
    const [x,y]=project(p);hits.push({x,y,i,p});
    ctx.beginPath();ctx.arc(x,y,i===point?6:3.5,0,2*Math.PI);
    ctx.fillStyle=i===point?'#fff':colors[selected];ctx.fill();
  }
  for(const [stem,p,c] of [['START',r?.constraints_applied?.start??s.start,'#8ee0bc'],['GOAL',r?.constraints_applied?.goal??s.goal,'#f1bd7a']]){
    const [x,y]=project(p);ctx.beginPath();ctx.arc(x,y,8,0,2*Math.PI);ctx.strokeStyle=c;ctx.lineWidth=2;ctx.stroke();label(stem,x+11,y-8,c);
  }
  if(traveler){const [x,y]=project(traveler);ctx.beginPath();ctx.arc(x,y,6,0,2*Math.PI);ctx.fillStyle='#fff';ctx.fill();ctx.strokeStyle=colors[selected];ctx.stroke();}
  const ox=w-33, oy=h-38;
  [0,1,2].forEach(i=>{const p=[...center];p[i]+=1;const a=project(center),b=project(p);
    const x=ox+19*(b[0]-a[0])/scale,y=oy+19*(b[1]-a[1])/scale;
    ctx.beginPath();ctx.moveTo(ox,oy);ctx.lineTo(x,y);ctx.strokeStyle=['#edab91','#8ee0bc','#78dfef'][i];ctx.stroke();label('XYZ'[i],x+2,y,ctx.strokeStyle);
  });
}
function pair(parent,key,val){
  const row=el('div',undefined,'kv');row.append(el('span',key),el('code',val));parent.append(row);
}
function renderRoutes(){
  for(const id of ['route-list','legend','detail']) $(id).replaceChildren();
  const r=data.result;
  $('traverse').disabled=!current();
  $('route-count').textContent=r.routes.length+' VALID';
  r.routes.forEach((route,i)=>{
    for(const target of ['route-list','legend']){
      const b=el('button',undefined,target==='route-list'?'route':'');
      b.style.setProperty('--route',colors[i]);b.setAttribute('aria-pressed',i===selected);
      b.append(el('i'),document.createTextNode(route.id+(route.id===r.recommended_route_id?' · Recommended':'')));
      if(target==='route-list') b.append(el('small',fmt(route.length_m)+' m / '+fmt(route.min_clearance_m)+' m clear'));
      b.onclick=()=>{selected=i;point=-1;stopTraversal();renderRoutes();draw();$(target).querySelectorAll('button')[i]?.focus();};
      $(target).append(b);
    }
  });
  const box=$('detail');
  if(!current()) {box.append(el('p',r.explanation));$('legend').append(el('small','No validated trajectory'));return;}
  box.append(el('strong','Waypoints'));
  const list=el('ol');
  current().waypoints.forEach((p,i)=>{
    const li=el('li'), b=el('button',coordinate(p)); b.onclick=()=>{point=i;draw();};li.append(b);list.append(li);
  });
  box.append(list,el('p',r.explanation));
}
function render(){
  const {scene:s,result:r,events}=data;
  $('status').textContent=r.status==='ok'?'ROUTES VALIDATED':r.status.toUpperCase().replace('_',' ');
  $('status').classList.toggle('bad',r.status!=='ok');
  sceneView=s;
  renderScene(s,r);
  renderRoutes();
  renderEvents(events);
  draw();
}
function renderScene(s,r){
  $('bounds').replaceChildren();$('constraints').replaceChildren();$('obstacles').replaceChildren();
  pair($('bounds'),'Bounds min',coordinate(s.bounds.min));pair($('bounds'),'Bounds max',coordinate(s.bounds.max));
  const c=r?.constraints_applied??s;
  for(const [key,value] of [['Start',coordinate(c.start)],['Goal',coordinate(c.goal)],['Altitude cap',c.max_altitude+' m'],['Clearance',c.clearance+' m'],['Travel limit',c.max_distance+' m'],['Preference',r?.preference??s.preference]]) pair($('constraints'),key,value);
  s.obstacles.forEach(o=>{const d=el('details');d.append(el('summary',o.id),el('code',coordinate(o.min)+' → '+coordinate(o.max)));$('obstacles').append(d);});
  if(!s.obstacles.length)$('obstacles').append(el('small','No obstacles'));
}
function renderEvents(events){
  const visible=events.filter(e=>['tool_requested','tool_responded','planning_budget_changed','constraints_updated','provider_failure','infeasibility_checked','finalized','candidate_rejected','provider_throttle_wait','retry'].includes(e.event));
  $('event-count').textContent=visible.length+' EVENTS'; $('timeline').replaceChildren();
  for(const e of visible){const div=el('div',undefined,'event');div.append(el('time',milliseconds(e.elapsed_ms)),el('span',[e.event.replaceAll('_',' '),e.tool??e.strategy??e.proof_code??e.status??e.code,e.outcome,e.wait_ms!==undefined?milliseconds(e.wait_ms):null].filter(Boolean).join(' · ')));$('timeline').append(div);}
  if(!visible.length)$('timeline').append(el('small','No execution events recorded'));
  $('metrics').replaceChildren();
  const sum=(list,key)=>list.length?list.reduce((n,x)=>n+(x[key]??0),0):undefined;
  const transport=events.filter(e=>e.event==='provider_transport');
  const provider=transport.length?sum(transport,'http_duration_ms'):sum(events.filter(e=>['provider_response','provider_failure'].includes(e.event)),'duration_ms');
  const usage=events.filter(e=>e.event==='provider_usage');
  const model=usage.find(e=>e.model)?.model;
  const recordedModel=$('mode').value==='recorded'?(['a','b'].includes($('scene').value)?'gemini-3.8-flash':'gemini-3.5-flash-lite'):null;
  $('provider').textContent=model??recordedModel??($('mode').value==='mock'?'MOCK PROVIDER':configuration.model??'LOCAL PROVIDER');
  for(const [k,v] of [['Planning attempts',data?data.result.attempts+' / '+data.result.max_attempts:events.filter(e=>e.event==='planning_budget_changed').length+' / 12'],['Provider latency',milliseconds(provider)],['Throttle wait',milliseconds(sum(transport,'throttle_wait_ms'))],['Prompt tokens',sum(usage,'prompt_tokens')??'—'],['Output tokens',sum(usage,'completion_tokens')??'—']])pair($('metrics'),k,String(v));
  draw();
}
function modeHelp(mode){
  $('mode-info').textContent={
    recorded:'Recorded live · Previously captured Gemini executions.',
    mock:'Offline mock · Replay or execute the selected scripted workflow without a provider.',
    live:'Live execution · New requests using '+(configuration.model??'the configured provider')+'.',
  }[mode]+(configuration.live?'':' '+configuration.reason);
}
async function fetchJson(url, options){
  const response=await fetch(url,options);
  const payload=await response.json();
  if(!response.ok)throw Error(payload.error);
  return payload;
}
async function runLive(key){
  const {job}=await fetchJson('/api/live',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({case:key,request:$('mission').value,browser})});
  let eventCount=-1;
  for(;;){
    const update=await fetchJson('/api/live/'+browser+'/'+job);
    $('elapsed').textContent=milliseconds(update.elapsed_ms);
    if(update.events.length!==eventCount){
      const timeline=$('timeline'), scroll=timeline.scrollTop;
      renderEvents(update.events);
      timeline.scrollTop=scroll;
      eventCount=update.events.length;
    }
    if(update.state==='finished')return update;
    if(update.state==='failed')throw Error(update.error);
    const last=update.events.at(-1);
    const lastTool=[...update.events].reverse().find(e=>e.event==='tool_requested');
    $('status').textContent=update.state==='waiting'?'RATE LIMIT · '+milliseconds(update.wait_ms)
      :last?.event==='provider_throttle_wait'?'RATE LIMIT WAIT'
      :last?.event==='retry'?'WAITING TO RETRY'
      :last?.event==='provider_requested'?'WAITING FOR MODEL'
      :lastTool?'TOOL · '+lastTool.tool.replaceAll('_',' '):'MISSION RUNNING';
    await pause(550);
  }
}
async function load(execute=false){
  if(active)return;
  stopTraversal();
  const revision=++serial, mode=$('mode').value, live=mode==='live';
  const clearanceReplay=$('scene').querySelector('[value=clearance]');
  clearanceReplay.hidden=live;
  if(live&&$('scene').value==='clearance')$('scene').value='b';
  const key=$('scene').value;
  modeHelp(mode);
  $('elapsed').textContent='';
  $('mission').readOnly=!live;
  $('command-help').textContent=live?'Session continues for this scene in this browser tab':mode==='mock'?'Offline scripted workflow':'Previously captured live request';
  $('execute').textContent=live?'Execute mission ↗':mode==='mock'?'Run offline mock ↗':'Replay mission ↗';
  if(live&&!execute){
    data=null;sceneView=null;draw();
    for(const id of ['bounds','constraints','obstacles','route-list','detail','legend','timeline','metrics'])$(id).replaceChildren();
    $('route-count').textContent='';$('event-count').textContent='';$('status').textContent='READY FOR COMMAND';
    $('status').classList.remove('bad');$('mission').value='';$('mission').placeholder='Enter a navigation request';
    $('provider').textContent=configuration.model??'LOCAL PROVIDER';$('traverse').disabled=true;
    $('execute').disabled=true;
    try{
      const {scene}=await fetchJson('/api/scene/'+browser+'/'+key);
      if(revision===serial){sceneView=scene;renderScene(scene);draw();$('execute').disabled=false;}
    }catch(error){if(revision===serial){$('status').textContent=error.message;$('status').classList.add('bad');}}
    return;
  }
  $('status').textContent=live?'MISSION RUNNING':'LOADING MISSION';$('status').classList.remove('bad');$('execute').disabled=true;
  $('mode').disabled=live;$('scene').disabled=live;
  if(live){active=true;$('mission').readOnly=true;}
  else{
    sceneView=null;
    for(const id of ['bounds','constraints','obstacles'])$(id).replaceChildren();
  }
  data=null;$('traverse').disabled=true;$('route-count').textContent='';$('event-count').textContent='';
  draw();
  for(const id of ['route-list','detail','legend','timeline','metrics'])$(id).replaceChildren();
  try{
    const payload=live?await runLive(key):mode==='mock'&&execute?await fetchJson('/api/mock/'+key,{method:'POST'}):await fetchJson('/api/replay/'+mode+'/'+key);
    if(revision!==serial)return;
    data=payload;selected=Math.max(0,data.result.routes.findIndex(r=>r.id===data.result.recommended_route_id));point=-1;
    $('mission').value=data.result.request;render();
    if(live&&data.result.status==='error'){
      $('status').textContent=data.result.error.message;
    }
  }catch(error){if(revision===serial){$('status').textContent=error.message;$('status').classList.add('bad');}}
  finally{if(revision===serial){active=false;$('execute').disabled=false;$('mode').disabled=false;$('scene').disabled=false;$('mission').readOnly=!live;}}
}
function stopTraversal(){
  cancelAnimationFrame(animation);animation=0;traveler=null;$('traverse').textContent='Play route';
}
$('clearance').onchange=draw;$('isolate').onchange=draw;
$('traverse').onclick=()=>{
  if(animation){stopTraversal();draw();return;}
  const path=current()?.waypoints;
  if(!path)return;
  const lengths=path.slice(1).map((p,i)=>Math.hypot(...p.map((n,j)=>n-path[i][j])));
  const total=lengths.reduce((a,b)=>a+b,0);
  if(matchMedia('(prefers-reduced-motion: reduce)').matches){traveler=path.at(-1);draw();return;}
  const start=performance.now();$('traverse').textContent='Stop route';
  function step(now){
    const progress=Math.min(1,(now-start)/4500);
    let distance=progress*total,i=0;
    while(i<lengths.length-1&&distance>lengths[i])distance-=lengths[i++];
    const fraction=lengths[i]?distance/lengths[i]:0;
    traveler=path[i].map((a,j)=>a+(path[i+1][j]-a)*fraction);
    draw();
    if(progress<1)animation=requestAnimationFrame(step);else{animation=0;$('traverse').textContent='Play route';}
  }
  animation=requestAnimationFrame(step);
};
function view(name){
  cancelAnimationFrame(tween);
  const [a,b]=views[name], y=yaw,t=tilt,start=performance.now();
  if(matchMedia('(prefers-reduced-motion: reduce)').matches){yaw=a;tilt=b;draw();return;}
  function next(now){const p=Math.min(1,(now-start)/260),e=1-(1-p)**3;yaw=y+(a-y)*e;tilt=t+(b-t)*e;draw();if(p<1)tween=requestAnimationFrame(next);}
  tween=requestAnimationFrame(next);
}
async function fullscreen(){try{if(document.fullscreenElement)await document.exitFullscreen();else await $('viewport').requestFullscreen();}catch{$('status').textContent='FULLSCREEN UNAVAILABLE';}}
document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>view(b.dataset.view));
$('full').onclick=fullscreen;
canvas.onpointerdown=e=>{cancelAnimationFrame(tween);drag={x:e.clientX,y:e.clientY,moved:false};canvas.setPointerCapture(e.pointerId);};
canvas.onpointermove=e=>{
  const tip=$('tip');
  if(drag){const x=e.clientX-drag.x,y=e.clientY-drag.y;drag.moved ||= Math.abs(x)+Math.abs(y)>2;if(drag.moved){yaw+=x*.008;tilt=Math.max(-1.35,Math.min(Math.PI/2,tilt+y*.008));drag.x=e.clientX;drag.y=e.clientY;draw();}tip.hidden=true;return;}
  const hit=hits.find(p=>Math.hypot(e.offsetX-p.x,e.offsetY-p.y)<9);
  tip.hidden=!hit;if(hit){tip.textContent='WP '+(hit.i+1)+' / '+coordinate(hit.p);tip.style.left=Math.max(0,Math.min(canvas.clientWidth-155,hit.x+8))+'px';tip.style.top=Math.max(0,hit.y-28)+'px';}
};
canvas.onpointerup=e=>{if(drag&&!drag.moved){const hit=hits.find(p=>Math.hypot(e.offsetX-p.x,e.offsetY-p.y)<10);if(hit){point=hit.i;draw();}}drag=null;};
canvas.onpointercancel=()=>{drag=null;};canvas.onpointerleave=()=>{$('tip').hidden=true;};
canvas.addEventListener('wheel',e=>{e.preventDefault();zoom=Math.max(.55,Math.min(2.5,zoom*Math.exp(-e.deltaY*.001)));draw();},{passive:false});
$('viewport').onkeydown=e=>{
  if(e.target!==$('viewport'))return;
  if(e.key.toLowerCase()==='f')fullscreen();
  else if(e.key==='1')view('iso');
  else if(e.key==='2')view('top');
  else if(e.key==='3')view('side');
  else if(e.key.startsWith('Arrow')){e.preventDefault();if(e.key==='ArrowLeft')yaw-=.12;if(e.key==='ArrowRight')yaw+=.12;if(e.key==='ArrowUp')tilt=Math.min(Math.PI/2,tilt+.12);if(e.key==='ArrowDown')tilt=Math.max(-1.35,tilt-.12);draw();}
};
new ResizeObserver(draw).observe(canvas);
$('scene').onchange=()=>load();$('mode').onchange=()=>load();$('command').onsubmit=e=>{e.preventDefault();load(true);};
fetchJson('/api/config').then(c=>{configuration=c;$('mode').options[2].disabled=!c.live;modeHelp($('mode').value);}).catch(()=>{configuration.reason='Cannot reach the local server configuration. Reload from the server URL.';modeHelp($('mode').value);});
load();
