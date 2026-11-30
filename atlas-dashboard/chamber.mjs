export function createChamber() {
  var rm = false, gauge = 96;
  var $ = id => document.getElementById(id);
  
  function fit(c) {
    var d = window.devicePixelRatio || 1, r = c.getBoundingClientRect();
    c.width = Math.round(r.width * d);
    c.height = Math.round(r.height * d);
    var x = c.getContext('2d'); x.setTransform(d, 0, 0, d, 0, 0);
    return { x: x, w: r.width, h: r.height };
  }

  /* ---- gateway: volumetric plasma + chamber ---- */
  var surge = 0, gT = 0, fireRate = 1, spikeCt = 0;
  function fire() { surge = Math.min(1.5, surge + 0.12); spikeCt++; }
  function setFireRate(fr) { fireRate = fr; }
  function getSpikeCount() { var tmp = spikeCt; spikeCt = 0; return tmp; }

  /* ---- circuit die: generated PCB artwork inside the aperture ---- */
  var cbuf = null, cSize = 0, cpaths = [], pulses = [], rngS = 1337;
  function rnd() { rngS = (Math.imul(rngS, 1664525) + 1013904223) | 0; return ((rngS >>> 8) & 0xffffff) / 0xffffff; }
  
  function pathLen(pts) {
    var L = 0, segs = [];
    for (var i = 1; i < pts.length; i++) {
      var d = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      segs.push({ a: pts[i - 1], b: pts[i], d: d, at: L }); L += d;
    }
    return { segs: segs, len: L };
  }

  function ptAt(p, t) {
    for (var i = 0; i < p.segs.length; i++) {
      var sg = p.segs[i];
      if (t <= sg.at + sg.d) { 
        var k = (t - sg.at) / (sg.d || 1);
        return [sg.a[0] + (sg.b[0] - sg.a[0]) * k, sg.a[1] + (sg.b[1] - sg.a[1]) * k]; 
      }
    }
    var last = p.segs[p.segs.length - 1]; return last ? last.b : [0, 0];
  }

  function buildCircuit(S) {
    rngS = 20260905;
    cSize = S;
    var K = 2; // supersample
    var N = S * K, C = N / 2, Rr = N / 2, u = N / 56;
    cbuf = document.createElement('canvas'); cbuf.width = N; cbuf.height = N;
    var b2 = cbuf.getContext('2d');
    var FS = Math.max(7, N / 56);
    
    function txt(t, X, Y, al, size, ang) {
      b2.save(); b2.translate(X, Y); if (ang) b2.rotate(ang);
      b2.font = (size || FS) + 'px "IBM Plex Mono", ui-monospace, monospace';
      b2.fillStyle = 'rgba(150,225,255,' + (al || 0.55) + ')'; b2.textAlign = 'left'; b2.textBaseline = 'middle';
      b2.fillText(t, 0, 0); b2.restore();
    }
    function snap(v) { return Math.round(v / u) * u; }

    /* ---- board + drafting grid ---- */
    var bg = b2.createRadialGradient(C, C, 0, C, C, Rr);
    bg.addColorStop(0, '#0B2740'); bg.addColorStop(0.6, '#0A2038'); bg.addColorStop(1, '#08192E');
    b2.fillStyle = bg; b2.fillRect(0, 0, N, N);
    for (var gi = 0; gi <= 56; gi++) {
      var gp = gi * u;
      b2.strokeStyle = (gi % 4 === 0) ? 'rgba(80,190,240,.11)' : 'rgba(80,190,240,.045)';
      b2.lineWidth = (gi % 4 === 0) ? 1 : 0.6;
      b2.beginPath(); b2.moveTo(gp, 0); b2.lineTo(gp, N); b2.stroke();
      b2.beginPath(); b2.moveTo(0, gp); b2.lineTo(N, gp); b2.stroke();
    }

    /* ---- protractor scale ---- */
    for (var dg = 0; dg < 360; dg += 2) {
      var ra = dg * Math.PI / 180, maj = (dg % 30 === 0), mid = (dg % 10 === 0);
      var r1 = Rr * (maj ? 0.895 : mid ? 0.910 : 0.918), r2 = Rr * 0.930;
      b2.beginPath(); b2.moveTo(C + Math.cos(ra) * r1, C + Math.sin(ra) * r1);
      b2.lineTo(C + Math.cos(ra) * r2, C + Math.sin(ra) * r2);
      b2.strokeStyle = 'rgba(120,215,255,' + (maj ? 0.75 : mid ? 0.42 : 0.20) + ')';
      b2.lineWidth = maj ? 1.4 : 0.8; b2.stroke();
      if (maj) {
        var lr = Rr * 0.865;
        txt(((dg + 270) % 360).toString().padStart(3, '0'), C + Math.cos(ra) * lr - FS * 0.9, C + Math.sin(ra) * lr, 0.5, FS * 0.85);
      }
    }

    /* ---- bus rings ---- */
    var busR = [0.28, 0.42, 0.56, 0.70, 0.82];
    busR.forEach(function (rf, ri) {
      b2.beginPath(); b2.arc(C, C, Rr * rf, 0, 7);
      b2.strokeStyle = ri % 2 ? 'rgba(90,205,255,.30)' : 'rgba(90,205,255,.20)';
      b2.lineWidth = ri % 2 ? 2.4 : 1.2; b2.setLineDash(ri % 2 ? [] : [u * 0.6, u * 0.35]); b2.stroke(); b2.setLineDash([]);
      txt(ri % 2 ? 'PWR RING ' + (ri + 1) + '  3V3' : 'SIG RING ' + (ri + 1), C + Rr * rf * 0.72, C - Rr * rf * 0.72, 0.34, FS * 0.85);
    });

    /* ---- central die ---- */
    var dS = Rr * 0.30, dH = dS / 2, pinN = 13;
    b2.fillStyle = '#062334'; b2.fillRect(C - dH, C - dH, dS, dS);
    b2.strokeStyle = 'rgba(170,240,255,.85)'; b2.lineWidth = 1.6; b2.strokeRect(C - dH, C - dH, dS, dS);
    b2.beginPath(); b2.arc(C - dH + u * 0.9, C - dH + u * 0.9, u * 0.32, 0, 7);
    b2.fillStyle = 'rgba(190,245,255,.9)'; b2.fill();
    txt('U1  ATL-9 GATE CONTROLLER', C - dH, C - dH - u * 0.9, 0.7, FS * 0.95);

    var pins = [];
    for (var side = 0; side < 4; side++) {
      for (var p = 0; p < pinN; p++) {
        var f = (p + 0.5) / pinN, px, py, nx, ny;
        if (side === 0) { px = C - dH + dS * f; py = C - dH; nx = 0; ny = -1; }
        else if (side === 1) { px = C + dH; py = C - dH + dS * f; nx = 1; ny = 0; }
        else if (side === 2) { px = C + dH - dS * f; py = C + dH; nx = 0; ny = 1; }
        else { px = C - dH; py = C + dH - dS * f; nx = -1; ny = 0; }
        b2.strokeStyle = 'rgba(160,235,255,.75)'; b2.lineWidth = 1.3;
        b2.beginPath(); b2.moveTo(px, py); b2.lineTo(px + nx * u * 0.75, py + ny * u * 0.75); b2.stroke();
        pins.push({ x: px + nx * u * 0.75, y: py + ny * u * 0.75, nx: nx, ny: ny });
      }
    }

    /* ---- routing ---- */
    var netNames = ['GATE_CLK', 'FIELD_A', 'FIELD_B', 'COIL_EN', 'SENSE+', 'SENSE-', 'LOCK_N', 'PWR_OK', 'TX_D0', 'TX_D1', 'RX_D0', 'RX_D1', 'SYNC_N', 'TRIG', 'VREF', 'SHIELD'];
    cpaths = [];
    for (var pi2 = 0; pi2 < pins.length; pi2 += 2) {
      var pn = pins[pi2];
      var pts = [[pn.x, pn.y]];
      var cxp = pn.x, cyp = pn.y;
      var dirx = pn.nx, diry = pn.ny;
      cxp = snap(cxp + dirx * u * (1.5 + Math.floor(rnd() * 2)));
      cyp = snap(cyp + diry * u * (1.5 + Math.floor(rnd() * 2)));
      pts.push([cxp, cyp]);
      var guard = 0;
      while (Math.hypot(cxp - C, cyp - C) < Rr * 0.86 && guard < 14) {
        guard++;
        var ang2 = Math.atan2(cyp - C, cxp - C);
        var mode = rnd();
        var step = u * (1 + Math.floor(rnd() * 3));
        if (mode < 0.45) {
          var sx = Math.sign(Math.cos(ang2)) || 1, sy = Math.sign(Math.sin(ang2)) || 1;
          cxp = snap(cxp + sx * step); cyp = snap(cyp + sy * step);
        } else if (mode < 0.75) {
          if (Math.abs(Math.cos(ang2)) > Math.abs(Math.sin(ang2))) cxp = snap(cxp + Math.sign(Math.cos(ang2)) * step * 1.4);
          else cyp = snap(cyp + Math.sign(Math.sin(ang2)) * step * 1.4);
        } else {
          if (Math.abs(Math.cos(ang2)) > Math.abs(Math.sin(ang2))) cyp = snap(cyp + (rnd() < 0.5 ? -1 : 1) * u);
          else cxp = snap(cxp + (rnd() < 0.5 ? -1 : 1) * u);
        }
        pts.push([cxp, cyp]);
      }
      var P = pathLen(pts); P.pts = pts; cpaths.push(P);
      b2.beginPath();
      for (var q = 0; q < pts.length; q++) {
        var X = pts[q][0], Y = pts[q][1];
        q ? b2.lineTo(X, Y) : b2.moveTo(X, Y);
      }
      b2.strokeStyle = 'rgba(110,220,255,.52)'; b2.lineWidth = 1.3; b2.lineJoin = 'round'; b2.stroke();
      var e2 = pts[pts.length - 1], ea = Math.atan2(e2[1] - C, e2[0] - C);
      b2.save(); b2.translate(e2[0], e2[1]); b2.rotate(ea);
      b2.fillStyle = 'rgba(180,240,255,.85)'; b2.fillRect(-u * 0.5, -u * 0.28, u * 1.5, u * 0.56);
      b2.restore();
      if (pi2 % 6 === 0) {
        var nm = netNames[(pi2 / 2) % netNames.length];
        var lr2 = Rr * 0.80;
        txt(nm, C + Math.cos(ea) * lr2, C + Math.sin(ea) * lr2, 0.55, FS * 0.85, ea > 1.571 || ea < -1.571 ? ea + Math.PI : ea);
      }
    }

    pulses = [];
    for (var pz = 0; pz < 34; pz++) {
      var P2 = cpaths[Math.floor(rnd() * cpaths.length)];
      if (!P2 || !P2.len) continue;
      pulses.push({ p: P2, t: rnd() * P2.len, v: (0.7 + rnd() * 1.8) * K, dir: rnd() < 0.35 ? -1 : 1 });
    }
    cScale = K;
  }

  function cortex() {
    var c = $('neuro'); var rc = c.getBoundingClientRect(); if (!rc.width) return;
    var f = fit(c), x = f.x, w = f.w, h = f.h;
    x.clearRect(0, 0, w, h);
    var cx = w / 2, cy = h * 0.435, R = Math.min(w, h) * 0.255, out = R * (1 + surge * 0.05);

    /* ================= chamber ================= */
    var amb = x.createRadialGradient(w / 2, h * 0.42, 0, w / 2, h * 0.42, Math.max(w, h) * 0.7);
    amb.addColorStop(0, 'rgba(10,32,56,.55)'); amb.addColorStop(1, 'rgba(8,25,46,0)');
    x.fillStyle = amb; x.fillRect(0, 0, w, h);

    var iL=w*0.19, iR=w*0.81, iT=h*0.14, iB=h*0.87;
    x.strokeStyle='rgba(196,228,255,.22)'; x.lineWidth=1; x.strokeRect(iL,iT,iR-iL,iB-iT);

    x.beginPath(); x.moveTo(0,0); x.lineTo(w,0); x.lineTo(iR,iT); x.lineTo(iL,iT); x.closePath();
    var cg=x.createLinearGradient(0,0,0,iT);
    cg.addColorStop(0,'rgba(12,36,62,.55)'); cg.addColorStop(1,'rgba(10,30,52,.15)'); x.fillStyle=cg; x.fill();
    x.strokeStyle='rgba(196,228,255,.30)'; x.lineWidth=1; x.stroke();
    x.save(); x.clip();
    x.strokeStyle='rgba(196,228,255,.20)'; x.lineWidth=1;
    for(var g1=0;g1<=14;g1++){ var t1=g1/14;
      x.beginPath(); x.moveTo(w*t1,0); x.lineTo(iL+(iR-iL)*t1,iT); x.stroke(); }
    for(var g2=1;g2<5;g2++){ var t2=g2/5, y2=iT*t2, xo=(iL)*t2;
      x.beginPath(); x.moveTo(xo,y2); x.lineTo(w-xo,y2); x.stroke(); }
    x.restore();

    [-1,1].forEach(function(sd){
      var ex=sd<0?0:w, ix=sd<0?iL:iR;
      x.beginPath(); x.moveTo(ex,0); x.lineTo(ix,iT); x.lineTo(ix,iB); x.lineTo(ex,h); x.closePath();
      var wg=x.createLinearGradient(ex,0,ix,0);
      wg.addColorStop(0,'rgba(8,25,46,.10)'); wg.addColorStop(.7,'rgba(12,36,62,.35)'); wg.addColorStop(1,'rgba(16,44,74,.5)');
      x.fillStyle=wg; x.fill();
      x.strokeStyle='rgba(196,228,255,.30)'; x.lineWidth=1; x.stroke();
      x.save(); x.clip();
      for(var rb=0;rb<6;rb++){
        var tt=rb/6, pxr=ex+(ix-ex)*tt;
        x.strokeStyle='rgba(196,228,255,.22)'; x.lineWidth=1;
        x.beginPath(); x.moveTo(pxr, iT*tt); x.lineTo(pxr, h-(h-iB)*tt); x.stroke();
      }
      var sg=x.createLinearGradient(ex,0,ix,0);
      sg.addColorStop(0,'rgba(255,176,32,.55)'); sg.addColorStop(1,'rgba(255,176,32,.05)');
      x.fillStyle=sg; x.fillRect(Math.min(ex,ix), h*0.70, Math.abs(ix-ex), 3);
      x.restore();
    });

    x.beginPath(); x.moveTo(0,h); x.lineTo(w,h); x.lineTo(iR,iB); x.lineTo(iL,iB); x.closePath();
    var fg=x.createLinearGradient(0,iB,0,h);
    fg.addColorStop(0,'rgba(14,40,68,.45)'); fg.addColorStop(1,'rgba(8,25,46,.10)'); x.fillStyle=fg; x.fill();
    x.strokeStyle='rgba(196,228,255,.28)'; x.lineWidth=1; x.stroke();
    x.save(); x.clip();
    x.strokeStyle='rgba(196,228,255,.20)'; x.lineWidth=1;
    for(var fl=1;fl<5;fl++){ var tf=Math.pow(fl/5,1.5), yf=iB+(h-iB)*tf, xf=iL*(1-tf);
      x.beginPath(); x.moveTo(xf,yf); x.lineTo(w-xf,yf); x.stroke(); }
    [-1,1].forEach(function(sd){
      x.beginPath(); x.moveTo(cx+sd*w*0.12,iB); x.lineTo(cx+sd*w*0.42,h); x.stroke(); });
    var seam=x.createLinearGradient(cx-1.5,iB,cx+1.5,iB);
    seam.addColorStop(0,'rgba(150,225,255,.55)'); seam.addColorStop(1,'rgba(90,190,255,.10)');
    x.fillStyle=seam; x.fillRect(cx-1.5,iB,3,h-iB);
    x.restore();

    /* ================= circuit aperture ================= */
    var S=Math.max(64,Math.round(out*2));
    if(!cbuf || Math.abs(S-cSize)>8) buildCircuit(S);
    x.save();
    x.beginPath(); x.arc(cx,cy,out,0,7); x.clip();
    x.drawImage(cbuf, cx-out, cy-out, out*2, out*2);

    // data pulses
    var sc=out*2/(cSize*cScale);
    x.globalCompositeOperation='lighter';
    for(var pu=0;pu<pulses.length;pu++){
      var Q=pulses[pu];
      var p0=ptAt(Q.p,Q.t), p1=ptAt(Q.p,Math.max(0,Math.min(Q.p.len,Q.t-Q.dir*26)));
      var X0=cx-out+p0[0]*sc, Y0=cy-out+p0[1]*sc, X1=cx-out+p1[0]*sc, Y1=cy-out+p1[1]*sc;
      var tg=x.createLinearGradient(X0,Y0,X1,Y1);
      tg.addColorStop(0,'rgba(190,245,255,'+(0.85+surge*0.15)+')'); tg.addColorStop(1,'rgba(60,180,255,0)');
      x.beginPath(); x.moveTo(X0,Y0); x.lineTo(X1,Y1);
      x.strokeStyle=tg; x.lineWidth=2.6; x.stroke();
      x.beginPath(); x.arc(X0,Y0,2.3,0,7); x.fillStyle='rgba(225,250,255,.95)'; x.fill();
      if(!rm){ Q.t += Q.dir*Q.v*(1+surge*1.8);
        if(Q.t>Q.p.len){Q.t=0;} if(Q.t<0){Q.t=Q.p.len;} }
    }
    // reactor core
    var beat=0.5+0.5*Math.sin(gT*0.045);
    var eye=x.createRadialGradient(cx,cy,0,cx,cy,out*0.46);
    eye.addColorStop(0,'rgba(240,252,255,'+(0.42+beat*0.22+surge*0.30)+')');
    eye.addColorStop(0.35,'rgba(150,230,255,'+(0.20+beat*0.14)+')');
    eye.addColorStop(1,'rgba(80,190,255,0)');
    x.beginPath(); x.arc(cx,cy,out*0.46,0,7); x.fillStyle=eye; x.fill();
    x.globalCompositeOperation='source-over';

    // scan sweep
    var sy2=cy-out + ((gT*1.6)%(out*2));
    var sw=x.createLinearGradient(0,sy2-18,0,sy2+18);
    sw.addColorStop(0,'rgba(120,220,255,0)'); sw.addColorStop(.5,'rgba(120,220,255,.10)'); sw.addColorStop(1,'rgba(120,220,255,0)');
    x.fillStyle=sw; x.fillRect(cx-out,sy2-18,out*2,36);

    // rim bloom
    var bl=x.createRadialGradient(cx,cy,out*0.85,cx,cy,out*2.1);
    bl.addColorStop(0,'rgba(70,190,255,'+(0.30+surge*0.20)+')'); bl.addColorStop(1,'rgba(40,140,255,0)');
    x.fillStyle=bl; x.beginPath(); x.arc(cx,cy,out*2.1,0,7); x.arc(cx,cy,out*0.99,0,7,true); x.fill();

    /* ================= ring housing ================= */
    var band=out*0.20, hr=out*1.12;
    x.beginPath(); x.arc(cx,cy,hr+band*0.5,0,7); x.lineWidth=band*1.9;
    x.strokeStyle='rgba(12,36,62,.72)'; x.stroke();
    x.beginPath(); x.arc(cx,cy,hr+band*1.25,-Math.PI*0.95,-Math.PI*0.05);
    x.lineWidth=2; x.strokeStyle='rgba(150,215,255,.30)'; x.stroke();
    x.beginPath(); x.arc(cx,cy,out*1.02,0,7); x.lineWidth=3.4+surge*2;
    x.strokeStyle='rgba(190,240,255,.92)';
    x.shadowColor='rgba(70,190,255,1)'; x.shadowBlur=30+surge*30; x.stroke(); x.shadowBlur=0;
    
    // reactor coil ring
    var COILS=12, span=6.283/COILS;
    for(var sg2=0;sg2<COILS;sg2++){
      var a0=sg2*span - 1.571 + span*0.10, a1=a0+span*0.80;
      var live=((sg2*5+Math.floor(gT/26))%COILS)!==0;
      x.beginPath(); x.arc(cx,cy,hr,a0,a1);
      x.strokeStyle='rgba(14,42,70,.95)'; x.lineWidth=band*1.05; x.stroke();
      var turns=7;
      for(var t4=0;t4<=turns;t4++){
        var aw=a0+(a1-a0)*t4/turns;
        x.beginPath();
        x.moveTo(cx+Math.cos(aw)*(hr-band*0.52), cy+Math.sin(aw)*(hr-band*0.52));
        x.lineTo(cx+Math.cos(aw)*(hr+band*0.52), cy+Math.sin(aw)*(hr+band*0.52));
        x.strokeStyle= live ? 'rgba(150,225,255,'+(0.45+0.35*Math.abs(Math.sin(gT*0.04+sg2)))+')'
                            : 'rgba(110,170,210,.18)';
        x.lineWidth=1.6; x.stroke();
      }
      [a0,a1].forEach(function(ae){
        x.beginPath();
        x.moveTo(cx+Math.cos(ae)*(hr-band*0.58), cy+Math.sin(ae)*(hr-band*0.58));
        x.lineTo(cx+Math.cos(ae)*(hr+band*0.58), cy+Math.sin(ae)*(hr+band*0.58));
        x.strokeStyle='rgba(200,240,255,.65)'; x.lineWidth=2; x.stroke();
      });
      x.beginPath();
      var am=(a0+a1)/2;
      x.moveTo(cx+Math.cos(am)*(hr-band*0.6), cy+Math.sin(am)*(hr-band*0.6));
      x.lineTo(cx+Math.cos(am)*out*1.02, cy+Math.sin(am)*out*1.02);
      x.strokeStyle= live?'rgba(170,235,255,.75)':'rgba(120,180,220,.25)'; x.lineWidth=1.4; x.stroke();
    }
    
    // emissive containment ring
    var pulse2=0.55+0.45*Math.sin(gT*0.035);
    x.beginPath(); x.arc(cx,cy,out*1.06,0,7);
    x.strokeStyle='rgba(150,230,255,'+(0.30+pulse2*0.35+surge*0.25)+')'; x.lineWidth=band*0.30;
    x.shadowColor='rgba(70,190,255,.9)'; x.shadowBlur=18+surge*20; x.stroke(); x.shadowBlur=0;

    // radial struts
    for(var st2=0;st2<6;st2++){
      var sa=st2/6*6.283 - 1.571 + 0.26;
      x.beginPath();
      x.moveTo(cx+Math.cos(sa)*hr*1.22, cy+Math.sin(sa)*hr*1.22);
      x.lineTo(cx+Math.cos(sa)*hr*1.40, cy+Math.sin(sa)*hr*1.40);
      x.strokeStyle='rgba(196,228,255,.45)'; x.lineWidth=3; x.stroke();
      x.beginPath(); x.arc(cx+Math.cos(sa)*hr*1.40, cy+Math.sin(sa)*hr*1.40, 3.2,0,7);
      x.strokeStyle='rgba(196,228,255,.55)'; x.lineWidth=1; x.stroke();
    }
    x.beginPath(); x.arc(cx,cy,hr*1.40,0,7); x.strokeStyle='rgba(196,228,255,.28)'; x.lineWidth=1.4; x.stroke();

    // pods
    var pods=[[-2.60,1.5],[-0.54,1.5],[2.60,1.1],[0.54,1.1],[-1.571,1.0],[1.571,0.9]];
    pods.forEach(function(P,pi){
      var pa=P[0], scP=P[1];
      var px2=cx+Math.cos(pa)*hr*1.02, py2=cy+Math.sin(pa)*hr*1.02;
      x.save(); x.translate(px2,py2); x.rotate(pa+1.571);
      var pw=out*0.30*scP, ph=out*0.15*scP;
      x.fillStyle='rgba(10,30,52,.75)'; x.fillRect(-pw/2,-ph/2,pw,ph);
      x.strokeStyle='rgba(120,200,245,.40)'; x.lineWidth=1; x.strokeRect(-pw/2,-ph/2,pw,ph);
      for(var bar=0;bar<5;bar++){
        var on=((bar*3+pi*2+Math.floor(gT/22))%5)!==0;
        x.fillStyle= on?'rgba(140,225,255,.92)':'rgba(70,150,200,.20)';
        x.fillRect(-pw/2+4+bar*(pw-8)/5, -ph/2+3, (pw-12)/5, ph*0.30);
      }
      x.fillStyle='rgba(255,186,40,.95)'; x.fillRect(-pw/2+4, ph/2-5, pw-8, 2.5);
      x.restore();
    });

    // walkway
    (function(){
      var topY=cy+out*0.86, tW=w*0.050, bW=w*0.185, botY=h;
      x.save(); x.beginPath(); x.rect(0,topY-2,w,h-topY+2); x.clip();
      var g=x.createLinearGradient(0,topY,0,botY);
      g.addColorStop(0,'rgba(150,220,255,.42)'); g.addColorStop(.22,'rgba(20,52,86,.55)'); g.addColorStop(1,'rgba(10,30,52,.35)');
      x.beginPath(); x.moveTo(cx-tW,topY); x.lineTo(cx+tW,topY); x.lineTo(cx+bW,botY); x.lineTo(cx-bW,botY); x.closePath();
      x.fillStyle=g; x.fill();
      for(var k=1;k<18;k++){
        var t=Math.pow(k/18,1.8), y=topY+(botY-topY)*t, ww=tW+(bW-tW)*t;
        x.beginPath(); x.moveTo(cx-ww,y); x.lineTo(cx+ww,y);
        x.strokeStyle='rgba(140,210,255,'+(0.30-0.16*t)+')'; x.lineWidth=1; x.stroke();
      }
      x.beginPath(); x.moveTo(cx,topY); x.lineTo(cx,botY);
      x.strokeStyle='rgba(140,210,255,.14)'; x.stroke();
      [-1,1].forEach(function(sd){
        var ex=sd<0?0:w, ix=sd<0?tW:w-tW; 
        var sk=x.createLinearGradient(ex,0,ix,0);
        sk.addColorStop(0,'rgba(90,175,235,.35)'); sk.addColorStop(1,'rgba(12,36,62,.35)');
        x.beginPath(); x.moveTo(cx+sd*tW,topY); x.lineTo(cx+sd*tW*1.34,topY+h*0.02);
        x.lineTo(cx+sd*bW*1.34,botY); x.lineTo(cx+sd*bW,botY); x.closePath();
        x.fillStyle=sk; x.fill();
        var railH=h*0.075;
        x.strokeStyle='rgba(150,225,255,.75)'; x.lineWidth=1.8;
        x.beginPath(); x.moveTo(cx+sd*tW,topY-railH*0.35); x.lineTo(cx+sd*bW,botY-railH); x.stroke();
      });
      x.restore();
    })();

    // deck lamps
    [-1,1].forEach(function(sd){
      var lx=cx+sd*w*0.30, ly=h*0.80;
      var lg=x.createRadialGradient(lx,ly,0,lx,ly,w*0.075);
      lg.addColorStop(0,'rgba(255,176,32,.55)'); lg.addColorStop(1,'rgba(255,176,32,0)');
      x.fillStyle=lg; x.beginPath(); x.arc(lx,ly,w*0.075,0,7); x.fill();
      x.fillStyle='rgba(255,205,90,.95)'; x.fillRect(lx-w*0.022, ly-2, w*0.044, 4);
    });

    if(!rm){ gT+=1; surge*=0.975; }
  }

  function loop(){
    fireAcc+=fireRate; while(fireAcc>=1){fire();fireAcc-=1;}
    cortex(); wave(); requestAnimationFrame(loop);
  }

  /* ---- PUBLIC API ---- */
  return {
    init: function() {
      requestAnimationFrame(function(){ 
        thermal(); 
        if(!rm){ loop(); } else { cortex(); wave(); } 
      });
      window.addEventListener('resize', function(){ thermal(); });
    },
    setFireRate: setFireRate,
    getSpikeCount: getSpikeCount,
    setSurge: function(val) { surge = val; },
    setGauge: function(val) { gauge = val; },
    // To support other UI elements:
    setGains: function(v) { surge = v; },
    setPulse: function(p) { pulses.push(p); },
    setSpikeCt: function(c) { spikeCt = c; }
  };
}
