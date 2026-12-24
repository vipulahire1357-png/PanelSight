(() => {
  'use strict';
  const updateHighlight=(viewer,box) => {
    const img=viewer.querySelector('img'), mark=viewer.querySelector('.highlight');
    if (!box || box.length!==4 || !img.naturalWidth) { mark.hidden=true; return; }
    const [x,y,r,b]=box;
    Object.assign(mark.style,{left:100*x/img.naturalWidth+'%',top:100*y/img.naturalHeight+'%',
      width:100*(r-x)/img.naturalWidth+'%',height:100*(b-y)/img.naturalHeight+'%'});
    mark.hidden=false;
    mark.scrollIntoView({block:'nearest',inline:'nearest'});
  };
  document.addEventListener('click',e => {
    const original=e.target.closest('[data-original]'), zoom=e.target.closest('[data-zoom]'), obs=e.target.closest('[data-box]');
    if (original) {
      const viewer=original.closest('[data-viewer]'), img=viewer.querySelector('img');
      const showing=original.dataset.showing==='true';
      img.src=showing ? original.dataset.annotated : original.dataset.original;
      original.dataset.showing=String(!showing); original.textContent=showing ? 'View Original Crop' : 'View Annotated Reference';
      viewer.querySelector('.highlight').hidden=true;
    }
    if (zoom) {
      const viewer=zoom.closest('[data-viewer]'), surface=viewer.querySelector('.view-image');
      const scale=Math.max(1,Math.min(4,(Number(viewer.dataset.scale)||1)+(zoom.dataset.zoom==='in' ? .5 : -.5)));
      viewer.dataset.scale=scale; surface.style.width=scale*100+'%';
    }
    if (obs) {
      const detail=obs.closest('.reference-detail'), viewer=detail?.querySelector('[data-viewer]');
      if (!viewer) return;
      let box; try { box=JSON.parse(obs.dataset.box); } catch { return; }
      updateHighlight(viewer,box);
      detail.querySelectorAll('.observation.selected').forEach(el => el.classList.remove('selected'));
      obs.classList.add('selected');
    }
  });
})();

