'use strict'
const $ = id => document.getElementById(id)
const token = document.querySelector('meta[name="local-key"]').content
let stations=[], selected, configured=false, editing=false, busy=false, stop=false, standalone=false
const answers = new Map()
const labels={matched:'匹配一致',review:'待核对',empty:'未找到'}
async function api(action, data={}) {
 const response=await fetch('/api/amap-'+action,{
  method:'POST',headers:{'X-Local-Key':token,'Content-Type':'application/json'},body:JSON.stringify(data)
 })
 if(response.status===403)throw Error('当前窗口已过期，请重新打开。')
 const reply=await response.json()
 if(!response.ok)throw Error(reply.error||'请求失败，请稍后再试。')
 return reply
}
function say(text, style=''){
 $('message').textContent=text
 $('message').className=style
}
function fail(e){
 say(e instanceof TypeError?'本机服务无响应，请重新打开窗口确认状态。':e.message,'danger')
}
function confirmAction(title,body,button){
 $('promptTitle').textContent=title
 $('promptBody').textContent=body
 $('yes').textContent=button
 const d=$('confirm')
 $('no').onclick=()=>d.close('no')
 $('yes').onclick=()=>d.close('yes')
 d.returnValue=''
 d.showModal()
 return new Promise(resolve=>d.onclose=()=>resolve(d.returnValue==='yes'))
}
function status(data){
 standalone=data.standalone
 configured=data.configured
 $('return').textContent=standalone?'退出坐标工具':'返回站点管理'
 $('usage').textContent='本次启动已核验 '+data.attempts+' 站，完成 '+data.successes+' 站'
 $('keyStatus').textContent=configured?'已加密保存':'未配置'
 $('keyStatus').className='state'+(configured?' completed':'')
}
const filtered=()=>{
 const q=$('filter').value.trim().toLowerCase()
 return stations.filter(s=>(s.name+s.address).toLowerCase().includes(q))
}
const pending=()=>filtered().filter(s=>!answers.has(s.id)).slice(0,10)
function buttons(){
 const entering=!configured||editing
 $('entry').hidden=!entering
 $('change').hidden=$('forget').hidden=!configured
 $('change').textContent=editing?'取消更换':'更换'
 for(const id of ['secret','city','change','forget','return','filter'])$(id).disabled=busy
 $('choices').inert=busy
 $('query').disabled=busy||!selected
 $('query').textContent=busy?'查询中…':entering?'验证并试查 1 站':'查询本站坐标'
 const count=pending().length
 $('batch').hidden=entering||busy||count<2
 $('batch').textContent='试查列表中 '+count+' 站'
}
function showList(){
 const list=filtered()
 if(!list.includes(selected))selected=list[0]
 $('count').textContent=list.length
 $('choices').replaceChildren()
 if(!list.length)$('choices').append(node('p',stations.length?'没有找到站点':'本机还没有站点。请先导入站点。','empty'))
 for(const s of list){
  const b=node('button','')
  b.setAttribute('aria-pressed',String(selected===s))
  const reply=answers.get(s.id)
  if(reply)b.append(node('em',labels[reply.status],reply.status==='matched'?'down':'up'))
  b.append(node('strong',s.name),node('span',s.address))
  b.onclick=()=>{
   selected=s
   say('')
   $('choices').querySelector('[aria-pressed=true]')?.setAttribute('aria-pressed','false')
   b.setAttribute('aria-pressed','true')
   showStation()
  }
  $('choices').append(b)
 }
 showStation()
}
function node(tag,text,style=''){
 const el=document.createElement(tag)
 el.textContent=text
 el.className=style
 return el
}
function marker(label,point,name){
 const position=point.longitude.toFixed(6)+','+point.latitude.toFixed(6)
 const row=node('div',''),link=node('a',position.replace(',',', '))
 link.href='https://uri.amap.com/marker?coordinate=gaode&src=EnergyRadar&position='+position+'&name='+encodeURIComponent(name)
 link.target='_blank'
 link.rel='noopener noreferrer'
 link.title='在高德地图查看'+label
 row.append(node('span',label),link)
 return row
}
function showStation(){
 buttons()
 $('name').textContent=selected?.name||'请选择站点'
 $('address').textContent=selected?.address||''
 const answer=answers.get(selected?.id)
 $('result').hidden=!answer
 $('candidates').replaceChildren()
 if(!answer)return
 $('match').textContent=labels[answer.status]
 $('match').className=answer.status==='matched'?'down':'up'
 if(!answer.candidates.length)$('candidates').append(node('p','地点搜索、备用关键词和 POI 输入提示都没有找到可用坐标，请核对城市、站名和地址。'))
 for(const c of answer.candidates){
  const block=node('div','','candidate')
  block.append(node('strong',c.name),node('p',c.address),node('p',c.reason),marker('站点',c,c.name))
  if(c.entrance)block.append(marker('入口',c.entrance,c.name+'入口'))
  else block.append(node('p','高德未提供入口坐标，地库站请核对车辆入口。'))
  $('candidates').append(block)
 }
}
async function query(rows,batch=false){
 if(busy||!rows.length)return
 const city=$('city').value.trim()
 if(!/^[\u3400-\u9fff]{2,32}$/.test(city))return say('请检查查询城市。','danger')
 const entering=!configured||editing
 if(entering&&!/^[A-Za-z0-9]{32}$/.test($('secret').value.trim())){
  $('secret').focus()
  return say('请输入 32 位的 Web 服务 Key。','danger')
 }
 if(batch&&!await confirmAction('试查所列站点？',city+' · 每站最多请求 5 次，共最多 '+(rows.length*5)+' 次，遇到错误会停止。\n\n'+rows.map(s=>s.name).join('\n'),'开始试查'))return
 busy=true
 stop=false
 $('stop').hidden=!batch
 buttons()
 let done=0,matched=0
 try{
  for(const s of rows){
   if(stop)break
   selected=s
   answers.delete(s.id)
   showList()
   say(batch?'正在查询第 '+(done+1)+' / '+rows.length+' 站…':'正在向高德查询…')
   const args={id:s.id,city}
   if(entering){
    args.key=$('secret').value.trim()
    $('secret').value=''
   }
   const request=api('query',args)
   delete args.key
   const reply=await request
   editing=false
   status(reply)
   answers.set(s.id,reply)
   done++
   if(reply.status==='matched')matched++
  }
  say(batch?(stop?'已停止。':'')+'已查 '+done+' 站，匹配一致 '+matched+' 站。':entering?'验证成功，Key 已加密保存。':'已完成查询。','down')
 }catch(e){
  try{status(await api('status'))}catch{}
  fail(e)
 }finally{
  $('stop').hidden=true
  busy=false
  showList()
 }
}
$('change').onclick=()=>{editing=!editing;$('secret').value='';say('');buttons();if(editing)$('secret').focus()}
$('forget').onclick=async()=>{
 if(!await confirmAction('清除本机 Key？','只移除当前数据目录中的加密配置。高德账号和站点数据会保留。','确认清除'))return
 try{
  status(await api('clear'))
  editing=false
  $('secret').value=''
  answers.clear()
  showList()
  say('已清除本机 Key。')
 }catch(e){fail(e)}
}
$('city').oninput=()=>{answers.clear();say('');showList()}
$('filter').oninput=()=>{say('');showList()}
$('query').onclick=()=>query([selected])
$('batch').onclick=()=>query(pending(),true)
$('stop').onclick=()=>{stop=true;$('stop').hidden=true;say('当前请求结束后停止。')}
$('return').onclick=async()=>{
 $('secret').value=''
 if(!standalone){location.href='/#library';return}
 try{
  await api('close')
  document.body.replaceChildren(node('p','已退出坐标工具，可以关闭此窗口。','empty'))
 }catch(e){fail(e)}
}
window.addEventListener('pagehide',()=>{$('secret').value=''})
async function init(){
 status(await api('status'))
 $('return').disabled=false
 stations=(await api('stations')).stations
 showList()
}
init().catch(fail)
