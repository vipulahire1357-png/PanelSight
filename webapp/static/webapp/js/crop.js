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
  let image = null, url = null, rect = null, drag = null, edited = false;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const handles = r => [
    ['nw',r.x,r.y], ['n',r.x+r.w/2,r.y], ['ne',r.x+r.w,r.y],
    ['e',r.x+r.w,r.y+r.h/2], ['se',r.x+r.w,r.y+r.h],
    ['s',r.x+r.w/2,r.y+r.h], ['sw',r.x,r.y+r.h], ['w',r.x,r.y+r.h/2]
  ];
  const paint = () => {
    if (!image || !rect) return;
    const b = canvas.getBoundingClientRect();
    if (!b.width || !b.height) return;
    const sx = canvas.width / image.naturalWidth, sy = canvas.height / image.naturalHeight;
    ctx.clearRect(0,0,canvas.width,canvas.height); ctx.drawImage(image,0,0,canvas.width,canvas.height);
    const x=rect.x*sx, y=rect.y*sy, w=rect.w*sx, h=rect.h*sy;
    ctx.fillStyle='rgba(0,0,0,.35)'; ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.drawImage(image,rect.x,rect.y,rect.w,rect.h,x,y,w,h);
    ctx.save(); ctx.scale(canvas.width/b.width,canvas.height/b.height);
    const dx=rect.x*b.width/image.naturalWidth, dy=rect.y*b.height/image.naturalHeight;
    const dw=rect.w*b.width/image.naturalWidth, dh=rect.h*b.height/image.naturalHeight;
    ctx.strokeStyle='#e60000'; ctx.fillStyle='#e60000'; ctx.lineWidth=1;
    ctx.strokeRect(dx,dy,dw,dh);
    ctx.beginPath(); ctx.moveTo(dx+dw/2-5,dy+dh/2); ctx.lineTo(dx+dw/2+5,dy+dh/2);
    ctx.moveTo(dx+dw/2,dy+dh/2-5); ctx.lineTo(dx+dw/2,dy+dh/2+5); ctx.stroke();
    for (const [,hx,hy] of handles(rect)) {
      ctx.beginPath(); ctx.arc(hx*b.width/image.naturalWidth,hy*b.height/image.naturalHeight,3,0,Math.PI*2); ctx.fill();
    }
    ctx.restore();
    const x0=Math.round(rect.x), y0=Math.round(rect.y);
    const width=Math.min(image.naturalWidth-x0,Math.round(rect.x+rect.w)-x0);
    const height=Math.min(image.naturalHeight-y0,Math.round(rect.y+rect.h)-y0);
    cropValue.value=JSON.stringify({x:x0,y:y0,width,height});
    size.textContent=width+' × '+height+' px';
  };
  const reset = () => {
    if (!image) return;
    rect={x:0,y:0,w:image.naturalWidth,h:image.naturalHeight}; edited=false; paint();
  };
  const setImage = file => {
    if (!file) return;
    if (url) URL.revokeObjectURL(url);
    url=URL.createObjectURL(file); image=new Image(); const current=image;
    image.onload=() => {
      if (current !== image) return;
      const scale=Math.min(1,1800/Math.max(image.naturalWidth,image.naturalHeight));
      canvas.width=Math.round(image.naturalWidth*scale); canvas.height=Math.round(image.naturalHeight*scale);
      area.hidden=false; $('#file-name').textContent=file.name; reset();
    };
    image.onerror=() => { area.hidden=true; cropValue.value=''; showNotice('This image could not be previewed.',true); };
    image.src=url;
  };
  input.addEventListener('change', () => setImage(input.files[0]));
  $('#reset-crop').addEventListener('click', reset);
  const pos = e => {
    const b=canvas.getBoundingClientRect();
    return {x:clamp((e.clientX-b.left)*image.naturalWidth/b.width,0,image.naturalWidth),
            y:clamp((e.clientY-b.top)*image.naturalHeight/b.height,0,image.naturalHeight)};
  };
  const hit = p => {
    const b=canvas.getBoundingClientRect();
    return handles(rect).find(([,x,y]) => Math.hypot((p.x-x)*b.width/image.naturalWidth,
      (p.y-y)*b.height/image.naturalHeight)<=14)?.[0];
  };
  const inside = p => p.x>=rect.x && p.y>=rect.y && p.x<=rect.x+rect.w && p.y<=rect.y+rect.h;
  canvas.addEventListener('pointerdown', e => {
    if (!rect) return;
    e.preventDefault(); const p=pos(e), mode=hit(p) || (edited && inside(p) ? 'move' : 'new');
    drag={p,mode,original:{...rect}}; canvas.setPointerCapture(e.pointerId);
    if (mode==='new') rect={x:p.x,y:p.y,w:0,h:0};
  });
  canvas.addEventListener('pointermove', e => {
    if (!rect) return;
    const p=pos(e);
    if (!drag) { const h=hit(p); canvas.style.cursor=h ? h+'-resize' : edited && inside(p) ? 'move' : 'crosshair'; return; }
    const {mode,original:r,p:start}=drag, iw=image.naturalWidth, ih=image.naturalHeight;
    if (mode==='new') rect={x:Math.min(p.x,start.x),y:Math.min(p.y,start.y),w:Math.abs(p.x-start.x),h:Math.abs(p.y-start.y)};
    else if (mode==='move') rect={...r,x:clamp(r.x+p.x-start.x,0,iw-r.w),y:clamp(r.y+p.y-start.y,0,ih-r.h)};
    else {
      let l=r.x,t=r.y,right=r.x+r.w,bottom=r.y+r.h;
      if (mode.includes('w')) l=clamp(p.x,0,right-32);
      if (mode.includes('e')) right=clamp(p.x,l+32,iw);
      if (mode.includes('n')) t=clamp(p.y,0,bottom-32);
      if (mode.includes('s')) bottom=clamp(p.y,t+32,ih);
      rect={x:l,y:t,w:right-l,h:bottom-t};
    }
    if (rect.w>0 && rect.h>0) paint();
  });
  const finish = () => {
    if (!drag) return;
    if (rect.w<32 || rect.h<32) rect=drag.original;
    else edited=true;
    drag=null; paint();
  };
  canvas.addEventListener('pointerup',finish); canvas.addEventListener('pointercancel',finish);
  window.addEventListener('resize',paint);
  const clear = () => {
    if (url) URL.revokeObjectURL(url);
    url=null; image=null; rect=null; drag=null; input.value=''; cropValue.value='';
    area.hidden=true; $('#file-name').textContent='';
  };
  window.PanelSightCrop={setImage,clear};

  const cameraDialog = $('#camera-dialog'), video = $('#camera-video'), captureCanvas = $('#capture-canvas'), cameraError = $('#camera-error'), cameraSelect = $('#camera-select');
  let stream = null, capturedBlob = null, cameraDevices = [];
  const releaseCamera = () => { if (stream) stream.getTracks().forEach(track => track.stop()); stream = null; if (video) video.srcObject = null; };
  const cameraMessage = message => { cameraError.textContent = message; cameraError.style.display = message ? 'block' : 'none'; };
  const openStream = async deviceId => {
    releaseCamera(); cameraMessage('');
    if (!navigator.mediaDevices?.getUserMedia) throw new Error('Camera capture needs a supported browser and a secure context (localhost or HTTPS).');
    const constraints = {video: deviceId ? {deviceId: {exact: deviceId}} : {facingMode: {ideal: 'environment'}}, audio: false};
    stream = await navigator.mediaDevices.getUserMedia(constraints);
    if (!cameraDialog.open) { releaseCamera(); return; }
    video.srcObject = stream;
    await video.play();
    cameraDevices = await navigator.mediaDevices.enumerateDevices();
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
    captureCanvas.toBlob(blob => { capturedBlob = blob; }, 'image/jpeg', .94);
    video.hidden = true; captureCanvas.hidden = false; $('#capture-photo').hidden = true; $('#retake-photo').hidden = false; $('#use-photo').hidden = false;
  });
  $('#retake-photo')?.addEventListener('click', async () => { captureCanvas.hidden = true; video.hidden = false; $('#capture-photo').hidden = false; $('#retake-photo').hidden = true; $('#use-photo').hidden = true; try { if (!stream) await openStream(cameraSelect.value); } catch (err) { releaseCamera(); cameraMessage(`Camera unavailable: ${err.message}`); } });
  $('#use-photo')?.addEventListener('click', async () => {
    if (!capturedBlob) return cameraMessage('Preparing captured image. Try again in a moment.');
    const file = new File([capturedBlob], `camera-${Date.now()}.jpg`, {type: 'image/jpeg'});
    const transfer = new DataTransfer(); transfer.items.add(file); input.files = transfer.files;
    releaseCamera(); cameraDialog.close(); setImage(file);
  });
  $('#close-camera')?.addEventListener('click', () => { releaseCamera(); cameraDialog.close(); });
  cameraDialog?.addEventListener('close', releaseCamera);
  cameraDialog?.addEventListener('cancel', releaseCamera);
  window.addEventListener('pagehide', releaseCamera);


})();
