(() => {
  'use strict';
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const notice=$('#notice');
  window.panelNotice=(message,error=false) => {
    notice.textContent=message; notice.hidden=false; notice.classList.toggle('error',error);
    notice.scrollIntoView({block:'nearest'});
  };
  const post=async (url,body=new FormData()) => {
    const response=await fetch(url,{method:'POST',body,headers:{'X-CSRFToken':$('meta[name="csrf-token"]').content}});
    let data;
    try { data=await response.json(); } catch { throw new Error('Request failed. Reload and try again.'); }
    if (!response.ok || !data.ok) throw new Error(data.error || 'Request failed.');
    return data;
  };
  const navigate=values => {
    const url=new URL(location.href);
    for (const [k,v] of Object.entries(values)) { if (v) url.searchParams.set(k,v); else url.searchParams.delete(k); }
    location.assign(url);
  };
  const submit=async (event,work) => {
    event.preventDefault(); const form=event.currentTarget, button=form.querySelector('[type="submit"]');
    if (button.disabled) return;
    button.disabled=true;
    try { await work(form); } catch (e) { window.panelNotice(e.message,true); }
    finally { button.disabled=false; }
  };
  document.querySelectorAll('.reference-choice').forEach(f=>f.addEventListener('submit',e=>submit(e,async form=>{
    await post(form.action,new FormData(form)); location.reload();
  })));
  $('#project-form')?.addEventListener('submit',e => submit(e,async f => {
    const result=await post(f.action,new FormData(f)); navigate({vertical:'',filter:'',project:result.id});
  }));
  $('#vertical-form')?.addEventListener('submit',e => submit(e,async f => {
    const result=await post(f.action,new FormData(f)); navigate({vertical:result.id,filter:f.elements.project.value});
  }));
  $('#archive')?.addEventListener('click',async e => {
    const id=$('#active-project').value;
    if (!id || !confirm('Archive this project? Its references and history will be preserved.')) return;
    const button=e.currentTarget; button.disabled=true;
    try { await post('/projects/'+id+'/archive/'); navigate({vertical:'',project:''}); }
    catch (err) { window.panelNotice(err.message,true); button.disabled=false; }
  });
  $('#history-filter')?.addEventListener('change',e => navigate({filter:e.target.value}));
  $('#vertical-select')?.addEventListener('change',e => navigate({vertical:e.target.value}));
  $('#active-project')?.addEventListener('change',e => { if (e.target.value) $('#vertical-form').elements.project.value=e.target.value; });
  const prep=$('#prepare-form');
  prep?.addEventListener('submit',e => submit(e,async f => {
    if (!f.elements.image.files.length || !f.elements.crop.value) throw new Error('Choose an image and select its crop.');
    await post(f.action,new FormData(f)); location.reload();
  }));
  document.addEventListener('click',async e => {
    const replace=e.target.closest('[data-replace]'), remove=e.target.closest('[data-remove]');
    if (replace && prep) {
      prep.elements.replace.value=replace.dataset.replace; prep.elements.device_name.value=replace.dataset.name;
      prep.elements.submission_key.value=crypto.randomUUID(); $('#cancel-replace').hidden=false;
      prep.scrollIntoView({block:'center'}); $('#image-input').click();
    }
    if (remove && confirm('Remove this prepared image?')) {
      remove.disabled=true;
      try { await post(remove.dataset.remove); location.reload(); }
      catch (err) { window.panelNotice(err.message,true); remove.disabled=false; }
    }
    const open=e.target.closest('[data-open]');
    if (open) {
      const detail=open.closest('.vertical-row').querySelector('.detail');
      if (!detail.hidden) { detail.hidden=true; open.textContent='Open'; open.setAttribute('aria-expanded','false'); return; }
      open.disabled=true;
      try {
        const response=await fetch(open.dataset.open);
        if (!response.ok) throw new Error('Could not load vertical.');
        detail.innerHTML=await response.text(); detail.hidden=false; open.textContent='Close'; open.setAttribute('aria-expanded','true');
      } catch (err) { window.panelNotice(err.message,true); }
      finally { open.disabled=false; }
    }
  });
  $('#cancel-replace')?.addEventListener('click',() => {
    prep.elements.replace.value=''; prep.elements.device_name.value=''; prep.elements.submission_key.value=crypto.randomUUID();
    window.PanelSightCrop?.clear();
    $('#cancel-replace').hidden=true;
  });
  $('#generate-form')?.addEventListener('submit',e => submit(e,async f => {
    await post(f.action,new FormData(f)); location.reload();
  }));
  document.addEventListener('submit',e => {
    if (e.target.matches('.retry-form')) submit(e,async f => { await post(f.action,new FormData(f)); location.reload(); });
  });
  let polling=false;
  setInterval(async () => {
    if (polling) return; polling=true;
    try {
      for (const el of $$('[data-job]')) {
        if (!['Queued','Processing'].includes(el.textContent.trim())) continue;
        const r=await fetch(el.dataset.job); if (!r.ok) continue;
        const data=await r.json();
        if (!['queued','processing'].includes(data.state)) {
          el.textContent=({completed:'Completed',failed:'Failed',partial:'Partially failed'})[data.state] || data.state;
          const row=el.closest('.vertical-row'), button=row.querySelector('[data-open]');
          if (!row.querySelector('.detail').hidden) {
            const response=await fetch(button.dataset.open);
            if (response.ok) row.querySelector('.detail').innerHTML=await response.text();
          }
        }
      }
    } catch { /* Poll again on the next interval. */ } finally { polling=false; }
  },3000);
})();
