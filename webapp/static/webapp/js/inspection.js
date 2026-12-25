(() => {
  'use strict';
  const $=s=>document.querySelector(s);
  const notice=(message,error=false)=>{
    const n=$('#notice'); n.textContent=message; n.hidden=false; n.classList.toggle('error',error);
  };
  window.panelNotice=notice;
  const post=async (url,body=new FormData())=>{
    const r=await fetch(url,{method:'POST',body,headers:{'X-CSRFToken':$('meta[name="csrf-token"]').content}});
    let data; try { data=await r.json(); } catch { throw new Error('Request failed. Reload and try again.'); }
    if (!r.ok || !data.ok) throw new Error(data.error || 'Request failed.');
    return data;
  };
  $('#inspection-vertical')?.addEventListener('change',e=>{
    const u=new URL(location.href);
    if (e.target.value) u.searchParams.set('vertical',e.target.value); else u.searchParams.delete('vertical');
    location.assign(u);
  });
  const prep=$('#inspection-prepare');
  const handle=async(e,fn)=>{
    e.preventDefault(); const b=e.currentTarget.querySelector('[type=submit]');
    if (b.disabled) return; b.disabled=true;
    try { await fn(e.currentTarget); } catch(err) { notice(err.message,true); b.disabled=false; }
  };
  prep?.addEventListener('submit',e=>handle(e,async f=>{
    if (!f.elements.image.files.length || !f.elements.crop.value) throw new Error('Choose an image and crop.');
    await post(f.action,new FormData(f)); location.reload();
  }));
  $('#inspect-form')?.addEventListener('submit',e=>handle(e,async f=>{
    await post(f.action,new FormData(f)); location.reload();
  }));
  $('#cancel-replace')?.addEventListener('click',()=>{
    prep.elements.replace.value=''; prep.elements.submission_key.value=window.PanelSightNewId();
    $('#cancel-replace').hidden=true; window.PanelSightCrop?.clear();
  });
  document.addEventListener('click',async e=>{
    const rep=e.target.closest('[data-replace]'), rem=e.target.closest('[data-remove]');
    if (rep && prep) {
      prep.elements.replace.value=rep.dataset.replace; prep.elements.reference.value=rep.dataset.reference;
      prep.elements.submission_key.value=window.PanelSightNewId(); $('#cancel-replace').hidden=false; $('#image-input').click();
    }
    if (rem && confirm('Remove this prepared image?')) {
      rem.disabled=true; try { await post(rem.dataset.remove); location.reload(); }
      catch(err) { notice(err.message,true); rem.disabled=false; }
    }
    const button=e.target.closest('.observation');
    if (button) {
      const tr=button.closest('tr'), view=button.closest('[data-comparison]');
      const row=JSON.parse(tr.querySelector('script').textContent);
      view.querySelectorAll('.selected').forEach(x=>x.classList.remove('selected')); tr.classList.add('selected');
      for (const side of ['expected','observed']) draw(view.querySelector('[data-side='+side+']'),[row[side+'_box']],true);
    }
  });
  function draw(surface,boxes,selected=false) {
    const layer=surface.querySelector('.marks'), img=surface.querySelector('img');
    layer.replaceChildren();
    if (!img.naturalWidth) return;
    for (const box of boxes) {
      if (!box || box.length!==4) continue;
      const mark=document.createElement('span'); mark.className='evidence-mark'+(selected?' chosen':'');
      const [x,y,r,b]=box;
      Object.assign(mark.style,{left:100*x/img.naturalWidth+'%',top:100*y/img.naturalHeight+'%',
        width:100*(r-x)/img.naturalWidth+'%',height:100*(b-y)/img.naturalHeight+'%'});
      layer.append(mark);
    }
  }
  document.querySelectorAll('[data-comparison]').forEach(view=>{
    const boxes={expected:[],observed:[]};
    view.querySelectorAll('tr.defect script').forEach(s=>{
      const row=JSON.parse(s.textContent);
      for (const side of ['expected','observed']) if (row[side+'_box']) boxes[side].push(row[side+'_box']);
    });
    for (const side of ['expected','observed']) {
      const surface=view.querySelector('[data-side='+side+']'), img=surface.querySelector('img');
      const paint=()=>draw(surface,boxes[side]);
      img.addEventListener('load',paint); if (img.complete) paint();
    }
  });
  document.querySelectorAll('.retry-inspection').forEach(f=>f.addEventListener('submit',e=>handle(e,async form=>{
    await post(form.action,new FormData(form)); location.reload();
  })));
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
  if (document.querySelector('[data-job-state]')) return;
  const pending=[...document.querySelectorAll('[data-inspection-status]')];
  if (pending.length) setInterval(async()=>{
    for (const el of pending) {
      try { const r=await fetch(el.dataset.inspectionStatus); if (!r.ok) continue;
        const d=await r.json(); if (!['queued','processing'].includes(d.state)) { location.reload(); return; }
      } catch {}
    }
  },5000);
})();

