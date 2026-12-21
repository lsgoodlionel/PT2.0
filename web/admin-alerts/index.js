const base='/api/v1/ops/admin-alerts';
const note=document.querySelector('#notice');
const recipient=document.querySelector('#recipient');
const enabled=document.querySelector('#enabled');
const events=document.querySelector('#events');
let revision=0;
const statusText={accepted:'模拟投递已受理',rejected:'明确拒绝',unknown:'投递结果未知',pending:'待处理',not_due:'未到恢复阶段',sending:'处理中'};
const csrf=()=>decodeURIComponent((document.cookie.split('; ').find(x=>x.startsWith('pt_csrf='))||'').slice(8));
async function request(path,options={}){const r=await fetch(base+path,{credentials:'same-origin',cache:'no-store',...options});const data=await r.json();if(!r.ok)throw Error(data.error?.message||'操作失败');return data}
async function refresh(){const s=await request('/settings');revision=s.revision;recipient.value=s.recipient;enabled.checked=!!s.enabled;const rows=(await request('/events')).items;events.replaceChildren();for(const item of rows){const li=document.createElement('li');const info=document.createElement('span');info.dataset.eventId=item.id;info.tabIndex=-1;info.textContent=`${item.service}：${item.recovered_at?'已恢复':'故障中'}；投递 ${statusText[item.failure_delivery]||'状态待核'}；恢复投递 ${statusText[item.recovery_delivery]||'状态待核'}；${item.ack_at?'管理员已确认':'待管理员确认'}`;li.append(info);if(!item.ack_at){const button=document.createElement('button');button.textContent='确认已知悉';button.onclick=async()=>{try{await request('/events/'+encodeURIComponent(item.id)+'/ack',{method:'POST',headers:{'X-CSRF-Token':csrf()}});await refresh();[...events.querySelectorAll('span')].find(x=>x.dataset.eventId===item.id)?.focus()}catch(e){note.textContent=e.message}};li.append(button)}events.append(li)}}
document.querySelector('#settings').onsubmit=async e=>{e.preventDefault();try{await request('/settings',{method:'PUT',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf(),'Idempotency-Key':crypto.randomUUID()},body:JSON.stringify({expected_revision:revision,recipient:recipient.value,enabled:enabled.checked})});note.textContent='设置已保存';await refresh()}catch(err){note.textContent=err.message}};
refresh().catch(e=>{note.textContent=e.message});
