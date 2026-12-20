const $=id=>document.getElementById(id);
let csrf='',documents=[],current=null,taskDocs={},poll=null,dirty=false,matrixDrafts=false;
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;}
let noticeTimer;
function notify(text){
 $('notice').textContent=text;
 const node=$('review-notice');
 if(current&&!$('review').classList.contains('hidden')){
  node.textContent=text;node.hidden=false;clearTimeout(noticeTimer);
  noticeTimer=setTimeout(()=>{node.hidden=true;},5500);
 }
}
async function api(url,options={}){const r=await fetch(url,{...options,headers:{...(options.body instanceof FormData?{}:{'Content-Type':'application/json'}),'X-CSRF-Token':csrf,...options.headers}});if(!r.ok){let e;try{e=await r.json();}catch{e={detail:'Ошибка приложения: '+r.status};}if(Array.isArray(e.detail)){
 const error=e.detail[0],name=error.loc?.at(-1),labels={heading:'Заголовок протокола',title:'Заголовок',explanation:'Объяснение',suggestion:'Предложение',quote:'Цитата',lawyer_note:'Комментарий юриста'};
 const msg=error.ctx?.min_length?'минимум символов — '+error.ctx.min_length:error.ctx?.max_length?'максимум символов — '+error.ctx.max_length:'проверьте значение';
 throw new Error((labels[name]||'Данные формы')+' · '+msg);
}throw new Error(typeof e.detail==='string'?e.detail:'Проверьте введённые данные.');}return r.json();}
const post=(url,body={})=>api(url,{method:'POST',body:JSON.stringify(body)});
function handle(fn){return async e=>{try{await fn(e);}catch(e){notify(e.message);}};}
function setOptions(select,items,optional=false){const previous=select.value;select.replaceChildren();if(optional){const o=el('option','Не загружен');o.value='';select.append(o);}for(const item of items){const o=el('option',item.name);o.value=item.id;select.append(o);}if([...select.options].some(o=>o.value===previous))select.value=previous;}
async function bootstrap(){
 const info=await api('/api/bootstrap');
 if(!csrf&&!info.gigachat.configured)$('mode').value='demo';
 csrf=info.csrf;
 $('account').textContent=info.gigachat.configured?'Ключ GigaChat настроен':'Ключ GigaChat не задан. Доступна локальная проверка.';
 $('retrieval').textContent=info.retrieval;
}
async function loadDocuments(){
 documents=await api('/api/documents');
 const versions=new Map();
 for(const d of documents){
  const key=d.role+'/'+d.name;
  versions.set(key,(versions.get(key)||0)+1);
 }
 for(const d of documents){
  if(versions.get(d.role+'/'+d.name)>1)d.name+=' · '+d.sha256.slice(0,7);
 }
 for(const [id,role,optional] of [['contract_id','contract',false],['template_id','template',false],['policy_id','policy',false],['specification_id','specification',true],['supplier_id','suppliers',true]])setOptions($(id),documents.filter(d=>d.role===role),optional);syncRows();}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('active',x===b));document.querySelectorAll('.tab').forEach(x=>x.classList.toggle('hidden',x.id!==b.dataset.tab));if(b.dataset.tab==='history')loadTasks().catch(e=>notify(e.message));});
$('models').onclick=handle(async()=>{await bootstrap();setOptions($('model'),await api('/api/models'));notify('Каталог получен. Фактический доступ проверяется при запросе к модели.');});
const documentFields = {contract:'contract_id', template:'template_id', policy:'policy_id', specification:'specification_id', suppliers:'supplier_id'};
function sourceName(c){
 const pages=c.page?'стр. '+c.page+(c.page_end?'–'+c.page_end:''):'';
 return [paragraphName(c.text),pages,c.location].filter(Boolean).join(' · ');
}
async function previewDocument(id){
 const doc=await api('/api/documents/'+id);
 $('preview-title').textContent=doc.name;
 $('preview-info').textContent='Фрагментов — '+doc.clauses.length+' · Символов — '+doc.text.length;
 $('preview-warnings').replaceChildren(...(doc.warnings||[]).map(w=>el('p',w)));
 const area=$('preview-text');
 area.replaceChildren();
 let section;
 for(const c of doc.clauses){
  if(c.section && c.section!==section && c.section!==c.text)area.append(el('h3',c.section));
  section=c.section;
  area.append(el('small',sourceName(c)),el(c.text===section?'h3':'p',c.text));
 }
 $('doc-preview').showModal();
 area.scrollTop=0;
}
function syncRows(){listPolicies();for(const b of document.querySelectorAll('.pick')){const select=$(documentFields[b.dataset.role]);const row=b.closest('.doc-row');row.querySelector('.file-name').textContent=select.value?select.selectedOptions[0].textContent:'Файл не выбран';b.textContent=select.value?'Заменить':'Добавить';b.setAttribute('aria-label',b.textContent+': '+row.querySelector('label').textContent);select.hidden=select.options.length<2;select.required=false;select.onchange=syncRows;
 const doc=documents.find(d=>d.id===select.value);
 let link=row.querySelector('.preview-link');
 if(!link){
  link=el('button',undefined,'preview-link');
  link.type='button';
  select.after(link);
  link.onclick=handle(()=>previewDocument(select.value));
 }
 link.hidden=!doc;
 link.textContent='Просмотреть текст'+(doc?.warnings?.length?' · предупреждений '+doc.warnings.length:'');
 link.classList.toggle('has-warning',!!doc?.warnings?.length);
 link.setAttribute('aria-label',link.textContent+' — '+row.querySelector('label').textContent);
}}
 let pickingRole;for(const b of document.querySelectorAll('.pick'))b.onclick=()=>{pickingRole=b.dataset.role;$('file').value='';$('file').click();};
 $('file').onchange=handle(async()=>{const file=$('file').files[0],extra=pickingRole==='extra',role=extra?'policy':pickingRole,primary=$('policy_id').value;if(!file)return;const data=new FormData();data.append('file',file);data.append('role',role);notify('Читаем документ. Распознавание сканов может занять несколько минут.');
const submit=$('reviewform').querySelector('[type=submit]');
const controls=[submit,$('upload-policy'),...document.querySelectorAll('.pick')];
controls.forEach(b=>b.disabled=true);
try{
const added=await api('/api/documents',{method:'POST',body:data});await loadDocuments();
if(extra&&primary){
 $('policy_id').value=primary;
 if(documents.some(d=>(primary===d.id||extraPolicies.has(d.id))&&d.sha256===added.sha256)){
  syncRows();notify('Это положение уже выбрано.');return;
 }
 extraPolicies.add(added.id);
}else $(documentFields[role]).value=added.id;
syncRows();notify(added.warnings?.length?'Документ добавлен. Откройте «Просмотреть текст» и сверьте предупреждения.':'Документ добавлен.');
}finally{controls.forEach(b=>b.disabled=false);}});
$('reviewform').onsubmit=handle(async e=>{e.preventDefault();for(const role of ['contract','template','policy'])if(!$(documentFields[role]).value){const b=document.querySelector('.pick[data-role='+role+']');b.focus();throw Error('Добавьте документ: '+b.closest('.doc-row').querySelector('label').textContent);}if(dirty&&!confirm('Несохранённые правки текущей проверки будут потеряны. Продолжить?'))return;
const body={additional_policy_ids:[...extraPolicies]};
const previous=tasks.find(t=>t.id===$('previous').value);
if(previous){body.previous_task_id=previous.id;body.previous_revision=previous.revision;}
for(const id of ['title','mode','model','contract_id','template_id','policy_id','specification_id','supplier_id'])body[id]=$(id).value||null;body.model=$('model').value;body.max_steps=+$('max_steps').value;body.max_tokens=+$('max_tokens').value;if(body.mode==='gigachat'&&!body.model)throw new Error('Обновите каталог GigaChat и выберите модель');const submit=$('reviewform').querySelector('[type=submit]');if(submit.disabled)return;submit.disabled=true;
 const feedback=$('submit-progress');
 feedback.textContent='Запускаем проверку…';
 try {
  const result=await post('/api/tasks',body);
  if(await openTask(result.id,true))$('review').scrollIntoView({behavior:'smooth'});
 } finally {
  feedback.textContent='';
  submit.disabled=false;
 }});
const statusNames={queued:'В очереди',running:'Проверка идёт',completed:'Готово к проверке юристом',interrupted:'Нужна проверка или продолжение',failed:'Ошибка'};
let tasks=[];
const extraPolicies=new Set();
function listPolicies(){
 const selected=documents.find(d=>d.id===$('policy_id').value);
 const options=documents.filter(d=>d.role==='policy'&&d.sha256!==selected?.sha256);
 for(const id of extraPolicies)if(!options.some(d=>d.id===id))extraPolicies.delete(id);
 const area=$('extra-policies');
 area.replaceChildren();
 for(const d of options){
  const line=el('div'), label=el('label',undefined,'check-line'), check=el('input');
  check.type='checkbox';check.checked=extraPolicies.has(d.id);
  check.onchange=()=>{
   if(check.checked&&extraPolicies.size===4){check.checked=false;notify('Выбрано четыре дополнительных положения.');return;}
   if(check.checked)extraPolicies.add(d.id);else extraPolicies.delete(d.id);
   $('policy-count').textContent=extraPolicies.size? '· '+extraPolicies.size:'';
  };
  label.append(check,document.createTextNode(d.name));
  const read=el('button','Просмотреть','source-link');
  read.type='button';read.onclick=handle(()=>previewDocument(d.id));
  line.append(label,read);area.append(line);
 }
 $('policy-count').textContent=extraPolicies.size? '· '+extraPolicies.size:'';
}
$('upload-policy').onclick=()=>{
 if(extraPolicies.size>=4){notify('Можно добавить ещё одно положение, если снять отметку с выбранного.');return;}
 pickingRole='extra';$('file').value='';$('file').click();
};
function taskName(t){
 const file=documents.find(d=>d.id===t.request.contract_id);
 return file?.name||t.request.title;
}
function fillPrevious(){
 const list=tasks.filter(t=>t.approved&&t.accepted);
 const previous=$('previous');
 setOptions(previous,list.map(t=>({name:taskName(t)+' · версия '+t.revision+' · '+new Date(t.created).toLocaleString('ru-RU'),id:t.id})),true);
 previous.options[0].textContent='Без сравнения';
 $('previous-label').hidden=!list.length;
}
function startRevision(task){
 const req=task.request;
 for(const id of Object.values(documentFields))$(id).value=id==='contract_id'?'':req[id]||'';
 extraPolicies.clear();
 for(const id of req.additional_policy_ids||[])extraPolicies.add(id);
 $('previous').value=task.id;
 $('title').value=(req.title.replace(/ · новая редакция$/,'')+' · новая редакция').slice(0,160);
 $('mode').value=req.mode==='gigachat'?'gigachat':'demo';
 if($('mode').value==='gigachat'&&[...$('model').options].some(o=>o.value===req.model))$('model').value=req.model;
 syncRows();syncMode();
 document.querySelector('[data-tab=workspace]').click();
 document.querySelector('.pick[data-role=contract]').focus();
 $('workspace').scrollIntoView({block:'start',behavior:reviewMotion()});
 notify('Выбран утверждённый протокол. Добавьте новую редакцию договора и проверьте основания.');
}
function renderHistory(){
 const list=$('tasklist');
 list.replaceChildren();
 const text=$('history-search').value.toLowerCase().trim();
 const filter=$('history-filter').value;
 for(const t of tasks){
  const status=t.approved?'approved':['queued','running'].includes(t.status)?'active':t.status==='failed'?'interrupted':t.status;
  if(filter&&status!==filter)continue;
  const file=taskName(t);
  if(text&&!(file+' '+t.request.title).toLowerCase().includes(text))continue;
  const row=el('div',undefined,'taskrow'),info=el('div'),actions=el('div',undefined,'actions');
  const label=t.approved?'Утверждено':statusNames[t.status];
  info.append(el('strong',t.request.title),el('p',file),el('div',[new Date(t.created).toLocaleString('ru-RU'),label,
   'версия '+t.revision,t.request.mode==='demo'?'Правила':t.request.model,t.count?'решений '+(t.count-t.pending)+' из '+t.count:''].filter(Boolean).join(' · '),'small'));
  const button=el('button','Открыть','quiet');
  button.onclick=handle(async()=>{if(await openTask(t.id))$('review').scrollIntoView({behavior:reviewMotion()});});
  actions.append(button);
  if(t.approved&&t.accepted){
   const revise=el('button','Проверить новую версию','quiet');
   revise.onclick=()=>startRevision(t);actions.append(revise);
  }
  row.append(info,actions);list.append(row);
 }
 if(!list.children.length)list.append(el('p',tasks.length?'Ничего не найдено. Измените запрос или статус.':'Здесь появятся запущенные проверки.'));
}
async function loadTasks(){
 tasks=await api('/api/tasks');renderHistory();fillPrevious();
}
$('history-search').oninput=renderHistory;
$('history-filter').onchange=renderHistory;
$('refresh').onclick=handle(loadTasks);
let loadSequence=0;
let autoLog=false;
async function openTask(id,force=false){
 if(dirty&&!force&&!confirm('Отменить несохранённые правки?'))return;
 clearTimeout(poll);
 const sequence=++loadSequence;
 const next=await api('/api/tasks/'+id);
 if(sequence!==loadSequence)return;
 const docs={};
 const ids=[...Object.values(documentFields).map(key=>next.request[key]),...(next.request.additional_policy_ids||[])];
 await Promise.all(ids.map(async docId=>{
  if(docId)docs[docId]=taskDocs[docId]||await api('/api/documents/'+docId);
 }));
 if(sequence!==loadSequence)return;
 if(current?.id!==id){
  autoLog=false;
  showReviewTab('findings');
  for(const key of ['decision-filter','category-filter','clause-filter','rule-filter'])$(key).value='all';
  $('review-notice').hidden=true;$('protocol-template').open=false;$('version-check').open=true;$('coverage').open=false;
  $('contracttext').scrollTop=0;
  $('logs').replaceChildren();$('count-logs').textContent='…';
  $('supplier-status').textContent='ИНН · ожидает проверки';
 }
 const active=['queued','running'].includes(next.status);
 if(active&&next.request.mode==='gigachat'&&(current?.id!==id||!['queued','running'].includes(current.status))){
  showReviewTab('logs');autoLog=true;
 }else if(!active&&autoLog){
  if(next.status==='completed'&&!$('logs').querySelector('details[open]'))showReviewTab('findings');
  autoLog=false;
 }
 current=next;taskDocs=docs;dirty=false;
 matrixDrafts=addMatrixDrafts();
 renderTask();
 await loadLogs();
 if(sequence===loadSequence&&['queued','running'].includes(current.status))schedulePoll(id);
 return true;
}
function schedulePoll(id){
 poll=setTimeout(async()=>{
  try {await openTask(id,true);}
  catch {
   if(current?.id===id){
    $('analysis-progress').textContent='Не удалось обновить статус. Повторяем запрос…';
    schedulePoll(id);
   }
  }
 },1200);
}
const tones={'нарушение':'red','расхождение':'red','на согласование':'amber','нужны данные':'blue',
 'не проверено':'blue','недостаточно данных':'blue','соответствует':'green','допустимо':'green'};
const reviewTabs=['findings','rules','logs'];
function showReviewTab(key){
 autoLog=false;
 for(const tab of reviewTabs){
  const active=tab===key;
  $('tab-'+tab).setAttribute('aria-selected',String(active));
  $('tab-'+tab).tabIndex=active?0:-1;
  $('panel-'+tab).hidden=!active;
 }
}
for(const key of reviewTabs){
 const tab=$('tab-'+key);
 tab.setAttribute('aria-label',tab.querySelector('span').textContent);
 tab.onclick=()=>showReviewTab(key);
 tab.onkeydown=e=>{
  const index=reviewTabs.indexOf(key);
  const target={ArrowLeft:reviewTabs[(index+2)%3],ArrowRight:reviewTabs[(index+1)%3],Home:'findings',End:'logs'}[e.key];
  if(!target)return;
  e.preventDefault();showReviewTab(target);$('tab-'+target).focus();
 };
}
function reviewMotion(){return matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth';}
function jumpToFinding(id){
 showReviewTab('findings');
 const card=[...$('findings').children].find(item=>item.dataset.finding===id);
 if(!card)return;
 if(card.hidden){$('decision-filter').value='all';$('category-filter').value='all';updateDecisionBar();}
 card.focus({preventScroll:true});
 card.scrollIntoView({block:'center',behavior:reviewMotion()});
}
function renderReviewOverview(findings){
 const rules=current.result?.rule_checks||[];
 $('count-findings').textContent=findings.length;
 $('count-rules').textContent=rules.length;
 const compliant=rules.filter(r=>r.status==='соответствует');
 const counts=[['нарушение','Нарушения'],['на согласование','На согласование'],['нужны данные','Нужны данные']];
 const kpis=counts.map(([category,label])=>{
  const chip=el('button',findings.filter(f=>f.category===category).length+' · '+label,'review-chip');
  chip.dataset.tone=tones[category];
  chip.title='Показать замечания · '+label.toLowerCase();
  chip.onclick=()=>{
   showReviewTab('findings');$('decision-filter').value='all';$('category-filter').value=category;
   updateDecisionBar();$('category-filter').focus();
   $('category-filter').scrollIntoView({block:'center',behavior:reviewMotion()});
  };
  return chip;
 });
 const coverage=el('button',compliant.length+'/'+rules.length+' · Требования выполнены','review-chip');
 coverage.onclick=()=>{showReviewTab('rules');$('rule-filter').value='соответствует';filterRules();$('rule-filter').focus();};
 coverage.title='Показать выполненные требования';
 coverage.dataset.tone='green';
 $('review-kpis').replaceChildren(...kpis,coverage);
 const selected=$('contracttext').querySelector('.selected')?.id;
 const priority=['нарушение','на согласование','нужны данные','допустимо'];
 const annotated=new Map();
 for(const finding of findings){
  for(const ref of [finding.contract,...finding.evidence]){
   if(ref.document_id!==current.request.contract_id)continue;
   const previous=annotated.get(ref.clause_id);
   if(!previous||priority.indexOf(finding.category)<priority.indexOf(previous.category))annotated.set(ref.clause_id,finding);
  }
 }
 const byEvidence=new Set(compliant.map(r=>r.evidence?.clause_id));
 $('contracttext').replaceChildren(...taskDocs[current.request.contract_id].clauses.map(clause=>{
  const finding=annotated.get(clause.id);
  const status=finding?.category||(byEvidence.has(clause.id)&&!current.coverage?.[clause.id]?.ocr_warning&&!current.coverage_summary?.unread.includes(clause.id)?'соответствует':'');
  const row=el('div',undefined,'clause');
  row.id='clause-'+clause.id;
  row.classList.toggle('selected',row.id===selected);
  if(status)row.dataset.tone=tones[status];
  const label=sourceName(clause);
  const head=el(finding?'button':'b',label,finding?'clause-jump':undefined);
  if(status)head.append(el('span',status,'review-chip'));
  if(finding){head.onclick=()=>jumpToFinding(finding.id);row.onclick=e=>{if(!e.target.closest('button,details')&&!getSelection().toString())jumpToFinding(finding.id);};}
  row.dataset.issue=String(!!finding);
  row.dataset.id=clause.id;
  row.append(head,el('span',clause.text));clauseAudit(row,clause);return row;
 }));
 filterClauses();
}
function renderRules(rules){
 const list=$('rule-checks');
 list.replaceChildren();
 $('check-intro').hidden=!rules.length;
 const priority=status=>status==='расхождение'?0:status==='соответствует'?2:1;
 for(const rule of [...rules].sort((a,b)=>priority(a.status)-priority(b.status))){
  const row=el('li');
  row.dataset.status=rule.status;
  const badge=el('span',rule.status,'review-chip');badge.dataset.tone=tones[rule.status];
  const links=el('div',undefined,'rule-links');
  links.append(badge);
  const doc=taskDocs[rule.basis?.document_id];
  if(doc){
   const ref=el('button',doc.name+' · '+refName(rule.basis),'source-link');
   ref.onclick=()=>showSource(doc,rule.basis,ref);links.append(ref);
  }
  if(rule.evidence){
   const link=el('button','Договор · '+refName(rule.evidence)+' ↗','source-link');
   link.onclick=()=>highlight(rule.evidence.clause_id);links.append(link);
  }
  row.append(links,el('strong',rule.requirement));
  if(rule.explanation)row.append(el('p',rule.explanation));
  if(rule.evidence?.quote){
   const details=el('details');
   details.append(el('summary','Цитата из договора'),el('blockquote',rule.evidence.quote));
   row.append(details);
  }
  list.append(row);
 }
 filterRules();
}
function showSource(documentInfo,ref,trigger){
 const dialog=el('dialog',undefined,'source-view');
 dialog.setAttribute('aria-label',documentInfo.name);
 const close=el('button','Закрыть','quiet');close.onclick=()=>dialog.close();
 dialog.append(close,el('h3',documentInfo.name));
 let chosen;
 for(const p of documentInfo.clauses){
  const line=el('p',p.text);dialog.append(line);
  if(p.id===ref.clause_id){line.className='selected';chosen=line;}
 }
 dialog.onclose=()=>{dialog.remove();trigger.focus();};
 document.body.append(dialog);dialog.showModal();chosen?.scrollIntoView({block:'center'});
}
// Legacy reports can hold rule discrepancies without corresponding protocol findings.
function addMatrixDrafts(){
 const result=current.result;
 // Legacy tasks lack the server-side matrix reconciliation.
 if(current.coverage||current.status!=='completed'||current.approved||!result)return false;
 const contract=taskDocs[current.request.contract_id];
 const subject=text=>(text||'').replace(/^\s*\d+(?:\.\d+)*[.)]\s*/, '').match(
  /^(срок поставки|срок оплаты|предоплата|гарантия|общая стоимость|(?:порядок )?при[её]мк[аи])(?=[:.\s]|$)/i
 )?.[0].toLocaleLowerCase('ru').replace(/^(порядок )?при[её]мк[аи]$/, 'приёмка');
 let added=false;
 for(const rule of result.rule_checks||[]){
  if(rule.status!=='расхождение'||result.findings.length>=200)continue;
  const id='matrix-'+rule.id;
  const basis=rule.basis;
  const citation=rule.evidence;
  const target=subject(rule.requirement);
  const original=citation?.document_id===contract.id&&contract.clauses.find(c=>c.id===citation.clause_id);
  const conflicts=Boolean(target&&original&&subject(original.text)&&subject(original.text)!==target);
  const alternatives=conflicts||!original?contract.clauses.filter(c=>target&&subject(c.text)===target):[];
  const clause=alternatives.length===1?alternatives[0]:!conflicts?original:null;
  if(!clause||clause.text.trim().length<3||!basis||
     !taskDocs[basis.document_id]?.clauses.some(c=>c.id===basis.clause_id&&c.text.includes(basis.quote)))continue;
  const exists=result.findings.some(f=>f.id===id||
   (f.contract.clause_id===clause.id&&f.evidence.some(ref=>ref.document_id===basis.document_id&&ref.clause_id===basis.clause_id)));
  if(exists)continue;
  const corrected=clause!==original;
  result.findings.push({
   id,title:('Расхождение по правилу · '+rule.requirement.replace(/^\s*\d+(?:\.\d+)*[.)]\s*/, '')).slice(0,240),
   category:corrected?'нужны данные':'нарушение',
   explanation:corrected?'В чек-листе указан неверный пункт договора. Сверьте найденный пункт с положением перед включением в протокол.':
    ('Выявлено расхождение. '+(rule.explanation||'Сверьте условия в приведённых цитатах.')).slice(0,4000),
   contract:{document_id:contract.id,clause_id:clause.id,quote:clause.text.slice(0,4000)},
   evidence:[basis],suggestion:'',decision:'pending'
  });
  added=true;
 }
 return added;
}

function renderTask(){
 $('review').classList.remove('hidden');$('reviewtitle').textContent=current.request.title;$('reviewbadge').textContent=current.request.mode==='demo'?'Правила':current.request.mode==='gigachat'?(current.request.model||'GigaChat'):'АРХИВ / CHATGPT';
 $('review-filename').textContent=taskDocs[current.request.contract_id].name;
 const waiting=current.status==='queued'||current.status==='running';
 const message=current.status==='queued'?'Проверка в очереди':
  current.request.mode==='gigachat'?'GigaChat анализирует договор. Это может занять некоторое время.':'Сверяем договор с правилами…';
 const indicator=$('analysis-progress');
 const text=waiting?(current.cancel_requested?'Останавливаем. Уже отправленный запрос может занять время и расходовать токены.':
   current.stage?current.stage+'… '+(current.steps?'Вызовов модели — '+current.steps+'. ':'')+'Можно открыть журнал.':message):'';
 $('cancel').hidden=!waiting;
 $('cancel').disabled=!!current.cancel_requested;
 if(indicator.textContent!==text)indicator.textContent=text;
 $('progress').textContent=[current.approved?'Утверждено':statusNames[current.status], 'Версия '+current.revision,
  current.elapsed_ms?(current.elapsed_ms/1000).toLocaleString('ru-RU',{maximumFractionDigits:1})+' с':'',
  current.steps?'Шагов модели '+current.steps:'',current.tokens?current.tokens.toLocaleString('ru-RU')+' токенов':''].filter(Boolean).join(' · ');
 $('manual').hidden=!(current.status==='interrupted' && current.result && current.request.mode==='gigachat');
 const problem=$('reviewerror');
 problem.hidden=!current.error;
 problem.replaceChildren();
 if(current.error){
  const info=current.diagnostic;
  problem.append(el('strong',info?.stage||'Проверка прервана'),el('p',current.error));
  if(info){
   for(const issue of info.locations||[])problem.append(el('p',issue.location+' · '+issue.name));
   problem.append(el('p',info.action),el('small','Сохранено замечаний — '+info.saved+' · '+(info.elapsed_ms/1000).toFixed(1)+' с · '+info.tokens+' токенов'));
  }
  const link=el('button','Открыть журнал','source-link');
  link.onclick=()=>{showReviewTab('logs');$('tab-logs').focus();};
  problem.append(link);
 }
 $('resume').hidden=current.status!=='interrupted'||current.steps>=current.request.max_steps||current.tokens>=current.request.max_tokens;
 const result=current.result;
 renderCoverage();renderVersion();loadTemplate();
 $('summary').textContent=waiting&&result?'Предварительный результат. Решения и правки будут доступны по завершении проверки.':result?.summary||'Здесь появится результат после завершения проверки.';
 const limits=[...(result?.limitations||[]),...Object.values(taskDocs).flatMap(d=>(d.warnings||[]).map(w=>d.name+' — '+w))];
 $('limitations').replaceChildren(...limits.map(text=>el('p',text,'limitation')));
 $('limits-title').textContent='Ограничения проверки ('+limits.length+')';
 renderRules(result?.rule_checks||[]);
 $('findings').replaceChildren();for(const f of result?.findings||[])renderFinding(f);
 $('lawyer_note').value=current.lawyer_note||'';$('lawyer_note').disabled=current.status!=='completed';for(const id of ['save','approve','addfinding'])$(id).disabled=current.status!=='completed';
 updateDecisionBar();approvalUI();
}
function markDirty(refresh=true){
 dirty=true;
 current.approved=false;
 if(refresh===true)updateDecisionBar();
 approvalUI();
}
function approvalUI(){
 const complete=current.status==='completed';
 const changes=dirty||matrixDrafts, approved=complete&&current.approved&&!changes;
 const pending=(current.result?.findings||[]).filter(f=>f.decision==='pending').length;
 const remaining=correctionCount();
 for(const [id,format] of [['docx','docx'],['sheet','sheet'],['json','json']]){
  const a=$(id);
  a.classList.toggle('disabled',!approved);
  if(approved)a.href='/api/tasks/'+current.id+'/export/'+format+'?revision='+current.revision;else a.removeAttribute('href');
 }
 $('send').disabled=!approved;
 $('save').hidden=!changes;
 $('save').disabled=!complete;
 $('preview-protocol').disabled=!complete||changes;
 $('approve').hidden=changes||approved;
 $('approve').disabled=!complete||pending>0||remaining>0;
 $('open-export').hidden=!approved;
 $('open-export').disabled=!approved;
 $('approvalstatus').textContent=approved?'Версия утверждена':changes?'Сохраните изменения для предпросмотра.':
  !complete?'Решения доступны после завершения проверки.':remaining?'Осталось сверить исправления · '+remaining:
  pending?'Выгрузка откроется после утверждения юристом.':'Для выгрузки подтвердите протокол.';
 $('review').classList.toggle('approved',approved);
}
function highlight(id){if($('clause-'+id)?.hidden){$('clause-filter').value='all';filterClauses();}document.querySelectorAll('.clause').forEach(p=>p.classList.toggle('selected',p.id==='clause-'+id));const n=$('clause-'+id);if(n){n.tabIndex=-1;n.focus({preventScroll:true});n.scrollIntoView({block:'center',behavior:reviewMotion()});}}
function editField(box,label,value,update,multiline=false){const wrap=el('label',label);const input=el(multiline?'textarea':'input');input.value=value;if(multiline)input.rows=3;input.oninput=()=>{update(input.value);markDirty(false);};wrap.append(input);box.append(wrap);return input;}
function paragraphName(text){const n=(text||'').match(/^\s*(?:(?:§|п(?:ункт)?\.?)\s*)?(\d+(?:\.\d+)*)(?:[.)]|\s+(?=\S))/i);return n?'§ '+n[1]:'Фрагмент';}
function refName(ref){const clause=taskDocs[ref.document_id]?.clauses.find(p=>p.id===ref.clause_id);return clause?sourceName(clause):'Фрагмент';}
function renderFinding(f){
 const box=el('article',undefined,'finding');
 box.dataset.finding=f.id;
 box.tabIndex=-1;
 const tag=el('span',f.category,'review-chip');
 tag.dataset.tone=tones[f.category];
 const focus=el('button','Перейти к '+refName(f.contract)+' ↗','source-link');
 focus.onclick=()=>highlight(f.contract.clause_id);
 const bar=el('div',undefined,'finding-top');
 const decisionText=el('span',undefined,'decision-text');
 bar.append(tag,decisionText,focus);
 const heading=el('h4',f.title.replace(/: отклонение$/i,''));
 box.append(bar,heading);
 const compare=el('div',undefined,'comparison');
 const contractQuote=el('div');
 contractQuote.append(el('small','В проекте договора'),el('blockquote',f.contract.quote));
 const norms=el('div');
 const internal=f.evidence.some(ref=>ref.document_id===current.request.contract_id);
 norms.append(el('small',internal?'Другой пункт договора':'Основание для сверки'));
 for(const ref of f.evidence){
  const d=taskDocs[ref.document_id];
  norms.append(el('blockquote',ref.quote));
  const source=el('button',(d?.name||'Основание')+' · '+refName(ref),'source-link');
  if(d?.role==='contract'){
   source.textContent='Перейти к '+refName(ref)+' ↗';
   source.onclick=()=>highlight(ref.clause_id);
   norms.append(source);
  }else if(d){source.onclick=()=>showSource(d,ref,source);norms.append(source);}
 }
 if(!f.evidence.length)norms.append(el('p','Пункт основания не указан'));
 compare.append(contractQuote,norms);
 const explain=el('p',f.explanation,'explain');
 const suggestion=el('div',undefined,'review-suggestion');
 const wording=el('p',f.suggestion);
 suggestion.append(el('strong','Предлагаемая формулировка'),wording);
 suggestion.hidden=!f.suggestion;
 box.append(compare,explain,suggestion);
 const decisions=el('div',undefined,'finding-decisions');
 for(const [value,label] of [['accepted','✓ Включить в протокол'],['rejected','✕ Отклонить']]){
  const button=el('button',label,'quiet');
  button.dataset.decisionChoice=value;
  button.disabled=current.status!=='completed';
  button.onclick=()=>{f.decision=f.decision===value?'pending':value;markDirty();};
  decisions.append(button);
 }
 box.append(decisions);
 const edit=el('details');edit.className='editing';edit.append(el('summary','Редактировать замечание'));box.append(edit);
 editField(edit,'Замечание',f.title,v=>{f.title=v;heading.textContent=v;});
 const cs=el('select');cs.setAttribute('aria-label','Пункт договора');const contract=taskDocs[current.request.contract_id];setOptions(cs,contract.clauses.map(p=>({id:p.id,name:paragraphName(p.text)+' — '+p.text.slice(0,85)})));cs.value=f.contract.clause_id;cs.onchange=()=>{const p=contract.clauses.find(c=>c.id===cs.value);f.contract={document_id:contract.id,clause_id:p.id,quote:p.text.slice(0,4000)};markDirty();renderFindings();};cs.disabled=internal;edit.append(cs);
 const cat=el('select');cat.setAttribute('aria-label','Категория замечания');for(const c of ['нарушение','на согласование','допустимо','нужны данные'])cat.append(el('option',c));cat.value=f.category;cat.onchange=()=>{f.category=cat.value;tag.textContent=f.category;tag.dataset.tone=tones[f.category];markDirty();};cat.disabled=internal;edit.append(cat);
 editField(edit,'Объяснение',f.explanation,v=>{f.explanation=v;explain.textContent=v;},true);editField(edit,'Предложение для протокола',f.suggestion,v=>{f.suggestion=v;wording.textContent=v;suggestion.hidden=!v;},true);
 const ds=el('select'),ps=el('select');ds.setAttribute('aria-label','Документ-основание');ps.setAttribute('aria-label','Пункт основания');setOptions(ds,Object.values(taskDocs).filter(d=>d.role!=='contract'));function clauses(){setOptions(ps,(taskDocs[ds.value]?.clauses||[]).map(p=>({id:p.id,name:paragraphName(p.text)+' — '+p.text.slice(0,100)})));}ds.onchange=clauses;clauses();const add=el('button','Заменить основания','quiet');add.onclick=()=>{const d=taskDocs[ds.value],p=d?.clauses.find(p=>p.id===ps.value);if(!p)return;f.evidence=[{document_id:d.id,clause_id:p.id,quote:p.text.slice(0,4000)}];markDirty();renderFindings();};if(!internal)edit.append(ds,ps,add);
 if(current.status!=='completed'){
  for(const field of edit.querySelectorAll('input,textarea,select,button'))field.disabled=true;
  edit.querySelector('summary').textContent='Редактирование после завершения проверки';
 }
 $('findings').append(box);
}
function renderFindings(){$('findings').replaceChildren();current.result.findings.forEach(renderFinding);updateDecisionBar();}
$('lawyer_note').oninput=()=>{if(current)markDirty(false);};
$('addfinding').onclick=()=>{const p=taskDocs[current.request.contract_id].clauses[0];current.result.findings.push({id:crypto.randomUUID(),title:'Замечание юриста',category:'нужны данные',explanation:'Требуется дополнительная проверка.',contract:{document_id:current.request.contract_id,clause_id:p.id,quote:p.text.slice(0,4000)},evidence:[],suggestion:'',decision:'pending'});markDirty();renderFindings();};
async function writeTask(action,body){
 const key=current.id;
 const section=$('review');
 section.inert=true;
 try{
  await post('/api/tasks/'+key+'/'+action,body);
  if(current.id===key){
   dirty=false;
   await openTask(key,true);
   await loadTasks();
  }
 }finally{section.inert=false;}
}
$('save').onclick=handle(async()=>{
 const protocol=readTemplate();
 if(protocol.heading.length<3){
  $('protocol-template').open=true;$('protocol-heading').focus();
  throw new Error('В заголовке протокола нужно не менее трёх символов.');
 }
 await writeTask('decisions',{revision:current.revision,findings:current.result.findings,
                              lawyer_note:$('lawyer_note').value,manual_checks:current.manual_checks,protocol,corrections:current.corrections});
 notify('Правки сохранены. Проверьте протокол перед утверждением.');
});
$('approve').onclick=handle(async()=>{
 if(dirty||matrixDrafts)throw new Error('Сначала сохраните правки и замечания из чек-листа');
 const count=current.result.findings.filter(f=>f.decision==='accepted').length;
 const warning=$('coverage-gap').hidden?'':'Требуют сверки пунктов — '+pendingChecks().length+', правил без вывода — '+current.coverage_summary.open_rules.length+'.\n';
 if(!confirm(warning+'Утвердить версию '+current.revision+'? В протоколе будет замечаний — '+count+'. Подтвердите, что вы ознакомились с ограничениями проверки.'))return;
 await writeTask('approve',{revision:current.revision});
 notify('Версия протокола подтверждена.');
});
$('send').onclick=async()=>{
 $('send').disabled=true;
 try{
  current.delivery=await post('/api/tasks/'+current.id+'/send-test',{revision:current.revision});
  const message='Сохранено в локальный тестовый ящик. Письмо поставщику не отправлялось.';
  $('sent-status').textContent=message;
  notify(message);await loadLogs();
 }catch(e){$('sent-status').textContent=e.message;}
 finally{$('send').disabled=!current.approved;}
};
$('cancel').onclick=handle(async()=>{
 const id=current.id;
 $('cancel').disabled=true;
 try{await post('/api/tasks/'+id+'/cancel');}finally{if(current?.id===id)await openTask(id,true);}
});
$('resume').onclick=handle(async()=>{await post('/api/tasks/'+current.id+'/resume');await openTask(current.id,true);});
async function loadLogs(){
 const id=current.id,seq=loadSequence;
 const stage=$('log-stage'),active=['queued','running'].includes(current.status);
 stage.hidden=!active&&!current.error;
 stage.textContent=active?(current.cancel_requested?'Запрошена остановка':(current.stage||'В очереди')+' · ответов модели '+current.steps):'';
 let logs;
 try{logs=await api('/api/tasks/'+id+'/logs');}
 catch{if(current?.id===id&&seq===loadSequence){
  stage.hidden=false;stage.textContent='Не удалось обновить журнал. '+(active?'Повторяем запрос…':'Откройте проверку заново.');
 }return;}
 if(current?.id!==id||seq!==loadSequence)return;
 $('count-logs').textContent=logs.length;
 const list=$('logs');
 const existing=list.querySelectorAll('.review-log');
 if(!existing.length||existing.length>logs.length||existing[existing.length-1]?.dataset.at!==logs[0]?.at)list.replaceChildren();
 if(!logs.length)$('logs').append(el('p','Шаги пока не записаны.'));
 const supplier=logs.findLast(step=>step.tool==='lookup_supplier'&&step.result?.status)?.result;
 const supplierLabels={mismatch:'расхождение в реквизитах',found:'найден в справочнике',missing:'запись не найдена',invalid:'не прошёл проверку',unresolved:'требуется уточнение'};
 $('supplier-status').textContent='ИНН '+(supplier?.inn||'')+' · '+(supplierLabels[supplier?.status]||'нет результата проверки');
 for(const [index,step] of logs.entries()){
  const card=el('details',undefined,'review-log');
  const header=el('summary');
  header.append(el('code',step.tool),el('span',(step.elapsed_ms??0)+' мс · '+(step.tokens??0)+' токенов'));
  const names={llm_start:'Запрос к модели',restart:'Перезапуск сервера',cancel_requested:'Запрошена остановка',repair_sources:'Исправление ссылок',compare_rules:'Повторная сверка выводов',retry_wait:'Пауза по запросу GigaChat',check_clauses:'Повторная сверка пунктов',review_coverage:'Полнота проверки',lawyer_save:'Правки юриста',human_approval:'Подтверждение юриста',test_delivery:'Запись в тестовый ящик',verified_sources:'Проверенные основания',search_template:'Поиск по форме',search_contract:'Поиск по договору',search_policy:'Поиск по положениям',search_specification:'Поиск по спецификации',check_numbers:'Сверка чисел',lookup_supplier:'Реквизиты поставщика',audit_conditions:'Проверка условий',retrieve_sources:'Подбор оснований',read_clause:'Чтение пункта',llm:'Ответ модели',finish_review:'Проверка вывода',validation_stop:'Проверка ссылок остановлена',llm_error:'Ошибка GigaChat',error:'Причина остановки',cancelled:'Остановлено',resume:'Возобновление',escalation:'Передано юристу',validate_findings:'Проверка цитат'};
  if(index===logs.length-1){
   const last=logs.findLast(l=>!['llm_start','error','restart','escalation','llm_error','cancelled','validation_stop'].includes(l.tool)&&!l.result?.error&&l.result?.valid!==false);
   const previous=last?'Последний успешный шаг — '+(names[last.tool]||last.tool)+'.':'Успешных шагов пока нет.';
   if(current.error)stage.textContent=(current.diagnostic?.stage||'Остановка')+'. '+previous+' '+current.error;
   else if(active)stage.textContent+=' · '+previous;
  }
  if(index<list.children.length)continue;
  card.dataset.at=step.at;
  const number=step.arguments?.step?' · шаг '+step.arguments.step:'';
  header.prepend(el('strong',(names[step.tool]||'Вызов инструмента')+number));
  if(step.tool==='llm_start'){
   header.lastChild.textContent=new Date(step.at).toLocaleTimeString('ru-RU');
   card.append(el('p',step.result.stage+' · '+step.arguments.model));
  }
  if(step.result?.tools?.length)card.append(el('p','Модель выбрала '+step.result.tools.join(', ')));
  card.prepend(header);
  if(['error','restart','llm_error','validation_stop','cancelled'].includes(step.tool)||step.result?.valid===false||step.result?.error){
   card.classList.add('log-notice');
   card.open=true;
   const details=step.result||{};
   card.append(el('p',details.reason||details.diagnosis||details.message||details.errors?.join(' ')||details.error));
   for(const issue of details.locations||[])card.append(el('p',issue.location+' · '+issue.name));
   if(details.action)card.append(el('p',details.action));
  }
  const raw=el('details',undefined,'log-data');
  raw.append(el('summary','Аргументы и результат'),el('pre',JSON.stringify({arguments:step.arguments,result:step.result},null,2)));
  card.append(el('small',new Date(step.at).toLocaleString('ru-RU')),raw);
  list.prepend(card);
 }
}
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
bootstrap().then(loadDocuments).then(()=>Promise.all([syncMode(),loadTasks()])).catch(e=>notify(e.message));

$("header-history").onclick=e=>{e.preventDefault();document.querySelector(".workspace-tabs [data-tab=history]").click();$("app-area").scrollIntoView({behavior:"smooth"});};

function updateDecisionBar() {
 const findings = current?.result?.findings || [];
 const pending = findings.filter(finding => finding.decision === 'pending').length;
 $('decision-count').textContent = 'Рассмотрено ' + (findings.length - pending) + ' из ' + findings.length;
 const filter = $('decision-filter').value;
 const category = $('category-filter').value;
 $('lawyer-progress').max=Math.max(findings.length,1);
 $('lawyer-progress').value=findings.length-pending;
 const byId = new Map(findings.map(finding => [finding.id, finding]));
 let visible = 0;
 for (const card of $('findings').children) {
  const finding = byId.get(card.dataset.finding);
  if (!finding) continue;
  card.dataset.decision = finding.decision;
  card.querySelector('.decision-text').textContent={pending:'',accepted:'В протоколе',rejected:'Отклонено'}[finding.decision];
  for(const button of card.querySelectorAll('[data-decision-choice]'))
   button.setAttribute('aria-pressed',String(button.dataset.decisionChoice===finding.decision));
  card.hidden = (filter !== 'all' && finding.decision !== filter)||(category !== 'all' && finding.category !== category);
  if (!card.hidden) visible++;
 }
 renderReviewOverview(findings);
 $('empty-findings').hidden = visible > 0 || current?.status !== 'completed';
 $('empty-findings').textContent = findings.length ? 'Для выбранного фильтра замечаний нет.' : 'По выполненным проверкам замечаний нет.';
 const mismatches = (current?.result?.rule_checks || []).filter(rule => rule.status === 'расхождение');
 const alertId = 'matrix-discrepancies';
 $(alertId)?.remove();
 if(mismatches.length){
  const alert = el('p', 'Расхождений в чек-листе: ' + mismatches.length + '. ', 'matrix-discrepancies');
  alert.id = alertId;
  const link = el('button', 'Открыть чек-лист проверки ↗', 'source-link');
  link.type = 'button';
  link.onclick = () => {
   $('rule-filter').value='расхождение';filterRules();
   showReviewTab('rules');
   $('tab-rules').focus();
   $('rule-checks').querySelector('[data-tone="red"]')?.scrollIntoView({block:'nearest',behavior:reviewMotion()});
  };
  alert.append(link);
  $('decision-filter').closest('.finding-filters').before(alert);
 }
}
$('category-filter').onchange = $('decision-filter').onchange = updateDecisionBar;
document.querySelectorAll('a[href="#app-area"]:not(#header-history)').forEach(link => {
 link.addEventListener('click', () => document.querySelector('[data-tab=workspace]').click());
});

async function syncMode() {
 const live = $('mode').value === 'gigachat';
 $('mode-notice').textContent=live?'В онлайн-режиме выбранные документы передаются GigaChat. Расходуются токены вашего аккаунта.':'Файлы остаются на этом компьютере. Смысловая проверка GigaChat отключена.';
 $('model').closest('label').hidden = !live;
 $('max_tokens').closest('label').hidden = !live;
 $('models').hidden = !live;
 if (live && !$('model').value) {
  try { setOptions($('model'), await api('/api/models')); }
  catch (error) { notify(error.message); }
 }
}
$('mode').onchange = syncMode;

$('manual').onclick = handle(async () => {
 await post('/api/tasks/'+current.id+'/manual',{revision:current.revision});
 await openTask(current.id,true);
});


function filterRules(){
 const filter=$('rule-filter').value;
 const rows=$('rule-checks').querySelectorAll('li[data-status]');
 let visible=0;
 for(const row of rows){
  row.hidden=filter==='open'?!['не проверено','недостаточно данных'].includes(row.dataset.status):filter!=='all'&&filter!==row.dataset.status;
  if(!row.hidden)visible++;
 }
 $('no-rules')?.remove();
 $('rule-count').textContent='Показано '+visible+' из '+rows.length;
 if(!visible){const none=el('li',rows.length?'Нет требований с таким статусом.':'Для этой проверки чек-лист не сформирован.');none.id='no-rules';$('rule-checks').append(none);}
}
$('rule-filter').onchange=filterRules;
function pendingChecks(){
 const state=current.coverage_summary;
 if(!state)return [];
 const source=current.request.mode==='gigachat'?state.unread:Object.keys(current.coverage).filter(
  key=>!current.coverage[key].heading&&!state.local.includes(key));
 const doubtful=Object.keys(current.coverage||{}).filter(key=>current.coverage[key].ocr_warning);
 return [...new Set([...doubtful,...source])].filter(key=>!current.manual_checks?.[key]);
}
function renderGaps(){
 const box=$('coverage-gap'), pending=pendingChecks();
 const open=current.coverage_summary?.open_rules.length||0;
 box.hidden=current.status!=='completed'||(!pending.length&&!open);
 box.replaceChildren();
 if(box.hidden)return;
 box.append(el('strong','Проверка неполная'));
 if(pending.length){
  const button=el('button','Сверить пункты · '+pending.length+' ↗','source-link');
  button.onclick=()=>{
   $('clause-filter').value='pending';filterClauses();highlight(pending[0]);
   const panel=$('clause-'+pending[0])?.querySelector('details');
   if(panel)panel.open=true;
  };
  box.append(button);
 }
 if(open){
  const button=el('button','Проверить вручную · '+open+' ↗','source-link');
  button.onclick=()=>{showReviewTab('rules');$('rule-filter').value='open';filterRules();$('rule-filter').focus();};
  box.append(button);
 }
}
function clauseAudit(row,clause){
 const info=current.coverage?.[clause.id],state=current.coverage_summary;
 if(!info||!state||info.heading)return;
 const key=clause.id;
 const panel=el('details',undefined,'clause-audit');
 const title=el('summary');
 const live=current.request.mode==='gigachat';
 const local=state.local.includes(key);
 const missing=info.ocr_warning||(live?state.unread.includes(key):!local);
 const update=()=>{
  const manual=current.manual_checks?.[key];
  title.textContent=manual?'Сверено юристом':missing?'Нужна ручная сверка':'Что проверено';
  panel.classList.toggle('needs-review',missing&&!manual);
 };
 update();panel.append(title);
 if(info.ocr_warning)panel.append(el('strong',info.ocr_warning));
 panel.append(el('p',local?'Есть локальный вывод по условию.':info.local?'Условие распознано без локального вывода.':'Локального вывода нет.'));
 const rules=current.result?.rule_checks||[];
 if(live)panel.append(el('p',state.unread.includes(key)?'Модель не подтвердила чтение.':'Модель отметила пункт изученным. Это не гарантирует соответствие.'));
 if(current.gap_notes?.[key])panel.append(el('p','Повторная сверка · '+current.gap_notes[key]));
 for(const check of info.checks||[]){
  const rule=rules.find(r=>r.id===check.id);
  if(rule)panel.append(el('p','Правила · '+check.status+' — '+rule.requirement));
 }
 for(const id of info.linked||[]){
  const ref={document_id:current.request.contract_id,clause_id:id};
  const link=el('button','Ссылка в договоре · '+refName(ref),'source-link linked-clause');
  link.type='button';link.onclick=()=>highlight(id);panel.append(link);
 }
 const refs=[...(info.rules||[]).map(id=>rules.find(r=>r.id===id)?.basis),
  ...(info.template||[]).map(id=>({document_id:current.request.template_id,clause_id:id}))];
 const seen=new Set();
 for(const ref of refs){
  const doc=taskDocs[ref?.document_id];
  if(!doc||seen.has(doc.id+'/'+ref.clause_id))continue;
  if(!seen.size)panel.append(el('p','Похожие фрагменты для сравнения'));
  seen.add(doc.id+'/'+ref.clause_id);
  const link=el('button',doc.name+' · '+refName(ref),'source-link');
  link.onclick=()=>showSource(doc,ref,link);panel.append(link);
 }
 const label=el('label','Итог ручной сверки · только для юриста');
 const input=el('textarea');
 input.rows=2;input.maxLength=500;input.value=current.manual_checks?.[key]||'';
 input.disabled=current.status!=='completed';
 input.placeholder='Запишите вывод или оставьте поле пустым';
 input.oninput=()=>{
  current.manual_checks??={};
  if(input.value.trim())current.manual_checks[key]=input.value.trim();
  else delete current.manual_checks[key];
  update();renderGaps();markDirty(false);
 };
 label.append(input);panel.append(label);row.append(panel);
}
function renderCoverage(){
 const state=current.coverage_summary;
 const live=current.request.mode==='gigachat';
 $('coverage').hidden=!state;
 $('clause-filter').querySelector('[value=unread]').disabled=!live||!state;
 for(const key of ['pending','manual'])$('clause-filter').querySelector('[value='+key+']').disabled=!state;
 renderGaps();
 if(!state)return;
 const {total,headings,local,unread}=state;
 $('coverage-title').textContent='Локальный вывод · '+local.length+'/'+total+(live?' · модель отметила '+(total-unread.length)+'/'+total:'');
 const box=$('coverage-info');
 box.replaceChildren(el('p','Пунктов с условиями — '+total+'. Заголовков вне подсчёта — '+headings+'.'));
 box.append(el('p','Откройте подробности под пунктом для сверки оснований. Локальный вывод касается отдельных условий.'));
 if(live)box.append(el('p','Без отметки модели — '+unread.length+'. Ручная сверка не меняет этот показатель.'));
 else box.append(el('p','Проверка по правилам прошла без вызова модели.'));
 if((current.request.additional_policy_ids||[]).length)
  box.append(el('p','Положения сверены отдельно. Приоритет редакций определяет юрист.'));
}
function filterClauses(){
 const value=$('clause-filter').value;
 const pending=new Set(pendingChecks()),state=current.coverage_summary;
 const area=$('contracttext');
 let visible=0;
 for(const row of area.querySelectorAll('.clause')){
  const id=row.dataset.id;
  row.hidden=value==='issues'&&row.dataset.issue!=='true'||value==='pending'&&!pending.has(id)||
   value==='manual'&&(current.coverage?.[id]?.heading||state?.local.includes(id))||value==='unread'&&!state?.unread.includes(id);
  if(!row.hidden)visible++;
 }
 $('no-clauses')?.remove();
 if(!visible){const none=el('p','Подходящих пунктов нет.');none.id='no-clauses';area.append(none);}
}
$('clause-filter').onchange=()=>{filterClauses();$('contracttext').scrollTop=0;};
$('show-contract').onclick=()=>{$('clause-filter').focus();$('clause-filter').scrollIntoView({block:'center',behavior:reviewMotion()});};
$('back-findings').onclick=()=>{showReviewTab('findings');$('tab-findings').focus();$('tab-findings').scrollIntoView({block:'start',behavior:reviewMotion()});};

function correctionCount(){
 const items=Object.values(current.corrections||{});
 const pending=items.filter(s=>s==='pending').length;
 $('version-title').textContent='Исправления поставщика · сверено '+(items.length-pending)+' из '+items.length;
 return pending;
}
function renderVersion(){
 const previous=current.baseline;
 const panel=$('version-check'),area=$('version-content');
 panel.hidden=!previous;area.replaceChildren();
 if(!previous)return;
 correctionCount();
 area.append(el('strong',previous.name+' · версия '+previous.revision),
  el('p','Похожие фрагменты подобраны по тексту. Подтвердите результат сверки каждого изменения.'));
 if(previous.sources_changed)area.append(el('p','Комплект оснований изменился. Учитывайте новые правила и приложения.','basis-warning'));
 for(const item of previous.items){
  const block=el('section',undefined,'revision-item');
  block.append(el('h4',item.title));
  for(const part of item.parts){
   const grid=el('div',undefined,'comparison'),before=el('div'),after=el('div');
   before.append(el('small','Прежний текст'),el('blockquote',part.old.quote));
   after.append(el('small',part.state));
   if(part.current){
    const link=el('button','Перейти к '+paragraphName(part.current.quote)+' ↗','source-link');
    link.onclick=()=>highlight(part.current.clause_id);
    after.append(el('blockquote',part.current.quote),link);
   }
   grid.append(before,after);block.append(grid);
  }
  if(item.suggestion)block.append(el('p','Предлагали · '+item.suggestion));
  const select=el('select');
  select.setAttribute('aria-label','Проверить исправление · '+item.title);
  setOptions(select,[{id:'pending',name:'Требуется сверка'},{id:'fixed',name:'Исправлено'},{id:'open',name:'Замечание осталось'}]);
  select.disabled=current.status!=='completed';
  select.value=current.corrections[item.id];
  select.onchange=()=>{current.corrections[item.id]=select.value;markDirty();};
  block.append(select);area.append(block);
 }
}
function loadTemplate(){
 const template=current.protocol||{};
 $('protocol-heading').value=template.heading||'Протокол разногласий';
 $('protocol-reference').value=template.reference||'';
 $('protocol-introduction').value=template.introduction||'';
 $('protocol-signatures').checked=template.signatures!==false;
 for(const node of $('protocol-template').querySelectorAll('input,textarea')){
  node.disabled=current.status!=='completed';node.oninput=markDirty;
 }
}
function readTemplate(){
 return {heading:$('protocol-heading').value.trim(),reference:$('protocol-reference').value.trim(),
         introduction:$('protocol-introduction').value.trim(),signatures:$('protocol-signatures').checked};
}
$('preview-protocol').onclick=handle(async()=>{
 const task=current;
 const data=await api('/api/tasks/'+task.id+'/preview?revision='+task.revision);
 if(task!==current||dirty)return;
 $('preview-status').textContent=(data.approved?'Утверждено':'Черновик')+' · версия '+data.revision+
  (data.pending?' · без решения '+data.pending:'');
 const paper=$('protocol-paper');
 paper.replaceChildren(el('h2',data.heading),el('p',data.reference));
 if(data.introduction)paper.append(el('p',data.introduction));
 for(const [index,row] of data.rows.entries()){
  const block=el('section');
  block.append(el('h3',(index+1)+'. '+row.title),el('strong',row.section+' в проекте'),el('p',row.original),
   el('strong','Предложение'),el('p',row.proposed));
  paper.append(block);
 }
 if(!data.rows.length)paper.append(el('p','Согласованных замечаний для включения в протокол нет.'));
 if(data.signatures)paper.append(el('p','Покупатель ______________     Поставщик ______________','signatures'));
 $('protocol-preview').showModal();paper.scrollTop=0;
});
$('open-export').onclick=()=>{
 $('export-title').textContent='Утверждена версия '+current.revision;
 $('sent-status').textContent=current.delivery?'Эта версия уже в локальном тестовом ящике.':'Копия сохранится локально. Письмо поставщику не отправляется.';
 $('export-dialog').showModal();
};
