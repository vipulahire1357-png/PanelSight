(() => {
  'use strict';
  const $=s=>document.querySelector(s);
  const ui=window.PanelSightInteraction;
  $('#inspection-vertical')?.addEventListener('change',e=>{
    const u=new URL(location.href);
    if (e.target.value) u.searchParams.set('vertical',e.target.value); else u.searchParams.delete('vertical');
    if (!ui.go(u)) e.target.value=new URL(location.href).searchParams.get('vertical') || '';
  });
  function submit(form,message) {
    form.addEventListener('submit',e=>{
      e.preventDefault();
      if (form.id==='inspection-prepare' && (!form.elements.image.files.length || !form.elements.crop.value)) {
        ui.notice('Choose an image and crop.',true); return;
      }
      const body=e.submitter ? new FormData(form,e.submitter) : new FormData(form);
      ui.run(form,async()=>{await ui.request(form.action,body); ui.go(null,message,form);});
    });
  }
  if ($('#inspection-prepare')) submit($('#inspection-prepare'),'Inspection image prepared.');
  if ($('#inspect-form')) submit($('#inspect-form'),'Inspection submitted.');
  document.addEventListener('click',async e=>{
    const rep=e.target.closest('[data-replace]'), rem=e.target.closest('[data-remove]');
    const prep=$('#inspection-prepare');
    if (rep && prep) {
      if (prep.elements.image.files.length && !confirm('Replace the currently selected draft image?')) return;
      window.PanelSightCrop?.clear();
      prep.elements.replace.value=rep.dataset.replace; prep.elements.reference.value=rep.dataset.reference;
      prep.elements.submission_key.value=window.PanelSightNewId(); ui.mark(prep);
      $('#cancel-replace').hidden=false; $('#image-input').click();
    }
    if (rem && !rem.disabled && confirm('Remove this prepared image?') && ui.canLeave()) {
      rem.disabled=true;
      try { await ui.request(rem.dataset.remove); ui.go(null,'Prepared image removed.'); }
      catch (err) { ui.notice(err.message,true); rem.disabled=false; }
    }
  });
  $('#cancel-replace')?.addEventListener('click',()=>{
    const prep=$('#inspection-prepare');
    prep.elements.replace.value=''; prep.elements.submission_key.value=window.PanelSightNewId();
    $('#cancel-replace').hidden=true; window.PanelSightCrop?.clear();
  });
  document.querySelectorAll('.retry-inspection').forEach(form=>submit(form,'Retry submitted.'));
  const f=$('#result-filter'), map=$('#result-data');
  if (f && map) {
    const records=JSON.parse(map.textContent), project=$('#result-project'), panel=$('#result-panel'), vertical=$('#result-vertical');
    const fill=(el,values,label)=>{
      el.replaceChildren(new Option(label,''));
      [...new Set(values)].sort().forEach(v=>el.add(new Option(v,v)));
    };
    project.addEventListener('change',()=>{
      fill(panel,records.filter(r=>!project.value || r.project===project.value).map(r=>r.panel),'All panels');
      fill(vertical,records.filter(r=>!project.value || r.project===project.value).map(r=>r.vertical),'All verticals');
      if (!project.value) fill(panel,records.map(r=>r.panel),'All panels');
    });
    panel.addEventListener('change',()=>fill(vertical,records.filter(r=>(!project.value || r.project===project.value)
      && (!panel.value || r.panel===panel.value)).map(r=>r.vertical),'All verticals'));
    // Preserve the server-selected values while making all submitted choices available.
    const pv=panel.value,vv=vertical.value;
    fill(panel,records.filter(r=>!project.value || r.project===project.value).map(r=>r.panel),'All panels'); panel.value=pv;
    fill(vertical,records.filter(r=>(!project.value || r.project===project.value) && (!pv || r.panel===pv)).map(r=>r.vertical),'All verticals'); vertical.value=vv;
  }
  ui.poll('[data-inspection-status]',(el,data)=>{
    if (['queued','processing'].includes(data.state)) return;
    const state=({completed:'Completed',incomplete:'Incomplete',failed:'Processing failed'})[data.state] || data.state;
    const verdict=({MATCH:'Match',DEFECT:'Defect'})[data.verdict] || 'Not evaluated';
    el.textContent=state+' · '+verdict+' · Open to review updated results';
    el.removeAttribute('data-inspection-status');
  });
})();
