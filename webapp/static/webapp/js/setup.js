(() => {
  'use strict';
  const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
  const ui=window.PanelSightInteraction;
  const navigate=(values, message, form)=>{
    const url=new URL(location.href);
    for (const [k,v] of Object.entries(values)) {
      if (v) url.searchParams.set(k,v); else url.searchParams.delete(k);
    }
    return ui.go(url,message,form);
  };
  const submit=(form,success)=>{
    form?.addEventListener('submit',e=>{
      e.preventDefault();
      if (form.id==='prepare-form' && (!form.elements.image.files.length || !form.elements.crop.value)) {
        ui.notice('Choose an image and select its crop.',true); return;
      }
      const body=e.submitter ? new FormData(form,e.submitter) : new FormData(form);
      const action=e.submitter?.hasAttribute('formaction')?e.submitter.formAction:form.action;
      const method=(form.method||'post').toUpperCase();
      ui.run(form,async()=>success(await ui.request(action,body,method),form),e.submitter || form.querySelector('[type=submit]'));
    });
  };
  submit($('#project-form'),(r,f)=>navigate({vertical:'',filter:'',project:r.id},'Project created.',f));
  submit($('#vertical-form'),(r,f)=>navigate({vertical:r.id,filter:f.elements.project.value},'Vertical created.',f));
  $$('.reference-choice').forEach(f=>submit(f,(_,form)=>ui.go(null,'Reference set updated.',form)));
  submit($('#prepare-form'),(_,f)=>ui.go(null,'Reference image prepared.',f));
  submit($('#generate-form'),(_,f)=>ui.go(null,'Reference generation submitted.',f));
  document.addEventListener('submit',e=>{
    if (!e.target.matches('.retry-form')) return;
    e.preventDefault();
    const form=e.target, body=e.submitter ? new FormData(form,e.submitter) : new FormData(form);
    ui.run(form,async()=>{
      await ui.request(form.action,body); ui.go(null,'Reference retry submitted.',form);
    });
  });
  $('#archive')?.addEventListener('click',async e=>{
    const id=$('#active-project').value, button=e.currentTarget;
    if (!id || button.disabled || !confirm('Archive this project? Its references and history will be preserved.') || !ui.canLeave()) return;
    button.disabled=true; const label=button.textContent; button.textContent='Working…';
    try { await ui.request('/projects/'+id+'/archive/'); navigate({vertical:'',project:''},'Project archived.'); }
    catch (err) { ui.notice(err.message,true); }
    finally { button.disabled=false; button.textContent=label; }
  });
  $('#history-filter')?.addEventListener('change',e=>{
    if (navigate({filter:e.target.value})===false) e.target.value=new URL(location.href).searchParams.get('filter') || '';
  });
  $('#vertical-select')?.addEventListener('change',e=>{
    if (navigate({vertical:e.target.value})===false) e.target.value=new URL(location.href).searchParams.get('vertical') || '';
  });
  $('#active-project')?.addEventListener('change',e=>{
    if (e.target.value && $('#vertical-form')) {
      $('#vertical-form').elements.project.value=e.target.value; ui.mark($('#vertical-form'));
    }
  });
  const prep=$('#prepare-form');
  document.addEventListener('click',async e=>{
    const replace=e.target.closest('[data-replace]'), remove=e.target.closest('[data-remove]');
    if (replace && prep) {
      if (prep.elements.image.files.length && !confirm('Replace the currently selected draft image?')) return;
      window.PanelSightCrop?.clear();
      prep.elements.replace.value=replace.dataset.replace; prep.elements.device_name.value=replace.dataset.name;
      prep.elements.submission_key.value=window.PanelSightNewId(); ui.mark(prep);
      $('#cancel-replace').hidden=false; prep.scrollIntoView({block:'nearest'}); $('#image-input').click();
    }
    if (remove && !remove.disabled && confirm('Remove this prepared image?') && ui.canLeave()) {
      remove.disabled=true;
      try { await ui.request(remove.dataset.remove); ui.go(null,'Prepared image removed.'); }
      catch (err) { ui.notice(err.message,true); remove.disabled=false; }
    }
    const open=e.target.closest('[data-open]');
    if (open && !open.disabled) {
      const detail=open.closest('.vertical-row').querySelector('.detail');
      if (!detail.hidden) { detail.hidden=true; open.textContent='Open'; open.setAttribute('aria-expanded','false'); return; }
      open.disabled=true;
      try {
        const r=await fetch(open.dataset.open);
        if (!r.ok) throw Error();
        detail.innerHTML=await r.text(); detail.hidden=false; open.textContent='Close'; open.setAttribute('aria-expanded','true');
      } catch { ui.notice('Could not load this vertical. Check the connection and try again.',true); }
      finally { open.disabled=false; }
    }
  });
  $('#cancel-replace')?.addEventListener('click',()=>{
    prep.elements.replace.value=''; prep.elements.device_name.value=''; prep.elements.submission_key.value=window.PanelSightNewId();
    window.PanelSightCrop?.clear(); $('#cancel-replace').hidden=true;
  });
  ui.poll('[data-job]',(el,data)=>{
    if (!['Queued','Processing'].includes(el.textContent.trim())) return;
    if (['queued','processing'].includes(data.state)) return;
    el.textContent=({completed:'Completed',failed:'Failed',partial:'Partially failed'})[data.state] || data.state;
    el.removeAttribute('data-job');
    const detail=el.closest('.vertical-row')?.querySelector('.detail');
    if (detail && !detail.hidden) {
      const note=document.createElement('p'); note.className='muted';
      note.textContent='Status updated. Close and reopen this vertical to refresh its details.';
      detail.prepend(note);
    }
  });
})();
