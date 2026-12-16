'use strict';
const $=id=>document.getElementById(id);
const state={token:'',mode:'text',upload:null,sheet:null,column:'',header:null,ready:false,busy:false,preparing:false,results:[],job:null,page:0};
const statuses={low_confidence:'Нужна проверка',not_found:'Не найдено',ok:'Подтверждено'};
const reasons={unknown_family:'Не удалось определить вид трубы.',size_missing:'Не найден размер (например, 108х6).',invalid_size:'Некорректный размер.',ambiguous_size:'Несколько размеров в описании.',multiple_sizes:'Несколько размеров в описании.',negative_size:'Отрицательный размер.',no_candidates:'Нет кандидатов с тем же размером.',empty_or_nontext_input:'Пустое или нетекстовое значение.',formula_input:'Вместо наименования записана формула.',excel_cell_error:'Ячейка содержит ошибку Excel.',nontext_input:'Нетекстовое значение.',row_processing_error:'Строку не удалось обработать.'};
function el(tag,text,className){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(className)n.className=className;return n;}
function err(m){$('error').textContent=m||'';$('error').hidden=!m;}
function status(t){$('progress').textContent=t;$('progress').hidden=!t;}
function controls(){const blocked=state.busy||state.preparing||!state.token;$('run').disabled=blocked||(state.mode==='file'?!state.ready:!$('request').value.trim());for(const id of ['text-tab','file-tab','file','sheet','column','header-row','request','example'])$(id).disabled=blocked;$('run').textContent=state.busy?'Идёт подбор…':'Найти замены';}
async function api(path,data,raw=false){const r=await fetch(path,{method:data===undefined?'GET':'POST',headers:{'X-Pipe-Token':state.token,...(data===undefined?{}:{'Content-Type':raw?'application/octet-stream':'application/json'})},body:data===undefined?undefined:raw?data:JSON.stringify(data)});if(!r.ok){let m='Не удалось выполнить запрос.';try{m=(await r.json()).error||m;}catch{}throw new Error(m);}return r.json();}
function settings(){return {upload:state.upload,sheet:state.sheet,column:state.column,header_row:state.header};}
function setMode(mode){state.mode=mode;for(const n of ['text','file']){$(`${n}-panel`).hidden=n!==mode;$(`${n}-tab`).classList.toggle('active',n===mode);$(`${n}-tab`).setAttribute('aria-selected',String(n===mode));}err('');controls();}
async function loadInspection(change={}){
  state.ready=false;state.preparing=true;$('preview').hidden=true;controls();err('');status('Читаю файл…');
  try{
    const info=await api('/api/inspect',{upload:state.upload,...change});
    state.sheet=info.sheet;state.header=info.sheets.length?info.header_row:null;state.column=info.column;
    $('file-settings').hidden=false;$('xlsx-settings').hidden=!info.sheets.length;
    $('sheet').replaceChildren(...info.sheets.map(name=>{const o=el('option',name);o.value=name;return o;}));
    $('sheet').value=info.requires_sheet_selection?'':info.sheet;
    if(info.requires_sheet_selection){const o=el('option','Выберите лист');o.value='';o.disabled=true;$('sheet').prepend(o);$('sheet').value='';}
    $('header-row').value=info.header_row;
    const ph=el('option','Выберите столбец');ph.value='';
    $('column').replaceChildren(ph,...info.columns.map(c=>{const o=el('option',c.name+(c.duplicate?' — повторяется':''));o.value=c.name;o.disabled=c.duplicate;return o;}));
    $('column').value=info.column;
    $('file-note').textContent=info.requires_sheet_selection?'Выберите нужный лист.':info.column?'':'Выберите столбец с наименованием.';
    if(info.requires_sheet_selection){state.sheet=null;status('');}
    else if(info.column){await loadPreview();}
    else status('');
  }catch(e){err(e.message);status('');}
  finally{state.preparing=false;controls();}
}
async function loadPreview(){
  state.ready=false;state.preparing=true;controls();$('preview').hidden=true;
  try{if(!$('xlsx-settings').hidden&&!state.sheet)throw new Error('Сначала выберите лист.');const d=await api('/api/preview',settings());$('preview-count').textContent=`позиций: ${d.positions}`;$('preview-rows').replaceChildren(...d.rows.map(r=>{const row=el('tr');row.append(el('td',r.row),el('td',r.text||'Пустое значение'));return row;}));$('preview').hidden=false;state.ready=true;status('');}
  catch(e){err(e.message);status('');}
  finally{state.preparing=false;controls();}
}
$('text-tab').addEventListener('click',()=>setMode('text'));$('file-tab').addEventListener('click',()=>setMode('file'));
$('request').addEventListener('input',controls);
$('example').addEventListener('click',()=>{$('request').value='Труба электросварная группа 4 114х6 К52 ТТТ-01.02.04-01';$('request').focus();controls();});
$('file').addEventListener('change',async()=>{const file=$('file').files[0];state.ready=false;state.upload=null;$('file-settings').hidden=true;$('preview').hidden=true;err('');controls();if(!file)return;if(file.size>20*1024*1024||file.size===0){err('Выберите непустой CSV или XLSX до 20 МБ.');return;}state.preparing=true;controls();status('Загружаю файл…');$('filename').textContent=file.name;$('filename').hidden=false;try{const d=await api('/api/upload?name='+encodeURIComponent(file.name),file,true);state.upload=d.upload;await loadInspection();}catch(e){err(e.message);status('');}finally{state.preparing=false;controls();}});
$('sheet').addEventListener('change',()=>loadInspection({sheet:$('sheet').value}));
$('header-row').addEventListener('change',()=>{if(!state.sheet){err('Сначала выберите лист.');return;}loadInspection({sheet:state.sheet,header_row:$('header-row').value});});
$('column').addEventListener('change',()=>{state.column=$('column').value;err('');if(state.column)loadPreview();else{state.ready=false;$('preview').hidden=true;controls();}});
function renderTable(){
  const pages=Math.max(1,Math.ceil(state.results.length/20));state.page=Math.min(state.page,pages-1);const start=state.page*20;
  const rows=state.results.slice(start,start+20).map(r=>{
    const row=el('tr');
    const st=el('td');st.append(el('span',statuses[r.status]||r.status,'badge '+r.status));
    const cand=el('td');
    if(r.candidates.length){const ol=el('ol');r.candidates.slice(0,3).forEach(c=>ol.append(el('li',c.text)));cand.append(ol);}
    else cand.append(el('span',reasons[r.reason]||'Кандидатов нет.','reason'));
    row.append(el('td',r.row),el('td',r.request||'Пустое значение'),st,cand);return row;
  });
  if(!rows.length){const row=el('tr');const c=el('td','Позиций нет.');c.colSpan=4;row.append(c);rows.push(row);}
  $('result-rows').replaceChildren(...rows);
  $('page-info').textContent=state.results.length?`${start+1}–${Math.min(start+20,state.results.length)} из ${state.results.length}`:'';
  $('previous').disabled=state.page===0;$('next').disabled=state.page>=pages-1;
}
async function run(){
  state.busy=true;state.results=[];state.job=null;controls();err('');$('results').hidden=true;status('Подбираю замены…');const start=Date.now();
  try{
    const payload=state.mode==='text'?{mode:'text',text:$('request').value}:{mode:'file',...settings()};
    const d=await api('/api/run',payload);state.job=d.job;
    let result;for(;;){await new Promise(r=>setTimeout(r,600));result=await api('/api/jobs/'+state.job);if(result.state!=='running')break;status(`Обработка… ${Math.floor((Date.now()-start)/1000)} с`);}
    if(result.state!=='done')throw new Error(result.error||'Не удалось обработать заявку.');
    state.results=result.results;state.page=0;$('results').hidden=false;renderTable();status('');
  }catch(e){err(e.message);status('');}
  finally{state.busy=false;controls();}
}
$('run').addEventListener('click',run);
$('previous').addEventListener('click',()=>{state.page--;renderTable();});$('next').addEventListener('click',()=>{state.page++;renderTable();});
document.querySelectorAll('[data-download]').forEach(button=>button.addEventListener('click',async()=>{button.disabled=true;err('');try{const name=button.dataset.download;const r=await fetch(`/api/jobs/${state.job}/${name}`,{headers:{'X-Pipe-Token':state.token}});if(!r.ok){const d=await r.json();throw new Error(d.error||'Не удалось скачать файл.');}const url=URL.createObjectURL(await r.blob());const link=el('a');link.href=url;link.download={'results.xlsx':'Результаты подбора.xlsx','results.csv':'Результаты подбора.csv'}[name]||name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);}catch(e){err(e.message);}finally{button.disabled=false;}}));
api('/api/session').then(d=>{state.token=d.token;status('');controls();}).catch(e=>{err(e.message);status('Сервис недоступен. Обновите страницу после запуска.');});
