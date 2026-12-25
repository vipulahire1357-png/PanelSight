(() => {
  'use strict';
  // randomUUID requires a secure context. getRandomValues also works on HTTP LANs.
  window.PanelSightNewId = () => {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = [...bytes].map(b => b.toString(16).padStart(2, '0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  };
  const $ = s => document.querySelector(s);
  const input = $('#image-input'), canvas = $('#crop-canvas'), area = $('#crop-area');
  if (!input || !canvas) return;
  const cropValue = $('#crop-value'), size = $('#crop-size'), ctx = canvas.getContext('2d');
  const showNotice = (...args) => window.panelNotice?.(...args);
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  let image = null, url = null, rect = null, drag = null, workspace = null, overlay = null;
  let generation = 0;
  const handles = r => [
    ['nw',r.x,r.y], ['n',r.x+r.w/2,r.y], ['ne',r.x+r.w,r.y],
    ['e',r.x+r.w,r.y+r.h/2], ['se',r.x+r.w,r.y+r.h],
    ['s',r.x+r.w/2,r.y+r.h], ['sw',r.x,r.y+r.h], ['w',r.x,r.y+r.h/2]
  ];
  const svg = tag => document.createElementNS('http://www.w3.org/2000/svg',tag);
  const attr = (el, values) => { for (const [k,v] of Object.entries(values)) el.setAttribute(k,v); };
  function paint() {
    if (!rect || !overlay || !workspace?.scale) return;
    const w=image.naturalWidth, h=image.naturalHeight, r=rect, scale=workspace.scale;
    overlay.replaceChildren();
    attr(overlay,{viewBox:'0 0 '+w+' '+h});
    const shade=svg('path');
    attr(shade,{d:'M0 0H'+w+'V'+h+'H0Z M'+r.x+' '+r.y+'h'+r.w+'v'+r.h+'h-'+r.w+'Z',
      fill:'#000', 'fill-opacity':'.32', 'fill-rule':'evenodd'});
    const border=svg('rect');
    attr(border,{x:r.x,y:r.y,width:r.w,height:r.h,fill:'none',stroke:'#e60000',
      'stroke-width':1,'vector-effect':'non-scaling-stroke'});
    overlay.append(shade,border);
    for (const [,x,y] of handles(r)) {
      const dot=svg('circle');
      attr(dot,{cx:x,cy:y,r:3.5/scale,fill:'#e60000',stroke:'white',
        'stroke-width':1,'vector-effect':'non-scaling-stroke'});
      overlay.append(dot);
    }
  }
  function saveRect() {
    if (!rect) return;
    const x=Math.round(rect.x), y=Math.round(rect.y);
    const width=Math.round(rect.x+rect.w)-x, height=Math.round(rect.y+rect.h)-y;
    cropValue.value=JSON.stringify({x,y,width,height});
    size.textContent=width+' × '+height+' px';
    paint();
  }
  function reset() {
    if (!image) return;
    rect={x:0,y:0,w:image.naturalWidth,h:image.naturalHeight}; saveRect();
  }
  function initWorkspace() {
    if (workspace) return;
    workspace=window.PanelSightWorkspace.create(canvas,{crop:true,onLayout:paint});
    overlay=svg('svg'); overlay.classList.add('crop-overlay');
    overlay.setAttribute('preserveAspectRatio','none');
    overlay.setAttribute('aria-hidden','true'); workspace.layer.append(overlay);
    workspace.viewport.addEventListener('pointerdown',e=>{
      if (!rect || workspace.panning || e.button!==0 || drag) return;
      const p=workspace.point(e), r=rect, scale=workspace.scale;
      const hit=handles(r).map(([mode,x,y])=>({mode,d:Math.hypot(p.x-x,p.y-y)*scale}))
        .filter(v=>v.d<=22).sort((a,b)=>a.d-b.d)[0];
      const inside=p.x>=r.x && p.y>=r.y && p.x<=r.x+r.w && p.y<=r.y+r.h;
      drag={id:e.pointerId,p,original:{...r},mode:hit?.mode || (inside?'move':'new')};
      workspace.viewport.setPointerCapture(e.pointerId); e.preventDefault();
    });
    workspace.viewport.addEventListener('pointermove',e=>{
      if (!drag || drag.id!==e.pointerId || !image) return;
      const p=workspace.point(e), {original:r,mode,p:start}=drag;
      const w=image.naturalWidth,h=image.naturalHeight;
      if (mode==='move') {
        rect={...r,x:clamp(r.x+p.x-start.x,0,w-r.w),y:clamp(r.y+p.y-start.y,0,h-r.h)};
      } else if (mode==='new') {
        if (Math.abs(p.x-start.x)<32 || Math.abs(p.y-start.y)<32) return;
        rect={x:Math.min(p.x,start.x),y:Math.min(p.y,start.y),w:Math.abs(p.x-start.x),h:Math.abs(p.y-start.y)};
      } else {
        let l=r.x,t=r.y,right=r.x+r.w,bottom=r.y+r.h;
        if (mode.includes('w')) l=clamp(p.x,0,right-32);
        if (mode.includes('e')) right=clamp(p.x,l+32,w);
        if (mode.includes('n')) t=clamp(p.y,0,bottom-32);
        if (mode.includes('s')) bottom=clamp(p.y,t+32,h);
        rect={x:l,y:t,w:right-l,h:bottom-t};
      }
      saveRect();
    });
    const end=e=>{
      if (drag?.id!==e.pointerId) return;
      if (e.type==='pointercancel') rect=drag.original;
      drag=null; saveRect();
    };
    workspace.viewport.addEventListener('pointerup',end);
    workspace.viewport.addEventListener('pointercancel',end);
    workspace.viewport.addEventListener('lostpointercapture',end);
    workspace.viewport.tabIndex=0;
    workspace.viewport.setAttribute('aria-label','Crop image. Arrow keys move selection. Shift and arrow keys resize.');
    workspace.viewport.addEventListener('keydown',e=>{
      if (!rect || !['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)) return;
      e.preventDefault();
      const dx=e.key==='ArrowLeft'?-1:e.key==='ArrowRight'?1:0;
      const dy=e.key==='ArrowUp'?-1:e.key==='ArrowDown'?1:0;
      const step=e.altKey?10:1, w=image.naturalWidth, h=image.naturalHeight;
      if (e.shiftKey) {
        rect.w=clamp(rect.w+dx*step,32,w-rect.x);
        rect.h=clamp(rect.h+dy*step,32,h-rect.y);
      } else {
        rect.x=clamp(rect.x+dx*step,0,w-rect.w);
        rect.y=clamp(rect.y+dy*step,0,h-rect.h);
      }
      saveRect();
    });
  }
  function clear() {
    generation++;
    if (url) URL.revokeObjectURL(url);
    url=null; image=null; rect=null; drag=null; input.value=''; cropValue.value='';
    area.hidden=true; $('#file-name').textContent='';
  }
  function setImage(file) {
    if (!file) return;
    window.PanelSightInteraction?.mark(input.form);
    const current=++generation;
    if (url) URL.revokeObjectURL(url);
    url=URL.createObjectURL(file);
    image=new Image(); const candidate=image;
    cropValue.value=''; rect=null; area.hidden=true;
    candidate.onload=()=>{
      if (current!==generation) return;
      if (candidate.naturalWidth<32 || candidate.naturalHeight<32) {
        clear(); return showNotice('Image must be at least 32 × 32 pixels.',true);
      }
      const factor=Math.min(1,2048/Math.max(candidate.naturalWidth,candidate.naturalHeight));
      canvas.width=Math.max(1,Math.round(candidate.naturalWidth*factor));
      canvas.height=Math.max(1,Math.round(candidate.naturalHeight*factor));
      ctx.drawImage(candidate,0,0,canvas.width,canvas.height);
      area.hidden=false; $('#file-name').textContent=file.name;
      initWorkspace(); workspace.setSize(candidate.naturalWidth,candidate.naturalHeight);
      workspace.fit(); reset();
      if (url) { URL.revokeObjectURL(url); url=null; }
    };
    candidate.onerror=()=>{
      if (current!==generation) return;
      clear(); showNotice('This image could not be previewed. Choose a supported image.',true);
    };
    candidate.src=url;
  }
  input.addEventListener('change',()=>setImage(input.files[0]));
  $('#reset-crop').addEventListener('click',reset);
  window.PanelSightCrop={setImage,clear};
  const cameraDialog = $('#camera-dialog'), video = $('#camera-video'), captureCanvas = $('#capture-canvas'), cameraError = $('#camera-error'), cameraSelect = $('#camera-select');
  let stream = null, capturedBlob = null, cameraDevices = [], cameraGeneration = 0, captureGeneration = 0;
  const releaseCamera = () => {
    cameraGeneration++; captureGeneration++; capturedBlob=null;
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null; if (video) video.srcObject = null;
  };
  const cameraMessage = message => { cameraError.textContent = message; cameraError.style.display = message ? 'block' : 'none'; };
  const openStream = async deviceId => {
    releaseCamera(); cameraMessage('');
    const generation=cameraGeneration;
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('Camera capture needs a supported browser and a secure context (localhost or HTTPS).');
    const constraints = {video: deviceId ? {deviceId: {exact: deviceId}} : {facingMode: {ideal: 'environment'}}, audio: false};
    let next;
    try { next=await navigator.mediaDevices.getUserMedia(constraints); }
    catch (err) { if (generation!==cameraGeneration) return; throw err; }
    if (generation!==cameraGeneration || !cameraDialog.open) {
      next.getTracks().forEach(track=>track.stop()); return;
    }
    stream=next;
    video.srcObject = stream;
    await video.play();
    const devices = await navigator.mediaDevices.enumerateDevices();
    if (generation!==cameraGeneration || !cameraDialog.open) return;
    cameraDevices=devices;
    const cameras = cameraDevices.filter(device => device.kind === 'videoinput');
    cameraSelect.replaceChildren(...cameras.map((camera, index) => { const option = document.createElement('option'); option.value = camera.deviceId; option.textContent = camera.label || `Camera ${index + 1}`; return option; }));
    if (deviceId) cameraSelect.value = deviceId;
    else if (video.srcObject?.getVideoTracks?.()[0]?.getSettings?.().deviceId) cameraSelect.value = video.srcObject.getVideoTracks()[0].getSettings().deviceId;
  };
  $('#open-camera')?.addEventListener('click', async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      // HTTP LAN pages cannot use getUserMedia. Let the device's file picker
      // offer its native camera, then use the existing crop and upload flow.
      const cameraInput = document.createElement('input');
      cameraInput.type = 'file'; cameraInput.accept = 'image/*'; cameraInput.capture = 'environment';
      cameraInput.hidden = true; document.body.append(cameraInput);
      cameraInput.addEventListener('change', () => {
        const file = cameraInput.files[0];
        if (file) {
          try {
            const transfer = new DataTransfer(); transfer.items.add(file); input.files = transfer.files;
            setImage(file);
          } catch {
            showNotice('Could not attach the photo. Use Upload Image to select it instead.', true);
          }
        }
        cameraInput.remove();
      }, {once:true});
      cameraInput.addEventListener('cancel', () => cameraInput.remove(), {once:true});
      cameraInput.click();
      return;
    }
    cameraDialog.showModal(); $('#capture-photo').hidden = false; $('#use-photo').hidden = true; $('#retake-photo').hidden = true; captureCanvas.hidden = true; video.hidden = false;
    try { await openStream(); } catch (err) { releaseCamera(); cameraMessage(err.name === 'NotAllowedError' ? 'Camera permission denied. Allow camera access and try again.' : `Camera unavailable: ${err.message}`); }
  });
  cameraSelect?.addEventListener('change', async () => { try { await openStream(cameraSelect.value); } catch (err) { releaseCamera(); cameraMessage(`Could not switch camera: ${err.message}`); } });
  $('#capture-photo')?.addEventListener('click', () => {
    if (!video.videoWidth) { releaseCamera(); return cameraMessage('Camera preview is not ready. Reopen the camera and try again.'); }
    captureCanvas.width = video.videoWidth; captureCanvas.height = video.videoHeight;
    captureCanvas.getContext('2d').drawImage(video, 0, 0); capturedBlob = null;
    const generation=++captureGeneration;
    captureCanvas.toBlob(blob => { if (generation===captureGeneration) capturedBlob = blob; }, 'image/jpeg', .94);
    video.hidden = true; captureCanvas.hidden = false; $('#capture-photo').hidden = true; $('#retake-photo').hidden = false; $('#use-photo').hidden = false;
  });
  $('#retake-photo')?.addEventListener('click', async () => { captureGeneration++; capturedBlob=null; captureCanvas.hidden = true; video.hidden = false; $('#capture-photo').hidden = false; $('#retake-photo').hidden = true; $('#use-photo').hidden = true; try { if (!stream) await openStream(cameraSelect.value); } catch (err) { releaseCamera(); cameraMessage(`Camera unavailable: ${err.message}`); } });
  $('#use-photo')?.addEventListener('click', async () => {
    if (!capturedBlob) return cameraMessage('Preparing captured image. Try again in a moment.');
    const file = new File([capturedBlob], `camera-${Date.now()}.jpg`, {type: 'image/jpeg'});
    try {
      const transfer = new DataTransfer(); transfer.items.add(file); input.files = transfer.files;
      releaseCamera(); cameraDialog.close(); setImage(file);
    } catch { cameraMessage('Could not attach the photo. Use Upload Image instead.'); }
  });
  $('#close-camera')?.addEventListener('click', () => { releaseCamera(); cameraDialog.close(); });
  cameraDialog?.addEventListener('close', releaseCamera);
  cameraDialog?.addEventListener('cancel', releaseCamera);
  window.addEventListener('pagehide', releaseCamera);
  window.addEventListener('pagehide',()=>{generation++; if (url) URL.revokeObjectURL(url);});


})();
