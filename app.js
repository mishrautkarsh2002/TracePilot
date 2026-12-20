'use strict';
const $ = s => document.querySelector(s);
let selected, token = '', generation = 0;
function add(parent, tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  parent.append(el);
  return el;
}
async function api(path, body) {
  const headers = {'Content-Type':'application/json'};
  if (token) headers.Authorization = 'Bearer ' + token;
  const r = await fetch('/api/' + path, {headers, method:body?'POST':'GET',body});
  if (r.status === 403 && !token) {
    token = prompt('Local API token') || '';
    if (token) return api(path, body);
  }
  const data = await r.json();
  if (!r.ok) { if (r.status === 403) token = ''; throw Error(data.error); }
  return data;
}
function render(item) {
  const d = $('#detail'), r = item.report;
  d.replaceChildren();
  add(d,'small','#'+item.id+' / '+item.state.toUpperCase()+' · '+new Date(item.created*1000).toLocaleString());
  add(d,'h3',item.title);
  if (item.state !== 'ready') {
    add(d,'p',item.state === 'failed'?'Could not complete investigation. Check server logs.':'Comparing telemetry against eight fault classes…');
    return;
  }
  const hero = add(d,'div','','summary');
  add(hero,'h2',r.verdict+' · '+r.elapsed_ms+' ms');
  add(hero,'strong',r.ranked.length ? r.ranked[0].service+' / '+r.ranked[0].label : 'Insufficient evidence');
  if (r.verdict !== 'Likely cause') add(hero,'p','Signals are incomplete or conflicting. Collect more evidence.');
  if (r.summary) add(hero,'p','Local model · '+r.summary);
  add(d,'h2','Ranked hypotheses · relative scores');
  for (const h of r.ranked) {
    const a = add(d,'article','');
    add(a,'b',h.label+' · '+h.service);
    add(a,'small',' / '+h.score);
    add(a,'p',h.action);
    for (const n of h.evidence) add(a,'a','E'+n).href='#E'+n;
  }
  add(d,'h2','Evidence · '+r.changes.length+' recent deployments');
  item.payload.events.forEach((e,i)=>{
    const el = add(d,'article','');
    el.id = 'E'+(i+1);
    add(el,'small',el.id+' / '+e.kind+' / '+e.service+' / −'+e.age_s+' s'+(e.age_s>900?' · outside window':''));
    add(el,'div',e.kind==='metric'?e.name+' = '+e.value:e.text);
  });
  if (item.decision) add(d,'h2','Review · '+item.decision);
  else if (r.ranked.length) {
    add(d,'h2','Review top hypothesis · records decision only');
    for (const decision of ['accepted','rejected']) {
      const b = add(d,'button',decision==='accepted'?'Accept':'Reject');
      b.onclick = ()=>{if(confirm('Mark hypothesis '+decision+'? This review is final.')) create('review',JSON.stringify({id:item.id,decision}));};
    }
  }
  const exportBtn = add(d,'button','Export incident JSON');
  exportBtn.onclick = ()=>{
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify(item,null,2)],{type:'application/json'}));
    a.download = 'incident-'+item.id+'.json'; a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
}
async function load(id) {
  const version = ++generation;
  try {
    const rows = await api('incidents');
    if (generation !== version) return;
    $('#notice').textContent = '';
    selected = id || rows[0]?.id;
    const nav = $('nav'); nav.replaceChildren();
    if (!rows.length) add(nav,'p','No incidents yet.');
    for (const row of rows) {
      const b = add(nav,'button','#'+row.id+' · '+row.state);
      add(b,'div',row.title);
      b.setAttribute('aria-current',String(row.id===selected));
      b.onclick = ()=>load(row.id);
    }
    if (selected) {
      const item = await api('incidents/'+selected);
      if (version !== generation) return;
      render(item);
      if (['running','queued'].includes(item.state)) setTimeout(()=>{if(version===generation) load(selected);},700);
    }
  } catch (e) { $('#notice').textContent = e.message; }
}
async function create(path,body) {
  try { const row = await api(path,body); await load(row.id); }
  catch(e) { $('#notice').textContent = e.message; }
}
$('#demo').onclick = ()=>create('demo','{}');
$('#import').onclick = ()=>$('dialog').showModal();
$('#cancel').onclick = ()=>$('dialog').close();
$('form').onsubmit = e=>{e.preventDefault();$('dialog').close();create('incidents',$('textarea').value);};
load();
