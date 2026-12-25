(() => {
  'use strict';
  const initialized = new WeakMap();
  const sides = ['expected','observed'];
  function pane(content, options={}) {
    const img=content.querySelector('img');
    let marks=content.querySelector('.marks');
    if (!marks && content.querySelector('.highlight')) {
      content.querySelector('.highlight').hidden=true;
      marks=document.createElement('div'); marks.className='marks'; content.append(marks);
    }
    const ws=window.PanelSightWorkspace.create(content,options);
    let boxes=[], selected=false;
    const message=document.createElement('span');
    message.className='workspace-message'; message.hidden=true;
    ws.root.append(message);
    function draw() {
      if (!marks) return;
      marks.replaceChildren();
      if (!img.naturalWidth) return;
      for (const box of boxes) {
        if (!Array.isArray(box) || box.length!==4 || !box.every(Number.isFinite)) continue;
        const [x,y,r,b]=box;
        if (r<=x || b<=y) continue;
        const mark=document.createElement('span');
        mark.className='evidence-mark'+(selected?' chosen':'');
        Object.assign(mark.style,{left:100*x/img.naturalWidth+'%',top:100*y/img.naturalHeight+'%',
          width:100*(r-x)/img.naturalWidth+'%',height:100*(b-y)/img.naturalHeight+'%'});
        marks.append(mark);
      }
    }
    const loaded=()=>{
      message.hidden=true; ws.setSize(img.naturalWidth,img.naturalHeight); draw();
      if (selected && boxes[0]) ws.focus(boxes[0]);
    };
    img.addEventListener('load',loaded);
    img.addEventListener('error',()=>{
      message.textContent='Image unavailable. Check the stored evidence or reload this page.';
      message.hidden=false; if (marks) marks.replaceChildren();
    });
    img.draggable=false;
    if (img.complete && img.naturalWidth) loaded();
    return {ws, img, show(next, chosen=false) {
      boxes=next; selected=chosen; draw();
      message.textContent=chosen && !next.length ? 'Evidence coordinates are unavailable for this observation.' : '';
      message.hidden=!message.textContent;
      if (chosen && boxes[0]) ws.focus(boxes[0]);
    }};
  }
  function reference(viewer) {
    const content=viewer.querySelector('.view-image');
    if (!content) return;
    const p=pane(content);
    initialized.set(viewer,p);
    viewer.querySelector('[data-original]')?.addEventListener('click',e=>{
      const b=e.currentTarget, showing=b.dataset.showing==='true';
      p.img.src=showing?b.dataset.annotated:b.dataset.original;
      b.dataset.showing=String(!showing);
      b.textContent=showing?'View Original Crop':'View Annotated Reference';
    });
  }
  function comparison(view) {
    const panes={};
    const selectedBoxes={};
    const sync=source=>state=>{
      const other=sides.find(s=>s!==source), target=panes[other];
      if (!target || !panes[source]) return;
      const a=panes[source].img, b=target.img;
      const from=selectedBoxes[source], to=selectedBoxes[other];
      const next={...target.ws.state,zoom:state.zoom};
      // Synchronize position only around a stored pair of corresponding observations.
      if (from && to && a.naturalWidth && b.naturalWidth) {
        const dx=(state.cx*a.naturalWidth-(from[0]+from[2])/2)/(from[2]-from[0]);
        const dy=(state.cy*a.naturalHeight-(from[1]+from[3])/2)/(from[3]-from[1]);
        if (Number.isFinite(dx) && Number.isFinite(dy)) {
          next.cx=((to[0]+to[2])/2+dx*(to[2]-to[0]))/b.naturalWidth;
          next.cy=((to[1]+to[3])/2+dy*(to[3]-to[1]))/b.naturalHeight;
        }
      }
      target.ws.setState(next,false);
    };
    for (const side of sides) {
      const content=view.querySelector('[data-side='+side+']');
      if (content) panes[side]=pane(content,{expand:false,onChange:sync(side)});
    }
    if (!panes.expected || !panes.observed) return;
    const group=view.querySelector('.comparison-images');
    const expand=document.createElement('button');
    expand.type='button'; expand.className='secondary comparison-expand'; expand.textContent='Expand comparison';
    expand.addEventListener('click',()=>window.PanelSightWorkspace.expand(group,()=>{
      sides.forEach(s=>panes[s].ws.refresh());
    }));
    group.before(expand);
    const boxes={expected:[],observed:[]};
    view.querySelectorAll('tr.defect script').forEach(el=>{
      try {
        const row=JSON.parse(el.textContent);
        for (const side of sides) if (row[side+'_box']) boxes[side].push(row[side+'_box']);
      } catch { /* Ignore malformed display data. */ }
    });
    sides.forEach(s=>panes[s].show(boxes[s]));
    initialized.set(view,{panes,selectedBoxes});
  }
  function scan(root) {
    if (!(root instanceof Element || root instanceof Document)) return;
    const nodes=selector=>[
      ...(root.matches?.(selector)?[root]:[]), ...root.querySelectorAll(selector)
    ];
    nodes('[data-viewer]').forEach(el=>{if (!initialized.has(el)) reference(el);});
    nodes('[data-comparison]').forEach(el=>{if (!initialized.has(el)) comparison(el);});
    nodes('.prepared-row img').forEach(img=>{
      if (img.dataset.preview) return;
      img.dataset.preview='1';
      const b=document.createElement('button');
      b.type='button'; b.className='thumbnail-preview'; b.setAttribute('aria-label','View prepared image');
      img.before(b); b.append(img);
      b.addEventListener('click',()=>{
        const host=document.createElement('div'); host.hidden=true; document.body.append(host);
        const content=document.createElement('div'); content.className='view-image';
        const copy=document.createElement('img'); copy.src=img.src; copy.alt=img.alt;
        content.append(copy); host.append(content);
        const p=pane(content,{expand:false});
        window.PanelSightWorkspace.expand(p.ws.root,()=>p.ws.refresh(),()=>host.remove());
      });
    });
  }
  document.addEventListener('click',e=>{
    const obs=e.target.closest('[data-box]');
    if (obs) {
      const detail=obs.closest('.reference-detail'), viewer=detail?.querySelector('[data-viewer]');
      if (!viewer) return;
      let box; try { box=JSON.parse(obs.dataset.box); } catch { box=null; }
      initialized.get(viewer)?.show(box?[box]:[],true);
      detail.querySelectorAll('.observation.selected').forEach(el=>{el.classList.remove('selected'); el.removeAttribute('aria-pressed');});
      obs.classList.add('selected'); obs.setAttribute('aria-pressed','true');
    }
    const button=e.target.closest('[data-comparison] .observation');
    if (button) {
      const tr=button.closest('tr'), view=button.closest('[data-comparison]');
      let row={}; try { row=JSON.parse(tr.querySelector('script').textContent); } catch { /* No evidence. */ }
      view.querySelectorAll('tr.selected').forEach(el=>{el.classList.remove('selected'); el.querySelector('.observation')?.removeAttribute('aria-pressed');});
      tr.classList.add('selected'); button.setAttribute('aria-pressed','true');
      const comparison=initialized.get(view);
      for (const side of sides) {
        if (!comparison) continue;
        comparison.selectedBoxes[side]=row[side+'_box'] || null;
        comparison.panes[side]?.show(row[side+'_box']?[row[side+'_box']]:[],true);
      }
    }
  });
  scan(document);
  new MutationObserver(records=>{
    for (const record of records) for (const node of record.addedNodes) {
      if (node.nodeType===1 && (node.matches('[data-viewer],[data-comparison],.prepared-row') ||
          node.querySelector('[data-viewer],[data-comparison],.prepared-row'))) scan(node);
    }
  }).observe(document.body,{childList:true,subtree:true});
})();
