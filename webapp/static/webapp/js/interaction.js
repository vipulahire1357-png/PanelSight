(() => {
  'use strict';
  const dirty=new Set(), busy=new WeakSet(), approved=new WeakMap();
  let leaving=false;
  const notice=(message,error=false)=>{
    const n=document.querySelector('#notice');
    if (!n) return;
    n.textContent=message; n.hidden=false; n.classList.toggle('error',error);
    n.scrollIntoView({block:'nearest'});
  };
  window.panelNotice=notice;
  function mark(form) {
    if (form?.method.toLowerCase()==='post') dirty.add(form);
  }
  for (const event of ['input','change']) document.addEventListener(event,e=>mark(e.target.form));
  document.addEventListener('invalid',e=>{
    const field=e.target;
    field.setAttribute('aria-invalid','true');
    let error=field.parentElement.querySelector('.field-error');
    if (!error) { error=document.createElement('span'); error.className='field-error'; field.after(error); }
    error.textContent=field.validationMessage;
  },true);
  document.addEventListener('input',e=>{
    if (e.target.hasAttribute('aria-invalid')) {
      e.target.removeAttribute('aria-invalid'); e.target.parentElement.querySelector('.field-error')?.remove();
    }
  });
  function canLeave(except) {
    for (const form of dirty) if (!form.isConnected) dirty.delete(form);
    const others=[...dirty].filter(f=>f!==except);
    if (!others.length || others.every(f=>approved.get(except)?.has(f))) return true;
    if (!confirm('Leaving will discard other unsaved changes. Continue?')) return false;
    if (except) approved.set(except,new Set(others));
    return true;
  }
  function flash(message) {
    try { if (message) sessionStorage.setItem('panelsight-notice',message); } catch {}
  }
  function go(url, message, except) {
    if (!canLeave(except)) return false;
    flash(message); leaving=true;
    if (url) location.assign(url); else location.reload();
    return true;
  }
  window.addEventListener('beforeunload',e=>{
    if (!leaving && [...dirty].some(f=>f.isConnected)) { e.preventDefault(); e.returnValue=''; }
  });
  window.addEventListener('pageshow',()=>{leaving=false;});
  document.addEventListener('click',e=>{
    const a=e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.button!==0 || e.ctrlKey || e.metaKey || e.shiftKey ||
        a.target || a.hasAttribute('download') || a.origin!==location.origin || !dirty.size) return;
    if (!canLeave()) e.preventDefault();
    else leaving=true;
  });
  try {
    const message=sessionStorage.getItem('panelsight-notice');
    if (message) { sessionStorage.removeItem('panelsight-notice'); notice(message); }
  } catch {}
  async function request(url,body=new FormData(),method='POST') {
    if (method==='GET') {
      const target=new URL(url,location.href);
      for (const [k,v] of body) target.searchParams.append(k,v);
      url=target; body=undefined;
    }
    let response;
    try {
      response=await fetch(url,{method,body,headers:{'X-CSRFToken':document.querySelector('meta[name="csrf-token"]').content}});
    } catch {
      throw new Error('Connection lost. The operation may have completed. Check the record before retrying.');
    }
    let data;
    try { data=await response.json(); }
    catch { throw new Error('The server could not complete the request. Check the record before retrying.'); }
    if (!response.ok || !data.ok) {
      if (response.status>=500) throw new Error('Server error. Check the record before retrying.');
      if (response.status===403) throw new Error('Request rejected. Reload the page to refresh its security token.');
      throw new Error(data.error || 'Request rejected. Check the entered values.');
    }
    return data;
  }
  async function run(form,work,button=form.querySelector('[type=submit]'),navigates=true) {
    if (busy.has(form) || (navigates && !canLeave(form))) return;
    busy.add(form);
    form.querySelector('.form-error')?.remove();
    const disabled=button?.disabled, label=button?.textContent;
    if (button) { button.disabled=true; button.setAttribute('aria-busy','true'); button.textContent='Working…'; }
    try { await work(); }
    catch (e) {
      notice(e.message || 'Request failed.',true);
      let error=form.querySelector('.form-error');
      if (!error) {
        error=document.createElement('p'); error.className='form-error field-error';
        error.setAttribute('role','alert'); form.append(error);
      }
      error.textContent=e.message || 'Request failed.';
    }
    finally {
      busy.delete(form);
      approved.delete(form);
      if (button) { button.disabled=disabled; button.removeAttribute('aria-busy'); button.textContent=label; }
    }
  }
  function poll(selector,update,delay=4000) {
    let stopped=false, timer;
    async function tick() {
      if (stopped) return;
      if (!document.hidden) {
        for (const el of document.querySelectorAll(selector)) {
          try {
            const url=el.dataset.job || el.dataset.inspectionStatus;
            const r=await fetch(url);
            if (r.ok) update(el,await r.json());
          } catch { /* A later poll may succeed. */ }
        }
      }
      if (!stopped) timer=setTimeout(tick,delay);
    }
    timer=setTimeout(tick,delay);
    const stop=()=>{stopped=true; clearTimeout(timer);};
    window.addEventListener('pagehide',stop,{once:true});
    return stop;
  }
  window.PanelSightInteraction={mark,canLeave,go,request,run,poll,notice};
  // Native forms (including Start Inspection and filters) retain browser validation.
  window.addEventListener('submit',e=>{
    if (e.defaultPrevented) return;
    const f=e.target;
    if (!canLeave(f)) { e.preventDefault(); return; }
    leaving=true;
    if (f.id==='start-inspection') flash('Inspection started.');
    const b=e.submitter;
    if (b) { b.setAttribute('aria-busy','true'); setTimeout(()=>{b.disabled=true;},0); }
  });
  document.addEventListener('submit',e=>{
    const form=e.target;
    if (!form.matches('.export-form')) return;
    e.preventDefault();
    const message=form.querySelector('.export-message');
    run(form,async()=>{
      message.textContent='Generating project ZIP…';
      try {
        const r=await fetch(form.action,{method:'POST',body:new FormData(form)});
        if (!r.ok || !r.headers.get('content-type')?.includes('application/zip'))
          throw new Error('Export failed. Check the connection and project evidence, then try again.');
        const blob=await r.blob(), url=URL.createObjectURL(blob);
        const a=document.createElement('a');
        a.href=url; a.download=r.headers.get('content-disposition')?.match(/filename="?([^";]+)"?/i)?.[1] || 'project.zip';
        document.body.append(a); a.click(); a.remove();
        setTimeout(()=>URL.revokeObjectURL(url),60000);
        message.textContent='Download started.';
      } catch (err) {
        message.textContent='Export failed.';
        throw new Error(err.message==='Failed to fetch' ? 'Connection lost. Try the export again.' : err.message);
      }
    },form.querySelector('[type=submit]'),false);
  },true);
})();
