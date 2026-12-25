(() => {
  'use strict';
  const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
  const button = (label, action) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'secondary'; b.textContent = label;
    b.addEventListener('click', action);
    return b;
  };
  let dialog, previousFocus, placeholder, expanded, expandedRefresh, expandedClose, previousScroll;
  function close() {
    if (dialog?.open) dialog.close();
  }
  function expand(element, refresh, onClose) {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.className = 'workspace-dialog';
      const head = document.createElement('div');
      head.className = 'workspace-dialog-head';
      head.append(button('Close expanded view', close));
      const body = document.createElement('div');
      body.className = 'workspace-dialog-body';
      dialog.append(head, body); document.body.append(dialog);
      dialog.addEventListener('close', () => {
        if (!expanded) return;
        placeholder.replaceWith(expanded);
        expanded = null; expandedRefresh?.();
        previousFocus?.focus({preventScroll:true});
        if (previousScroll) window.scrollTo(previousScroll.x,previousScroll.y);
        expandedClose?.();
      });
    }
    if (dialog.open) return;
    previousFocus = document.activeElement;
    previousScroll = {x:window.scrollX,y:window.scrollY};
    expandedRefresh = refresh;
    expandedClose = onClose;
    expanded = element;
    placeholder = document.createElement('div');
    placeholder.style.height=element.getBoundingClientRect().height+'px';
    placeholder.setAttribute('aria-hidden','true');
    element.replaceWith(placeholder);
    dialog.querySelector('.workspace-dialog-body').append(element);
    dialog.showModal();
    refresh?.();
  }

  function create(content, options = {}) {
    const root = document.createElement('div');
    root.className = 'image-workspace';
    const tools = document.createElement('div');
    tools.className = 'workspace-tools';
    tools.setAttribute('aria-label', 'Image viewing controls');
    const viewport = document.createElement('div');
    viewport.className = 'workspace-viewport';
    const layer = document.createElement('div');
    layer.className = 'workspace-layer';
    content.before(root); root.append(tools, viewport); viewport.append(layer); layer.append(content);
    content.classList.add('workspace-content');
    let width = 0, height = 0, zoom = 1, cx = .5, cy = .5, scale = 1, pan = false, drag = null;
    let last = '';
    const api = {
      root, viewport, layer,
      get scale() { return scale; },
      get panning() { return pan; },
      get state() { return {zoom, cx, cy}; },
      setSize(w, h) { width = w; height = h; layout(); },
      setState(s, notify = true) {
        zoom = clamp(s.zoom, 1, 8); cx = s.cx; cy = s.cy; layout(notify);
      },
      fit() { zoom = 1; cx = cy = .5; layout(); },
      focus(box) {
        if (!box || !width || !height || box.length !== 4) return;
        const [x, y, r, b] = box.map(Number);
        if (![x,y,r,b].every(Number.isFinite) || r <= x || b <= y) return;
        const vw = viewport.clientWidth, vh = viewport.clientHeight;
        const fit = Math.min(vw / width, vh / height);
        if (!fit) return;
        zoom = clamp(Math.min(vw / ((r-x)*fit*1.8), vh / ((b-y)*fit*1.8)), 1, 8);
        cx = clamp((x+r)/2/width, 0, 1); cy = clamp((y+b)/2/height, 0, 1); layout(false);
      },
      point(e) {
        const r = layer.getBoundingClientRect();
        return {x:clamp((e.clientX-r.left)/r.width*width,0,width),
          y:clamp((e.clientY-r.top)/r.height*height,0,height)};
      },
      refresh() { layout(false); }
    };
    function layout(notify = true) {
      const vw = viewport.clientWidth, vh = viewport.clientHeight;
      if (!width || !height || !vw || !vh) return;
      scale = Math.min(vw/width, vh/height)*zoom;
      const w = width*scale, h = height*scale;
      const left = w <= vw ? (vw-w)/2 : clamp(vw/2-cx*w, vw-w, 0);
      const top = h <= vh ? (vh-h)/2 : clamp(vh/2-cy*h, vh-h, 0);
      cx = (vw/2-left)/w; cy = (vh/2-top)/h;
      Object.assign(layer.style, {width:w+'px', height:h+'px', left:left+'px', top:top+'px'});
      root.dataset.zoom = String(zoom);
      options.onLayout?.(api);
      const key = [zoom,cx,cy].map(n=>n.toFixed(4)).join(',');
      if (notify && key !== last) options.onChange?.(api.state);
      last = key;
    }
    function zoomAt(next, x = viewport.clientWidth/2, y = viewport.clientHeight/2) {
      if (!scale || !width) return;
      const v = viewport.getBoundingClientRect(), l = layer.getBoundingClientRect();
      const px = (x + v.left - l.left)/scale, py = (y + v.top - l.top)/scale;
      zoom = clamp(next, 1, 8);
      const ns = Math.min(viewport.clientWidth/width, viewport.clientHeight/height)*zoom;
      cx = (px+(viewport.clientWidth/2-x)/ns)/width;
      cy = (py+(viewport.clientHeight/2-y)/ns)/height;
      layout();
    }
    const fit = button('Fit image', () => api.fit());
    tools.append(fit, button('Zoom in', () => zoomAt(zoom*1.5)), button('Zoom out', () => zoomAt(zoom/1.5)));
    if (options.crop) {
      const toggle = button('Pan', () => {
        pan = !pan; toggle.setAttribute('aria-pressed', String(pan));
        viewport.classList.toggle('pan-mode', pan);
      });
      toggle.setAttribute('aria-pressed','false'); tools.append(toggle);
    }
    if (options.expand !== false) tools.append(button('Expand', () => expand(root, () => api.refresh())));
    viewport.addEventListener('pointerdown', e => {
      if (!(pan || (!options.crop && zoom > 1)) || e.button !== 0 || drag) return;
      drag = {id:e.pointerId, x:e.clientX, y:e.clientY, cx, cy};
      viewport.setPointerCapture(e.pointerId); e.preventDefault();
    });
    viewport.addEventListener('pointermove', e => {
      if (!drag || drag.id !== e.pointerId) return;
      cx = drag.cx-(e.clientX-drag.x)/(width*scale);
      cy = drag.cy-(e.clientY-drag.y)/(height*scale); layout();
    });
    const end = e => { if (drag?.id === e.pointerId) drag = null; };
    viewport.addEventListener('pointerup', end); viewport.addEventListener('pointercancel', end);
    viewport.addEventListener('lostpointercapture', end);
    viewport.addEventListener('wheel', e => {
      if (!e.ctrlKey && zoom <= 1) return;
      e.preventDefault();
      const r = viewport.getBoundingClientRect();
      zoomAt(zoom*(e.deltaY < 0 ? 1.2 : 1/1.2), e.clientX-r.left, e.clientY-r.top);
    }, {passive:false});
    if (window.ResizeObserver) new ResizeObserver(() => layout(false)).observe(viewport);
    else window.addEventListener('resize', () => layout(false));
    return api;
  }
  window.PanelSightWorkspace = {create, expand};
})();
