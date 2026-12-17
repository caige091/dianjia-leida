'use strict'
const $ = s=>document.querySelector(s), $$ = s=>[...document.querySelectorAll(s)]
const safe = v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const paths={
 chart:'M3 4v16h18M6 14l5-6 4 4 6-7M16 5h5v5',
 database:'M20 5c0 4-16 4-16 0s16-4 16 0v14c0 4-16 4-16 0V5M4 12c0 4 16 4 16 0',
 phone:'M8 2h8q3 0 3 3v14q0 3-3 3H8q-3 0-3-3V5q0-3 3-3M11 18.4h2M10 5h4',
 help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 2.8q-1 .5-1 2M12 17v.1',
 pin:'M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 0 1 16 0M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
 clock:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
 search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5',
 star:'M12 2l3 6.5 7 1-5 5 1.2 7-6.2-3.3-6.2 3.3 1.2-7-5-5 7-1Z',
 pointer:'m5 3 15 10-7 1-4 6zM13 14l5 7',
 refresh:'M21 4v6h-6M3 20v-6h6M4 9a8.5 8.5 0 0 1 15-3l2 4M3 14l2 4a8.5 8.5 0 0 0 15-3',
 upload:'M4 16v5h16v-5M12 16V3m-6 6 6-6 6 6',
 download:'M4 16v5h16v-5M12 3v13m-6-6 6 6 6-6',
 bolt:'M14 2 4 14h7l-1 8 10-13h-7z',right:'M9 5l7 7-7 7',
 up:'M12 20V4m-6 6 6-6 6 6',down:'M12 4v16m-6-6 6 6 6-6',
 close:'M6 6l12 12M6 18 18 6',trash:'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
 start:'M6 3l14 9-14 9Z',pause:'M8 4v16M16 4v16',stop:'M5 5h14v14H5z',
}
const ico=name=>`<i aria-hidden="true"><svg viewBox="0 0 24 24"><path d="${paths[name]}"/></svg></i>`
$$('[data-icon]').forEach(i=>i.outerHTML=ico(i.dataset.icon))
const key=$('[name="local-key"]').content
const colors=['#2455df','#008572','#b96520']
const pad=n=>String(n).padStart(2,'0')
const beijing=()=>{const d=new Date(Date.now()+8*3600000);return d.getUTCHours()*60+d.getUTCMinutes()}
const hh=m=>pad(Math.floor(m/60))+':'+pad(m%60)
const minutes=t=>Number(t.slice(0,2))*60+Number(t.slice(3,5))
const money=n=>Number(n).toFixed(4).replace(/0{1,2}$/,'')
const timeLabel=t=>t.slice(0,16).replace('T',' ')
const pileCount=s=>s.totalDisplayed==null?'桩数未知':'共 '+s.totalDisplayed+' 个'
const today=()=>new Date(Date.now()+28800000).toISOString().slice(0,10)
const past=s=>s.observedAt.slice(0,10)!==today()
const short=s=>s.name.match(/\(([^()]*)\)$/)?.[1].replace(/^南通(市)?(崇川区?)?/,'')||s.name
const rate=(s,m)=>s.periods.find((r,j)=>minutes(r.start)<=m && (m<minutes(r.end)||j===s.periods.length-1&&m===1439&&r.end==='23:59'))
const quote=(s,m)=>rate(s,m)?.reference
const priceLabel=(s,m)=>quote(s,m)==null?'暂无报价':'¥'+money(quote(s,m))
function next(s,m) {
 const r=rate(s,m), k=s.periods.indexOf(r)
 if(!r)return
 for(let i=1;i<s.periods.length;i++){
  const n=s.periods[(i+k)%s.periods.length]
  if(n.reference!==r.reference)return {value:n.reference,time:(minutes(n.start)<=m?'次日 ':'')+n.start}
 }
}
let stations=[], view='compare', offset=30, arrival=0, clock=beijing(), favorites=false, asc=true, job={state:'idle'}, lastTask='', working=false, currentHistory=[], chartState
let pollTimer, polling=false, failures=0, refreshStations=true, exiting=false, taskVersion=0
let toastTimer
function toast(text) {
 const bar=$('#toast');bar.textContent=text;bar.hidden=false
 clearTimeout(toastTimer);toastTimer=setTimeout(()=>bar.hidden=true,4700)
}
function modal(title,body,action='知道了',cancel=false,danger=false) {
 const el=$('#modal')
 if(el.open)el.close()
 el.innerHTML=`<div class="line"><h2>${safe(title)}</h2><button class="icon" data-close aria-label="关闭">${ico('close')}</button></div>${body}<div class="actions">${cancel?'<button data-close class="btn">取消</button>':''}<button class="btn ${danger?'danger':'primary'}" id="confirm">${safe(action)}</button></div>`
 el.returnValue='';el.showModal()
 return new Promise(resolve=>{el.onclose=()=>resolve(el.returnValue==='yes');$('#confirm').onclick=()=>el.close('yes')})
}
async function api(name,obj={},file=false){
 const signal=['ping','stations'].includes(name)?AbortSignal.timeout(10000):undefined
 const res=await fetch('/api/'+name,{method:'POST',headers:{'Content-Type':'application/json','X-Local-Key':key},body:JSON.stringify(obj),signal})
 if(!res.ok)throw Object.assign(Error((await res.json()).error||'无法处理请求'),{status:res.status})
 return file?res.blob():res.json()
}
function caught(e){
 const msg=e instanceof TypeError&&/fetch/i.test(e.message)?'请求未能确认，正在重连。请核对进度后再操作。':e.message
 if($('#detail').open)modal('操作未完成','<p>'+safe(msg)+'</p>')
 else toast(msg)
}
async function load(){
 const d=await api('stations')
 stations=d.stations
 $('#path').textContent='本机数据库　'+d.path
 $('#place').hidden=!stations.length||stations.some(s=>!(/南通|崇川/.test(s.name+s.address)))
 render()
}
function navigate(page) {
 view=page
 for(const b of $$('nav button')) {
  const active=b.dataset.page===page
  b.classList.toggle('active',active)
  if(active){b.setAttribute('aria-current','page');document.title='充电时刻 · '+b.textContent.trim()}
  else b.removeAttribute('aria-current')
  $('#'+b.dataset.page).hidden=!active
 }
 render();window.scrollTo(0,0)
}
const match=(s,q)=>(s.name+s.address+s.provider).toLowerCase().includes(q.trim().toLowerCase())
function results(){
 const cap=$('#cap').value, kind=$('#kind').value
 return stations.filter(s=>match(s,$('#keyword').value)&&(!favorites||s.favorite)&&(!kind||kind===s.type)&&(cap===''||quote(s,arrival)<=Number(cap)))
 .sort((a,b)=>{
  const x=quote(a,arrival),y=quote(b,arrival)
  if(x==null||y==null)return Number(x==null)-Number(y==null)||a.id-b.id
  return (asc?1:-1)*(x-y)||(quote(a,clock)??Infinity)-(quote(b,clock)??Infinity)||a.id-b.id
 })
}
function syncTime(){
 clock=beijing()
 if(offset!==null)arrival=(clock+offset)%1440
 $('#arrival').value=hh(arrival)
 $$('.segments button').forEach(b=>{const pressed=Number(b.dataset.delay)===offset;b.classList.toggle('chosen',pressed);b.setAttribute('aria-pressed',pressed)})
 $('#chart').setAttribute('aria-valuenow',arrival);$('#chart').setAttribute('aria-valuetext',hh(arrival))
}
function setMinute(m){
 offset=null;arrival=Math.max(0,Math.min(1439,Math.round(m)));render()
}
function render(){
 syncTime()
 if(view==='compare')compare()
 if(view==='library')library()
 if(view==='collect')drawJob()
}
const fav=s=>`<button class="icon star ${s.favorite?'on':''}" data-action="fav" data-key="${s.id}" aria-label="${s.favorite?'取消收藏':'收藏'}${safe(s.name)}" aria-pressed="${!!s.favorite}">${ico('star')}</button>`
const stationCell=s=>`<div class="station">${fav(s)}<div><div class="station-title">${safe(s.name)}</div><span class="station-address" title="${safe(s.address)}">${safe(s.address)}</span></div></div>`
const empty=(msg,action,txt)=>`<div class="empty">${ico('search')}${msg}<button class="btn" data-action="${action}">${txt}</button></div>`
function compare(){
 const rows=results(), now=hh(clock), target=hh(arrival)
 $('#stationCount').textContent=rows.length
 $('#favOnly').setAttribute('aria-pressed',favorites)
 $('#prices').innerHTML=!rows.length?(stations.length?empty('没有符合条件的站点','clear','清除筛选'):empty('本机还没有充电站数据','collect','前往手机采集')):`
 <table class="price-table"><thead><tr><th>站名与地址</th><th class="wide">充电类型</th><th>现在 ${now}</th><th class="focus-col" aria-sort="${asc?'ascending':'descending'}"><button class="sort" data-action="sort" title="切换到站价排序">到站 ${target}${ico(asc?'up':'down')}</button></th><th class="wide">下次调价</th><th class="sample-time">采集时间</th><th class="chev"></th></tr></thead><tbody>
 ${rows.map(s=>{
 const current=quote(s,clock),price=quote(s,arrival),delta=price-current,n=next(s,arrival)
 const deltaText=!Number.isFinite(delta)?'':delta===0?'价格不变':(delta<0?'便宜 ':'贵 ')+money(Math.abs(delta))+' 元'
 return `<tr tabindex="0" data-id="${s.id}" aria-label="查看${safe(s.name)}分时价"><td>${stationCell(s)}</td><td class="wide"><span class="tag">${ico('bolt')}${safe(s.type)}</span><span class="minor">${pileCount(s)}</span></td>
 <td><span class="num">${current==null?'暂无报价':money(current)}</span></td>
 <td class="focus-col"><span class="focus-price">${price==null?'暂无报价':money(price)}</span><span class="minor ${delta<0?'down':delta>0?'up':''}">${deltaText}</span></td>
 <td class="wide">${n?`<span class="next">${n.time}</span><span class="minor ${n.value>price?'up':'down'}">${n.value>price?'涨至':'降至'} ${money(n.value)}</span>`:price==null?'00:01 起有报价':s.periods[0].start==='00:01'?'已列时段同价':'全天同价'}</td>
 <td class="sample-time" title="${timeLabel(s.observedAt)}">${timeLabel(s.observedAt).slice(5)}<span class="minor ${past(s)?'up':''}">${safe(s.source)}${past(s)?' · 非今日':''}</span></td>
 <td class="chev">${ico('right')}</td></tr>`}).join('')}</tbody></table>`
 const old=rows.filter(past).length
 $('#dataNote').textContent=old?`${old} 座站的价格不是今天采集的，出发前请核实。`:rows.length?'按已采集的时段表估算，实际价格以充电站为准。':''
 $('#dataNote').classList.toggle('up',old>0)
 plot(rows)
}
function plot(rows){
 const chart=$('#chart'), box=chart.getBoundingClientRect()
 if(!box.width||view!=='compare')return
 const shown=rows.slice(0,3)
 $('#legends').innerHTML=shown.map((s,i)=>`<button class="legend" data-action="detail" data-key="${s.id}" style="--c:${colors[i]}" title="${safe(s.name)}"><span></span>${safe(short(s).slice(0,17))}<strong>${priceLabel(s,arrival)}</strong></button>`).join('')
 $('#chartNote').textContent=shown.length?(rows.length>3?'显示排序前 3 站 · ':'')+(arrival<clock?'跨日按同一价目表估算':''):''
 if(!shown.length){chart.innerHTML='<div class="empty">没有可显示的价格曲线</div>';chartState=null;return}
 const w=box.width,h=box.height,l=41,r=w-19,b=h-26,t=32
 const vals=shown.flatMap(s=>s.periods.map(r=>r.reference))
 const min=Math.min(...vals),max=Math.max(...vals)
 const steps=[.01,.02,.025,.05,.1,.15,.2,.25,.3,.4,.5,1,2,5,10,20,25,50,100]
 const step=steps.find(d=>d>=Math.max(.04,max-min)/4)||Math.max(.01,(max-min)/4)
 const lo=Math.max(0,Math.floor((min-step*.1)/step)*step)
 const lines=Math.max(3,Math.ceil((max+step*.1-lo)/step))
 const x=m=>l+(r-l)*m/1440, y=v=>b-(b-t)*(v-lo)/(lines*step)
 const mx=x(arrival),tx=Math.max(49,Math.min(w-48,mx))
 let svg=`<svg viewBox="0 0 ${w} ${h}" aria-hidden="true"><defs><linearGradient id="under" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#2455df" stop-opacity=".105"/><stop offset="1" stop-color="#2455df" stop-opacity=".015"/></linearGradient></defs>`
 for(let i=0;i<=lines;i++){
 const v=lo+i*step, yy=y(v)
 svg+=`<text x="0" y="${yy+4}" class="axis">${v.toFixed(step===.025?3:2)}</text><path class="tick" d="M${l} ${yy}H${r}"/>`
 }
 for(let k=0;k<=24;k+=(w<500?6:w<870?3:2))
 svg+=`<text class="axis" text-anchor="middle" x="${x(k*60)}" y="${h-2}">${pad(k)}:00</text>`
 const paths=shown.map(s=>s.periods.map((v,i)=>`${i?'V':'M'+x(minutes(v.start))+' '}${y(v.reference)} H${x(i===s.periods.length-1?1440:minutes(v.end))}`).join(' '))
 svg+=`<path fill="url(#under)" d="${paths[0]} V${b} H${x(minutes(shown[0].periods[0].start))}Z"/>`
 paths.forEach((d,i)=>{svg+=`<path d="${d}" fill="none" stroke="${colors[i]}" stroke-width="${i===0?3:2.7}" stroke-linejoin="round" ${i===1?'stroke-dasharray="9 4"':i===2?'stroke-dasharray="3 3"':''}/>`})
 svg+=`<path stroke="#334768" stroke-width="1.4" stroke-dasharray="4 3" d="M${mx} 24V${b}"/><path stroke="#334768" d="M${tx} 21L${mx} 28"/>
 <rect x="${tx-36}" y="0" width="72" height="24" rx="7" fill="#172e53"/><text fill="white" font-size="13" font-weight="600" x="${tx}" y="17" text-anchor="middle">${hh(arrival)}</text>`
 shown.forEach((s,i)=>{if(rate(s,arrival))svg+=`<circle class="price-marker" cx="${mx}" cy="${y(rate(s,arrival).reference)}" r="5.7" fill="${colors[i]}"/>`})
 chart.innerHTML=svg+`<line class="move" x1="0" x2="0" y1="${t}" y2="${b}" stroke="#74839b" stroke-dasharray="3 3"/></svg><div class="chart-tip" hidden></div>`
 chartState={shown,x,l,r,w}
}
function pos(e){
 const a=chartState,z=e.clientX-$('#chart').getBoundingClientRect().left
 return Math.min(1439,Math.max(0,Math.round((z-a.l)/(a.r-a.l)*288)*5))
}
$('#chart').onclick=e=>{if(chartState)setMinute(pos(e))}
$('#chart').onkeydown=e=>{
 if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){
  e.preventDefault();setMinute(e.key==='End'?1439:e.key==='Home'?0:arrival+(e.key==='ArrowLeft'?-5:5))
 }
}
$('#chart').onpointermove=e=>{
 if(!chartState||e.pointerType==='touch')return
 const m=pos(e),cx=chartState.x(m),tip=$('.chart-tip')
 $('.move').setAttribute('transform','translate('+cx+' 0)')
 tip.innerHTML='<b>'+hh(m)+'</b>'+chartState.shown.map(s=>`<div><span>${safe(short(s).slice(0,16))}</span><strong>${priceLabel(s,m)}</strong></div>`).join('')
 tip.hidden=false
 tip.style.left=Math.max(0,Math.min(chartState.w-tip.offsetWidth,cx>chartState.w*.55?cx-tip.offsetWidth-13:cx+13))+'px'
}
$('#chart').onpointerleave=()=>{if($('.chart-tip'))$('.chart-tip').hidden=true}
new ResizeObserver(()=>{if(view==='compare')plot(results())}).observe($('#chart'))

function library(){
 const rows=stations.filter(s=>match(s,$('#dbSearch').value)).sort((a,b)=>b.observedAt.localeCompare(a.observedAt))
 $('#dbCount').textContent=stations.length
 $('#dbInfo').textContent=`${rows.length} 座站 · ${rows.reduce((n,s)=>n+s.historyCount,0)} 次采集`
 $('#dbTable').innerHTML=rows.length?`<table><thead><tr><th>站名与地址</th><th>运营商</th><th>类型 / 数量</th><th>全天价格区间</th><th>最近采集</th><th>操作</th></tr></thead><tbody>
 ${rows.map(s=>{
 const v=s.periods.map(r=>r.reference)
 return `<tr tabindex="0" data-id="${s.id}"><td>${stationCell(s)}</td><td>${safe(s.provider)}<span class="minor">${safe(s.source)}</span></td><td>${safe(s.type)} · ${pileCount(s)}<span class="minor">${safe(s.powerLabel||'')}</span></td>
 <td>${money(Math.min(...v))} – ${money(Math.max(...v))}<span class="minor">${s.periods.length} 个时段</span></td>
 <td>${timeLabel(s.observedAt)}<span class="minor">${s.historyCount} 次采集</span></td>
 <td><div class="group"><button class="link" data-key="${s.id}" data-action="detail">历史</button><button class="icon danger" data-key="${s.id}" data-action="delete" aria-label="删除${safe(s.name)}">${ico('trash')}</button></div></td></tr>`
 }).join('')}</tbody></table>`:empty('没有找到站点',stations.length?'clear':'import',stations.length?'重置搜索':'导入 JSON')
}
let historyRows=[], expandedHistory=false
function groupPrices(history){
 const grouped=[]
 let last
 for(const row of history){
  const signature=JSON.stringify([row.provider,row.periods.map(p=>[p.start,p.end,p.reference,p.electricity,p.service])])
  if(signature!==last){grouped.push(row);last=signature}
 }
 return grouped
}
async function showStation(id){
 currentHistory=await api('history',{id})
 if(!currentHistory.length)return toast('这座站已被删除。')
 expandedHistory=false
 historyRows=groupPrices(currentHistory)
 drawStation(0)
 $('#detail').showModal()
}
function drawStation(index){
 const versions=expandedHistory?currentHistory:historyRows
 const s=versions[index],r=rate(s,arrival),panel=$('#detail')
 panel.innerHTML=`<div class="line"><h3>站点详情</h3><div class="group">${fav(stations.find(a=>a.id===s.id)||s)}<button class="icon" data-close aria-label="关闭">${ico('close')}</button></div></div>
 <h2>${safe(s.name)}</h2><p>${safe(s.address)}</p>
 <p>${safe(s.provider)}　${safe(s.type)}　${pileCount(s)}　${safe(s.powerLabel||'')}</p>
 <div class="line history"><label for="version">${expandedHistory?"采集记录":"价格版本"}</label><select id="version">${versions.map((a,i)=>`<option value="${i}" ${index===i?'selected':''}>${timeLabel(a.observedAt)}:${safe(a.observedAt.slice(17,19))} ${i===0?'（最近）':''}</option>`).join('')}</select></div>
 ${historyRows.length<currentHistory.length?`<div class="line"><span class="muted">${currentHistory.length} 次采集，${historyRows.length} 个价格版本</span><button id="allHistory" class="link">${expandedHistory?'折叠相同价目表':'查看全部采集记录'}</button></div>`:''}
 <p>采集时空闲 ${s.idleAtDetail??'未知'} / ${s.totalDisplayed??'未知'}　数据来源为${safe(s.source)}</p>
 <div class="head-price"><div><h3>${hh(arrival)} 到站参考价</h3><p>${r?'适用时段　'+r.start+' – '+r.end:'价目表从 00:01 开始'}</p></div><div><strong>${priceLabel(s,arrival)}</strong>${r?' / 度':''}</div></div>
 <div class="line"><h3>分时价目表</h3><span class="muted">元 / 度</span></div>
 <table><thead><tr><th>计费时段</th><th>电费</th><th>服务费</th><th>参考价</th></tr></thead><tbody>
 ${s.periods.map(x=>`<tr class="${x===r?'selected':''}"><td>${x.start} – ${x.end}</td><td>${money(x.electricity)}</td><td>${money(x.service)}</td><td><b>${money(x.reference)}</b></td></tr>`).join('')}</tbody></table>
 <p>仅反映所选采集时刻的价目表，优惠、停车费和实际结算价以充电站为准。</p>`
 $('#version').onchange=e=>drawStation(Number(e.target.value))
 if($('#allHistory'))$('#allHistory').onclick=()=>{
  expandedHistory=!expandedHistory
  const idx=expandedHistory?currentHistory.indexOf(s):groupPrices(currentHistory.slice(0,index+1)).length-1
  drawStation(Math.max(0,idx))
 }
}
const taskStates={idle:'尚未开始',running:'采集中',pausing:'正在暂停',paused:'已暂停',completed:'已完成',error:'需要处理',stopped:'已停止',stopping:'正在停止'}
const active=()=>['running','pausing','stopping'].includes(job.state)
const jobBtn=(op,text,icon,style='',disabled=false)=>`<button class="btn ${style}" data-action="${op}" ${disabled?'disabled':''}>${ico(icon)}${text}</button>`
function drawJob(){
 const j=job, state=j.state
 const busy=active(), again=['paused','error'].includes(state), locked=busy||again
 const count=(j.done||0)+(j.failed||0)
 $('#runState').textContent=taskStates[state]||state
 $('#runState').className='state '+state
 const limit=locked||j.id&&state!=='idle'?j.limit:($('#limit').disabled?0:Number($('#limit').value))
 if(locked){
  $('#limit').value=j.limit||10
  $('#duplicatePolicy').value=j.refresh?'refresh':'skip'
  $('input[name=range][value='+(j.limit?'some':'all')+']').checked=true
 }
 $('#duplicatePolicy').disabled=locked
 $('#policyNote').textContent=$('#duplicatePolicy').value==='refresh'?'每个站名仅更新一次，保留历史记录。':'按完整站名去重。已保存的同名站不再点击，不占采集名额。'
 $$('[name=range]').forEach(r=>r.disabled=locked)
 $('#limit').disabled=locked||$('input[value=all]').checked
 $('#jobHead').innerHTML=`<strong>${count}</strong><span>${limit?'/ '+limit+' 座':'座 · 当前列表全部'}</span><span>${j.id?'任务 #'+j.id:''}</span>`
 const percent=limit?Math.min(100,Math.floor(count/limit*100)):state==='completed'?100:busy?25:0
 $('#meter').style.width=percent+'%'
 $('#meter').classList.toggle('indeterminate',!limit&&busy)
 $('.meter').setAttribute('aria-valuetext','已处理 '+count+' 座')
 $('#counters').innerHTML=`<span>已保存<b>${j.done||0}</b></span><span>已跳过<b>${j.skipped||0}</b></span><span>未保存<b>${j.failed||0}</b></span><span>已浏览<b>${j.pages||0} 屏</b></span>`
 $('#runMessage').innerHTML=(j.current&&busy?`<b>${safe(j.current)}</b>`:'')+safe(j.message||'连接手机后，在高德地图搜索“充电站”，再点击开始采集。')
 $('#actions').innerHTML=!locked?jobBtn('start','开始采集','start','primary'):(
  (busy?jobBtn('pause',state==='pausing'?'正在暂停':'暂停采集','pause','primary',state!=='running'):jobBtn('resume','继续采集','start','primary'))+
   jobBtn('stop','结束任务','stop','',state==='stopping'))
 $('#jobTime').textContent=(j.updated||'').replace('T',' ').slice(0,19)
 $('#logs').innerHTML=(j.logs||[]).map(l=>`<div class="log"><time>${safe(l.time)}</time><span>${safe(l.message)}</span></div>`).join('')||'<p>采集开始后，这里会显示每座站的处理结果。</p>'
}
function setDevice(model,msg) {
 $('.device').classList.toggle('linked',!!model);$('.mobile').classList.toggle('linked',!!model)
 $('#model').textContent=model||'检测手机'
 $('#phoneTitle').textContent=model||'连接安卓手机'
 $('#phoneTip').textContent=msg||(model?'已通过 USB 调试连接':'请用 USB 数据线连接手机。')
}
async function detect(){
 const btns=$$('[data-action=detect]')
 btns.forEach(b=>b.disabled=true)
 $('#model').textContent='检测中…'
 try{
  const d=await api('detect')
  setDevice(d.model)
  toast('已连接 '+d.model)
  return true
 }catch(e){setDevice('',e.message);toast(e.message);return false}
 finally{btns.forEach(b=>b.disabled=false)}
}
async function task(name){
 const refresh=name==='resume'?job.refresh:$('#duplicatePolicy').value==='refresh'
 const limit=$('input[value=all]').checked?0:Number($('#limit').value)
 if(name==='start'&& !$('input[value=all]').checked&&(!Number.isInteger(limit)||limit<1||limit>9999))return toast('请输入 1 至 9999 之间的整数。')
 if(name==='stop'&&!await modal('结束本次任务？','<p>已经保存的站点和价目表会保留。结束后将不能继续这个任务，如需稍后接着采集，请使用暂停。</p>','结束任务',true,true))return
 if(name==='start'||name==='resume'){
  if(!await detect())return
  const scope=(name==='start'?limit:job.limit)||0
  if(!await modal(name==='start'?'开始采集？':'从断点继续？',`<p>将操作 ${safe($('#model').textContent)} 上高德地图的充电站列表，${scope?'本次任务最多处理 '+scope+' 座站。':'浏览当前列表直至没有新站。'}</p><p>${refresh?'将更新已有站点并保留历史记录。':'只采新站，跳过库内已有站点。'}本次任务内也会去重。</p><p>请确认已获得相应的数据使用许可，并将手机停在充电站列表。采集时请保持屏幕亮起。</p>`,name==='start'?'开始采集':'继续采集',true))return
 }
 job=await api(name,{limit:Number.isInteger(limit)&&limit>0?limit:0,refresh})
 taskVersion++
 lastTask=''
 $('.live').hidden=!active()
 drawJob()
 await pulse()
}
async function updateJob(){
 const version=taskVersion
 const info=await api('ping')
 if(exiting||version!==taskVersion)return
 if(info.exiting)return showExit('已收到退出请求，后台将在当前操作完成后退出。可以关闭此窗口。')
 if(failures)refreshStations=true
 failures=0;$('#offline').hidden=true
 const fingerprint=JSON.stringify(info)
 if(fingerprint!==lastTask){
  if(info.done!==job.done||info.id!==job.id||info.state!==job.state)refreshStations=true
  if((active()||['error','paused'].includes(job.state))&&['completed','stopped'].includes(info.state))$('#duplicatePolicy').value='skip'
  job=info;lastTask=fingerprint
  $('.live').hidden=!active()
  if(view==='collect')drawJob()
 }
 if(refreshStations){
  try{await load();refreshStations=false}
  catch(e){caught(e)}
 }
}
async function pulse(){
 if(polling||exiting)return
 clearTimeout(pollTimer)
 polling=true
 try{await updateJob()}
 catch(e){
  if(exiting)return
  failures++
  const banner=$('#offline')
  banner.hidden=false
  banner.textContent=failures<5?'暂时无法获取采集进度，正在自动重连…':'仍在自动重连。如果后台已关闭，请双击“充电时刻”重新打开。'
  // 服务重启后旧窗口的密钥失效。仅重新加载页面，不重放任何操作。
  if(e.status===403){
   try{
    const res=await fetch('/',{cache:'no-store',signal:AbortSignal.timeout(5000)})
    const meta=new DOMParser().parseFromString(await res.text(),'text/html').querySelector('[name=local-key]')
    if(res.ok&&meta?.content&&meta.content!==key&&!exiting)location.reload()
   }catch{}
  }
 }finally{
  polling=false
  if(!exiting)pollTimer=setTimeout(pulse,failures?Math.min(failures*1000,5000):active()?1050:5000)
 }
}
window.addEventListener('focus',pulse)
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pulse()})
function showExit(message){
 exiting=true
 clearTimeout(pollTimer)
 for(const dialog of $$('dialog[open]'))dialog.close()
 $('#offline').hidden=$('#toast').hidden=$('header').hidden=$('main').hidden=true
 $('#exitStatus').hidden=false
 $('#exitStatus').textContent=message
}
async function quit(){
 if(!await modal('退出充电时刻？','<p>将关闭本机服务。若正在采集，会先处理完当前站并保留进度。只想让采集在后台继续，请取消并直接关闭窗口。</p>','退出程序',true,true))return
 $('#exitStatus').hidden=false
 $('#exitStatus').textContent='正在退出，请等待当前操作完成。'
 try{
  await api('quit')
  showExit('已退出充电时刻，可以关闭此窗口。')
 }catch(e){
  if(!exiting)$('#exitStatus').hidden=true
  throw e
 }
}
async function download(name){
 const url=URL.createObjectURL(await api(name,{},true)),a=document.createElement('a')
 a.href=url;a.download=(name==='backup'?'充电时刻备份':'充电站分时价')+'-'+new Date(Date.now()+28800000).toISOString().slice(0,10)+(name==='backup'?'.json':'.csv')
 document.body.appendChild(a);a.click();a.remove()
 setTimeout(()=>URL.revokeObjectURL(url),30000)
}
async function importFile(file){
 if(!file)return
 if(file.size>32*1024*1024)throw Error('导入文件不能超过 32 MB。')
 let payload
 try{payload=JSON.parse(await file.text())}catch{throw Error('无法解析文件，请使用本程序的 JSON 备份。')}
 if(!Array.isArray(payload?.stations))throw Error('没有找到站点记录。')
 if(!await modal('导入站点数据',`<p>“${safe(file.name)}”包含 ${payload.stations.length} 份记录。导入时按站点及采集时间合并，已有记录会保留。</p>`,'确认导入',true))return
 const r=await api('import',payload)
 $('#dbSearch').value=''
 await load();toast('已新增 '+r.added+' 份记录。')
}
function help(){
 return modal('使用说明',`<ol><li>在安卓手机开启 USB 调试，并允许这台电脑连接。部分小米机型还需要在开发者选项中允许模拟输入。</li><li>在手机高德地图中搜索“充电站”，进入目标区域的列表，保持竖屏、亮屏和解锁。</li><li>进入“手机采集”，先检测手机，再选择数量或当前列表全部。请在许可范围内使用。</li><li>关闭窗口后仍会采集。双击程序即可查看进度，界面短暂断线会自动重连。要关闭后台，请点右上角“退出程序”。</li><li>手机断线或程序退出后，如需续采，请回到原搜索列表，点击“继续采集”。“结束任务”保留已保存的数据。</li><li>在“到站比价”指定时间，或点击价格图。点击站点行可查看电费和服务费明细。</li></ol><p>比价使用最近采集的价目表，跨日沿用同一张表。数据保存在这台电脑，可在“站点管理”导入或备份 JSON。</p>`)
}
async function action(a,id){
 const s=stations.find(x=>x.id===id)
 switch(a){
 case 'clear':$('#keyword').value=$('#kind').value=$('#dbSearch').value=$('#cap').value='';favorites=false;render();break
 case 'help':help();break
 case 'quit':await quit();break
 case 'collect':navigate('collect');break
 case 'coordinates':location.href='/amap.html';break
 case 'sort':asc=!asc;compare();break
 case 'favOnly':favorites=!favorites;compare();break
 case 'detail':await showStation(id);break
 case 'fav':await api('favorite',{id,value:!s.favorite});await load();if($('#detail').open)drawStation(Number($('#version').value));break
 case 'delete':
  if(await modal('删除站点及历史记录？',`<p>将从本机移除“${safe(s.name)}”及其 ${s.historyCount} 条采集记录。删除后只能通过之前的备份恢复。</p>`,'确认删除',true,true)){
   await api('delete',{id});await load();toast('站点已删除。')
  }break
 case 'detect':await detect();break
 case 'start':case 'pause':case 'resume':case 'stop':await task(a);break
 case 'import':$('#upload').click();break
 case 'export':case 'backup':await download(a);break
 }
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('button,[data-id]')
 if(!el)return
 if(el.hasAttribute('data-close'))return el.closest('dialog').close()
 const d=el.dataset
 if(d.page)return navigate(d.page)
 if(d.delay!=null){offset=Number(d.delay);render();return}
 if(working)return
 working=true
 try{await action(d.action||(d.id?'detail':''),Number(d.key||d.id))}
 catch(err){caught(err)}
 finally{working=false}
})
for(const d of $$('dialog'))d.addEventListener('click',e=>{
 if(e.target!==d)return
 const r=d.getBoundingClientRect()
 if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)d.close()
})
document.addEventListener('keydown',e=>{
 if(e.key==='Enter'&&e.target.matches('tr[data-id]'))e.target.click()
})
$('#arrival').onchange=e=>{if(e.target.value)setMinute(minutes(e.target.value));else syncTime()}
$('#arrival').onblur=e=>{if(!e.target.value)syncTime()}
for(const id of ['keyword','kind','cap','dbSearch'])$('#'+id).oninput=render
for(const i of $$('[name=range], #limit, #duplicatePolicy'))i.oninput=()=>{$('#limit').disabled=$('[value=all]').checked;drawJob()}
$('#upload').onchange=e=>{
 const file=e.target.files[0]
 e.target.value=''
 importFile(file).catch(caught)
}
setInterval(()=>{if(beijing()!==clock&&view==='compare')render()},5000)
if(location.hash==='#library')navigate('library')
pulse()
