const JARVIS3D = (function () {
  'use strict';
  /* Dave's house: 2-story frame, long front-to-back, full-width enclosed porch in front,
   * detached garage behind on the kitchen side. Feet. x -> right (front view), y -> rear.
   * Origin = front-left corner of the porch. Same API as the stock model. */
  var M = 3.28084;
  var W = 24.4, PD = 8.2, D = 44.5, YB = 36.8, BWALL = 9, BRISE = 11.5;              // house width, porch depth, total depth
  var WALL = 17, BASE_RISE = 8, PWALL = 8.5;     // 2-story eave, roof rise, porch eave
  var GX0 = -12.8, GX1 = 1.6, GY0 = 63.3, GY1 = 81.7; // detached garage
  var GWALL = 9, GBASE_RISE = 4.5;
  var RISE = BASE_RISE, RIDGE = WALL + RISE, GRISE = GBASE_RISE, GRIDGE = GWALL + GRISE;
  var OVH = 1.2, SCALE = 5.2, PITCH = 30 * Math.PI / 180;
  var CENTER = [(GX0 + W) / 2, GY1 / 2, WALL * 0.45];

  var SPEC = {};
  function applySpec(s) {
    SPEC = s || {};
    var p = SPEC.pitch > 0 ? SPEC.pitch : 1;
    RISE = BASE_RISE * p; RIDGE = WALL + RISE;
    GRISE = GBASE_RISE * p; GRIDGE = GWALL + GRISE;
  }

  var C = {
    wallF: 'rgba(22,46,66,0.34)', wallS: 'rgba(0,242,254,0.5)',
    wallDk:'rgba(14,32,48,0.40)', wallSdk:'rgba(0,242,254,0.34)',
    roofF: 'rgba(10,24,36,0.94)', roofS: 'rgba(0,206,247,0.5)',
    roofDk:'rgba(6,17,27,0.96)',  roofSdk:'rgba(0,206,247,0.3)',
    gableF:'rgba(18,38,56,0.6)',  gableS:'rgba(0,242,254,0.46)',
    chimF: 'rgba(13,28,42,0.97)', chimS:'rgba(0,242,254,0.42)',
    doorOff:'rgba(0,242,254,0.10)', doorOn:'rgba(0,242,254,0.30)', doorS:'rgba(0,242,254,0.6)',
    doorOpen:'rgba(255,170,40,0.32)', doorOpenS:'rgba(255,190,72,0.95)', doorOpenGlow:'rgba(255,170,40,0.42)',
    winOff:'rgba(0,242,254,0.07)', winOn:'rgba(0,242,254,0.72)', winDom:'rgba(0,245,160,0.82)',
    glassOff:'rgba(0,242,254,0.32)', glassOn:'rgba(120,240,255,0.92)', glassDom:'rgba(150,255,210,0.95)',
    edge:'rgba(0,242,254,0.5)', dim:'rgba(0,242,254,0.26)', faint:'rgba(0,242,254,0.13)',
    glowOn:'rgba(0,242,254,0.5)', glowDom:'rgba(0,245,160,0.55)'
  };

  function rot(p, t) {
    var x = p[0] - CENTER[0], y = p[1] - CENTER[1], z = p[2] - CENTER[2];
    var c = Math.cos(t), s = Math.sin(t);
    return [x * c + y * s, -x * s + y * c, z];
  }
  function project(p, thetaDeg) {
    var r = rot(p, thetaDeg * Math.PI / 180);
    return [r[0] * SCALE, -(r[1] * Math.sin(PITCH) + r[2] * Math.cos(PITCH)) * SCALE];
  }
  function faceDepth(face, thetaDeg) {
    var t = thetaDeg * Math.PI / 180, cy = 0, cz = 0, n = face.p.length, i, r;
    for (i = 0; i < n; i++) { r = rot(face.p[i], t); cy += r[1]; cz += r[2]; }
    cy /= n; cz /= n;
    return cy * Math.cos(PITCH) - cz * Math.sin(PITCH);
  }

  function F(list, pts, fill, stroke, sw, extra) {
    var o = { p: pts, f: fill, s: stroke || C.edge, w: (sw == null ? 0.9 : sw) };
    if (extra) for (var k in extra) o[k] = extra[k];
    list.push(o);
  }
  function wallX(L, x, y0, y1, z0, z1, f, s, w) { F(L, [[x,y0,z0],[x,y1,z0],[x,y1,z1],[x,y0,z1]], f, s, w); }
  function gableY(L, y, x0, x1, zWall, zPk, f, s, w) {
    F(L, [[x0,y,0],[x1,y,0],[x1,y,zWall],[(x0+x1)/2,y,zPk],[x0,y,zWall]], f, s, w);
  }
  // gable roof, ridge running front-to-back at the x centre
  function gableRoof(L, x0, x1, y0, y1, zE, zR, fL, sL, fR, sR) {
    var N = 6, i, ya, yb, xm = (x0 + x1) / 2, ez = zE - OVH * (zR - zE) / ((x1 - x0) / 2);
    for (i = 0; i < N; i++) {
      ya = (y0 - OVH) + (y1 - y0 + 2 * OVH) * i / N; yb = (y0 - OVH) + (y1 - y0 + 2 * OVH) * (i + 1) / N;
      F(L, [[x0-OVH,ya,ez],[x0-OVH,yb,ez],[xm,yb,zR],[xm,ya,zR]], fL, 'none', 0);
      F(L, [[x1+OVH,ya,ez],[x1+OVH,yb,ez],[xm,yb,zR],[xm,ya,zR]], fR, 'none', 0);
    }
    F(L, [[x0-OVH,y0-OVH,ez],[x0-OVH,y1+OVH,ez],[xm,y1+OVH,zR],[xm,y0-OVH,zR]], 'none', sL, 0.9);
    F(L, [[x1+OVH,y0-OVH,ez],[x1+OVH,y1+OVH,ez],[xm,y1+OVH,zR],[xm,y0-OVH,zR]], 'none', sR, 0.7);
  }

  function winY(L, GL, y, x0, x1, z0, z1, state, mull, faceOut) {
    var f = state === 'dom' ? C.winDom : state === 'on' ? C.winOn : C.winOff;
    var st = state === 'dom' ? C.glassDom : state === 'on' ? C.glassOn : C.glassOff;
    var yy = y + (faceOut == null ? -0.06 : faceOut);
    F(L, [[x0,yy,z0],[x1,yy,z0],[x1,yy,z1],[x0,yy,z1]], f, st, 0.7);
    if (mull) {
      F(L, [[x0,yy,(z0+z1)/2],[x1,yy,(z0+z1)/2]], 'none', st, 0.4);
      F(L, [[(x0+x1)/2,yy,z0],[(x0+x1)/2,yy,z1]], 'none', st, 0.4);
    }
    if (state !== 'off' && GL) GL.push({ p: [[x0-1.4,yy,z0-1.4],[x1+1.4,yy,z0-1.4],[x1+1.4,yy,z1+1.4],[x0-1.4,yy,z1+1.4]], f: state === 'dom' ? C.glowDom : C.glowOn });
  }
  function winX(L, GL, x, y0, y1, z0, z1, state, mull, faceOut) {
    var f = state === 'dom' ? C.winDom : state === 'on' ? C.winOn : C.winOff;
    var st = state === 'dom' ? C.glassDom : state === 'on' ? C.glassOn : C.glassOff;
    var xx = x + (faceOut == null ? 0.06 : faceOut);
    F(L, [[xx,y0,z0],[xx,y1,z0],[xx,y1,z1],[xx,y0,z1]], f, st, 0.7);
    if (mull) {
      F(L, [[xx,y0,(z0+z1)/2],[xx,y1,(z0+z1)/2]], 'none', st, 0.4);
      F(L, [[xx,(y0+y1)/2,z0],[xx,(y0+y1)/2,z1]], 'none', st, 0.4);
    }
    if (state !== 'off' && GL) GL.push({ p: [[xx,y0-1.4,z0-1.4],[xx,y1+1.4,z0-1.4],[xx,y1+1.4,z1+1.4],[xx,y0-1.4,z1+1.4]], f: state === 'dom' ? C.glowDom : C.glowOn });
  }
  function doorY(L, GL, y, x0, x1, z0, z1, faceOut, hinge, state) {
    var yy = y + faceOut;
    if (state !== 'open') {
      F(L, [[x0,yy,z0],[x1,yy,z0],[x1,yy,z1],[x0,yy,z1]], C.doorOff, C.doorS, 0.8, { cls: 'door' });
      return;
    }
    var w = x1 - x0, ang = 66 * Math.PI / 180, dir = faceOut >= 0 ? 1 : -1;
    var dx = w * Math.cos(ang), dy = dir * w * Math.sin(ang);
    var hx = hinge === 'right' ? x1 : x0, fx = hinge === 'right' ? x1 - dx : x0 + dx, fy = yy + dy;
    if (GL) GL.push({ p: [[hx,yy,z0],[fx,fy,z0],[fx,fy,z1],[hx,yy,z1]], f: C.doorOpenGlow });
    F(L, [[x0,yy,z0],[x1,yy,z0],[x1,yy,z1],[x0,yy,z1]], 'rgba(2,8,14,0.92)', C.doorOpenS, 0.45);
    F(L, [[hx,yy,z0],[fx,fy,z0],[fx,fy,z1],[hx,yy,z1]], C.doorOpen, C.doorOpenS, 0.9, { cls: 'door door-open' });
  }
  function doorX(L, x, y0, y1, z0, z1, faceOut) {
    var xx = x + faceOut;
    F(L, [[xx,y0,z0],[xx,y1,z0],[xx,y1,z1],[xx,y0,z1]], C.doorOff, C.doorS, 0.8, { cls: 'door' });
  }
  function garageDoor(L, GL, state, openState) {
    var gap = 2.2, x0 = GX0 + gap, x1 = GX1 - gap, z0 = 0.4, z1 = 7.6, y = GY0 - 0.06, k;
    var open = openState === 'open', lit = state === 'on' || state === 'dom';
    var f = open ? C.doorOpen : lit ? C.doorOn : C.doorOff;
    var s = open ? C.doorOpenS : lit ? C.glassOn : C.doorS;
    var cls = open ? 'gdoor door-open' : 'gdoor';
    F(L, [[x0,y,z0],[x1,y,z0],[x1,y,z1],[x0,y,z1]], f, s, 1.0, { cls: cls });
    for (k = 1; k < 4; k++) { var zz = z0 + (z1 - z0) * k / 4; F(L, [[x0,y,zz],[x1,y,zz]], 'none', s, 0.45); }
    if ((open || lit) && GL) GL.push({ p: [[x0-1.2,y,z0],[x1+1.2,y,z0],[x1+1.2,y,z1+1.2],[x0-1.2,y,z1+1.2]], f: open ? C.doorOpenGlow : C.glowOn });
  }

  function buildShell(L) {
    // ---- full-width enclosed porch (the main entrance side) ----
    F(L, [[0,0,0],[W,0,0],[W,0,PWALL],[0,0,PWALL]], C.wallF, C.wallS, 0.85);
    F(L, [[0,0,0],[0,PD,0],[0,PD,PWALL+2.5],[0,0,PWALL]], C.wallF, C.wallS, 0.8);
    F(L, [[W,0,0],[W,PD,0],[W,PD,PWALL+2.5],[W,0,PWALL]], C.wallDk, C.wallSdk, 0.8);
    F(L, [[-0.8,-1.2,PWALL-0.3],[W+0.8,-1.2,PWALL-0.3],[W+0.8,PD,PWALL+2.5],[-0.8,PD,PWALL+2.5]], C.roofF, C.roofS, 0.85);
    var sx0 = W / 2 - 3.2, sx1 = W / 2 + 3.2;                          // stoop / steps
    F(L, [[sx0,-4,1],[sx1,-4,1],[sx1,0,1],[sx0,0,1]], C.wallF, C.wallS, 0.7);
    F(L, [[sx0,-4,0],[sx1,-4,0],[sx1,-4,1],[sx0,-4,1]], C.wallF, C.wallS, 0.7);
    // ---- main two-story body ----
    wallX(L, 0, PD, YB, 0, WALL, C.wallF, C.wallS, 0.85);
    wallX(L, W, PD, YB, 0, WALL, C.wallDk, C.wallSdk, 0.8);
    gableY(L, PD, 0, W, WALL, RIDGE, C.gableF, C.gableS, 0.85);
    gableY(L, YB, 0, W, WALL, RIDGE, C.gableF, C.gableS, 0.7);
    gableRoof(L, 0, W, PD, YB, WALL, RIDGE, C.roofF, C.roofS, C.roofDk, C.roofSdk);
    F(L, [[0,YB,0],[0,D,0],[0,D,BWALL],[0,YB,BRISE]], C.wallF, C.wallS, 0.8);
    F(L, [[W,YB,0],[W,D,0],[W,D,BWALL],[W,YB,BRISE]], C.wallDk, C.wallSdk, 0.8);
    F(L, [[0,D,0],[W,D,0],[W,D,BWALL],[0,D,BWALL]], C.wallDk, C.wallSdk, 0.8);
    F(L, [[-OVH,YB,BRISE],[W+OVH,YB,BRISE],[W+OVH,D+OVH,BWALL-0.5],[-OVH,D+OVH,BWALL-0.5]], C.roofDk, C.roofSdk, 0.8);
    // ---- detached garage ----
    wallX(L, GX0, GY0, GY1, 0, GWALL, C.wallF, C.wallS, 0.85);
    wallX(L, GX1, GY0, GY1, 0, GWALL, C.wallDk, C.wallSdk, 0.8);
    gableY(L, GY0, GX0, GX1, GWALL, GRIDGE, C.wallF, C.wallS, 0.85);
    gableY(L, GY1, GX0, GX1, GWALL, GRIDGE, C.gableF, C.gableS, 0.7);
    gableRoof(L, GX0, GX1, GY0, GY1, GWALL, GRIDGE, C.roofF, C.roofS, C.roofDk, C.roofSdk);
  }

  function chimney(L) {
    var cx = W / 2, ya = 21, yb = 24, hw = 1.5, z0 = RIDGE - 1.5, zt = RIDGE + 3.5;
    var x0 = cx - hw, x1 = cx + hw;
    F(L, [[x0,ya,z0],[x1,ya,z0],[x1,ya,zt],[x0,ya,zt]], C.chimF, C.chimS, 0.7);
    F(L, [[x0,ya,z0],[x0,yb,z0],[x0,yb,zt],[x0,ya,zt]], C.chimF, C.chimS, 0.6);
    F(L, [[x1,ya,z0],[x1,yb,z0],[x1,yb,zt],[x1,ya,zt]], 'rgba(8,19,29,0.97)', C.chimS, 0.6);
    F(L, [[x0,yb,z0],[x1,yb,z0],[x1,yb,zt],[x0,yb,zt]], 'rgba(8,19,29,0.97)', C.dim, 0.5);
    F(L, [[x0,ya,zt],[x1,ya,zt],[x1,yb,zt],[x0,yb,zt]], 'rgba(0,242,254,0.08)', C.chimS, 0.5);
  }
  var ROOMS_M = {
    '1f': [
      [0.16, 0, 7.29, 2.5, 'PORCH', ['porch']],
      [0, 2.5, 7.45, 8.11, 'LIVING ROOM', ['living room']],
      [0, 8.11, 3.23, 11.21, 'KITCHEN', ['kitchen']],
      [3.23, 8.11, 7.45, 11.21, 'BATH', ['bathroom', 'bath', 'pooptown usa']],
      [0, 11.21, 7.45, 13.57, 'BACK ROOM', ['back room', 'backroom']],
      [0, 6.8, 1.31, 8.7, 'STAIRS', ['stairway', 'stairs']],
      [-3.9, 19.3, 0.5, 24.9, 'GARAGE', ['garage']]
    ],
    '2f': [
      [0, 2.5, 7.45, 5.8, 'MASTER', ['master bed', 'master bedroom']],
      [3.99, 5.8, 7.45, 9.5, 'EVIES RM', ['evies room', "evie's room", 'evie room']],
      [0, 5.8, 1.31, 8.0, 'CLOSET', ['closet']],
      [0, 8.11, 1.31, 9.5, 'STAIRS', ['stairs']],
      [1.31, 8.11, 3.99, 9.5, 'HALL', ['hallway', 'upstairs hallway']],
      [0, 9.5, 3.23, 11.21, 'GUEST RM', ['guest room']],
      [3.23, 9.5, 7.45, 11.21, 'GUEST BATH', ['guest bath']]
    ],
    'b': [[0, 2.5, 7.45, 11.21, 'BASEMENT', ['basement']]]
  };
  var FLOOR_Z = { '1f': [0.4, 8.6], '2f': [9.0, 16.6], 'b': [-7, -0.6] };

  function roomBox(L, LBL, x0, y0, w, d, z0, z1, name, state) {
    var x1 = x0 + w, y1 = y0 + d, occ = state !== 'off';
    var ff = state === 'dom' ? 'rgba(0,245,160,0.15)' : occ ? 'rgba(0,242,254,0.13)' : 'rgba(0,242,254,0.035)';
    var ss = state === 'dom' ? 'rgba(130,255,205,0.9)' : occ ? 'rgba(0,242,254,0.62)' : 'rgba(0,242,254,0.24)';
    var sw = occ ? 1.0 : 0.6;
    var wf = state === 'dom' ? 'rgba(0,245,160,0.06)' : occ ? 'rgba(0,242,254,0.05)' : 'rgba(0,242,254,0.018)';
    F(L, [[x0,y0,z0],[x1,y0,z0],[x1,y1,z0],[x0,y1,z0]], ff, ss, sw * 0.7);
    F(L, [[x0,y0,z0],[x1,y0,z0],[x1,y0,z1],[x0,y0,z1]], wf, ss, sw * 0.5);
    F(L, [[x0,y1,z0],[x1,y1,z0],[x1,y1,z1],[x0,y1,z1]], wf, ss, sw * 0.5);
    F(L, [[x0,y0,z0],[x0,y1,z0],[x0,y1,z1],[x0,y0,z1]], wf, ss, sw * 0.5);
    F(L, [[x1,y0,z0],[x1,y1,z0],[x1,y1,z1],[x1,y0,z1]], wf, ss, sw * 0.5);
    LBL.push({ x: (x0 + x1) / 2, y: (y0 + y1) / 2, z: z0 + 0.2, t: name, st: state, big: w > 14 });
    if (occ) LBL.push({ x: (x0 + x1) / 2, y: (y0 + y1) / 2, z: z1 - 0.5, st: state, dot: true });
  }

  function mkStOf(lit) {
    return function (keys) {
      var ks = [].concat(keys), i, s, any = false;
      for (i = 0; i < ks.length; i++) {
        s = lit[String(ks[i]).toLowerCase()];
        if (s === 'dom') return 'dom';
        if (s) any = true;
      }
      return any ? 'on' : 'off';
    };
  }

  function buildRooms(floor, lit, L, LBL) {
    var stOf = mkStOf(lit), z = FLOOR_Z[floor] || FLOOR_Z['1f'];
    (ROOMS_M[floor] || []).forEach(function (r) {
      roomBox(L, LBL, r[0] * M, r[1] * M, (r[2] - r[0]) * M, (r[3] - r[1]) * M, z[0], z[1], r[4], stOf(r[5]));
    });
  }

  function buildContext(L, floor) {
    var fe = 'rgba(0,242,254,0.13)';
    F(L, [[0,0,0],[W,0,0],[W,D,0],[0,D,0]], 'none', fe, 0.5);
    F(L, [[0,PD,0],[W,PD,0]], 'none', fe, 0.4);
    F(L, [[GX0,GY0,0],[GX1,GY0,0],[GX1,GY1,0],[GX0,GY1,0]], 'none', fe, 0.5);
    if (floor === '2f') {
      var rw = 'rgba(0,242,254,0.10)', xm = W / 2;
      F(L, [[0,PD,WALL],[xm,PD,RIDGE],[W,PD,WALL]], 'none', rw, 0.4);
      F(L, [[xm,PD,RIDGE],[xm,YB,RIDGE]], 'none', 'rgba(0,242,254,0.16)', 0.5);
    }
  }

  function build(opts) {
    opts = opts || {};
    applySpec(opts.spec);
    var lit = opts.lit || {}, doors = opts.doors || {}, floor = opts.floor || 'all';
    var stOf = mkStOf(lit);
    var dOf = function (k) { return doors[k] === 'open' ? 'open' : 'closed'; };
    var L = [], GL = [], LBL = [];

    if (floor !== 'all') {
      buildContext(L, floor);
      buildRooms(floor, lit, L, LBL);
      return { faces: L, glow: GL, labels: LBL };
    }

    buildShell(L);
    chimney(L);
    garageDoor(L, GL, stOf('garage'), dOf('garage'));

    // porch front: window . front door (centred) . window
    var PK = stOf('porch'), LV = stOf('living room'), KI = stOf('kitchen'), BR = stOf(['master bed','master bedroom']);
    var EV = stOf(['evies room',"evie's room",'evie room']), ST = stOf(['stairs','stairway']), BA = stOf('basement');
    var BK = stOf(['back room','backroom']), GU = stOf('guest room'), GA = stOf('garage');
    var cx = W / 2, FO = -0.06;
    // FRONT of porch: centred door, two big windows each side
    doorY(L, GL, 0, cx - 1.75, cx + 1.75, 0, 7, FO, 'left', dOf('front'));
    winY(L, GL, 0, 1.0, 5.2, 1.5, 7, PK, true);  winY(L, GL, 0, 5.9, 10.0, 1.5, 7, PK, true);
    winY(L, GL, 0, W - 5.2, W - 1.0, 1.5, 7, PK, true);  winY(L, GL, 0, W - 10.0, W - 5.9, 1.5, 7, PK, true);
    // porch sides: mostly glass, two big windows each
    winX(L, GL, 0, 0.8, 3.7, 1.5, 7, PK, true, -0.06);  winX(L, GL, 0, 4.5, 7.4, 1.5, 7, PK, true, -0.06);
    winX(L, GL, W, 0.8, 3.7, 1.5, 7, PK, true, 0.06);   winX(L, GL, W, 4.5, 7.4, 1.5, 7, PK, true, 0.06);
    // porch inner wall (house front): door a bit left of centre, window each side
    doorY(L, GL, PD, cx - 5.2, cx - 1.8, 0, 7, FO, 'left', 'closed');
    winY(L, GL, PD, cx - 11.2, cx - 6.8, 2.5, 6.5, LV, true);
    winY(L, GL, PD, cx + 0.5, cx + 4.9, 2.5, 6.5, LV, true);
    // 2nd floor front: two bedroom windows
    winY(L, GL, PD, 4.5, 9.0, 10.5, 14.5, BR, true);
    winY(L, GL, PD, W - 9.0, W - 4.5, 10.5, 14.5, BR, true);
    // LEFT (kitchen/garage side)
    winX(L, GL, 0, 14.5, 20.5, 2.5, 6.5, LV, true, -0.06);
    winX(L, GL, 0, 21.5, 25, 10.5, 14.5, ST, true, -0.06);
    winX(L, GL, 0, 27, 30.5, 10.5, 14.5, ST, true, -0.06);
    winX(L, GL, 0, 28, 32, 2.5, 6.5, KI, true, -0.06);
    winX(L, GL, 0, 33, 36, 2.5, 6.5, KI, true, -0.06);
    winX(L, GL, 0, 12, 15.5, 0.2, 1.7, BA, true, -0.06);
    winX(L, GL, 0, 30, 33.5, 0.2, 1.7, BA, true, -0.06);
    // RIGHT
    winX(L, GL, W, 10, 14.5, 2.5, 6.5, LV, true, 0.06);
    winX(L, GL, W, 17.5, 22, 2.5, 6.5, LV, true, 0.06);
    winX(L, GL, W, 21, 25, 10.5, 14.5, EV, true, 0.06);
    winX(L, GL, W, 27, 30.5, 10.5, 14.5, EV, true, 0.06);
    winX(L, GL, W, 12, 15.5, 0.2, 1.7, BA, true, 0.06);
    winX(L, GL, W, 30, 33.5, 0.2, 1.7, BA, true, 0.06);
    // BACK
    doorY(L, GL, D, 2.5, 6, 0, 7, 0.06, 'right', dOf('back'));
    winY(L, GL, D, 9, 13.5, 2.5, 6.5, BK, true, 0.06);
    winY(L, GL, D, 16.5, 21, 2.5, 6.5, BK, true, 0.06);
    winY(L, GL, YB, 6.8, 10.3, 12.5, 16, GU, true, 0.06);
    // GARAGE
    doorX(L, GX1, GY0 + 2.5, GY0 + 5.5, 0, 6.8, 0.06);
    winX(L, GL, GX0, GY0 + 11.5, GY0 + 15, 3.5, 6.5, GA, true, -0.06);
    return { faces: L, glow: GL, labels: LBL };
  }

  function renderSVG(opts) {
    opts = opts || {};
    var theta = opts.theta == null ? 35 : opts.theta;
    var built = build(opts);
    var faces = built.faces, glow = built.glow, labels = built.labels || [];
    faces.sort(function (a, b) { return faceDepth(b, theta) - faceDepth(a, theta); });

    var mnx = 1e9, mny = 1e9, mxx = -1e9, mxy = -1e9, all = faces.concat(glow), i, j, q;
    for (i = 0; i < all.length; i++) for (j = 0; j < all[i].p.length; j++) {
      q = project(all[i].p[j], theta);
      if (q[0] < mnx) mnx = q[0]; if (q[0] > mxx) mxx = q[0];
      if (q[1] < mny) mny = q[1]; if (q[1] > mxy) mxy = q[1];
    }
    var pad = 40, X0, Y0, Wd, H;
    if (opts.box) { X0 = opts.box[0]; Y0 = opts.box[1]; Wd = opts.box[2]; H = opts.box[3]; }
    else { X0 = mnx - pad; Y0 = mny - pad; Wd = (mxx - mnx) + 2 * pad; H = (mxy - mny) + 2 * pad; }
    var vb = X0.toFixed(1) + ' ' + Y0.toFixed(1) + ' ' + Wd.toFixed(1) + ' ' + H.toFixed(1);
    var pp = function (pts) { return pts.map(function (p) { var s = project(p, theta); return s[0].toFixed(1) + ',' + s[1].toFixed(1); }).join(' '); };

    var body = '';
    body += '<defs><filter id="g3" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3"/></filter>'
         + '<radialGradient id="bg3" cx="50%" cy="40%" r="65%"><stop offset="0%" stop-color="rgba(0,60,90,0.20)"/><stop offset="100%" stop-color="rgba(0,0,0,0)"/></radialGradient>'
         + '<radialGradient id="sh3" cx="50%" cy="50%" r="50%"><stop offset="0%" stop-color="rgba(0,0,0,0.55)"/><stop offset="100%" stop-color="rgba(0,0,0,0)"/></radialGradient></defs>';
    body += '<rect x="' + X0.toFixed(1) + '" y="' + Y0.toFixed(1) + '" width="' + Wd.toFixed(1) + '" height="' + H.toFixed(1) + '" fill="url(#bg3)"/>';
    var gc = project([CENTER[0], CENTER[1], 0], theta);
    body += '<ellipse cx="' + gc[0].toFixed(1) + '" cy="' + (mxy + pad * 0.2).toFixed(1) + '" rx="' + ((mxx - mnx) * 0.42).toFixed(1) + '" ry="20" fill="url(#sh3)"/>';
    for (i = 0; i < glow.length; i++) body += '<polygon points="' + pp(glow[i].p) + '" fill="' + glow[i].f + '" filter="url(#g3)"/>';
    for (i = 0; i < faces.length; i++) {
      var fc = faces[i], closed = fc.f !== 'none';
      body += '<poly' + (closed ? 'gon' : 'line') + ' points="' + pp(fc.p) + '"' + (fc.cls ? ' class="' + fc.cls + '"' : '')
            + ' fill="' + (closed ? fc.f : 'none') + '" stroke="' + fc.s + '" stroke-width="' + fc.w + '" stroke-linejoin="round" stroke-linecap="round"/>';
    }
    for (i = 0; i < labels.length; i++) {
      var lb = labels[i], sp = project([lb.x, lb.y, lb.z], theta);
      if (lb.dot) {
        body += '<circle cx="' + sp[0].toFixed(1) + '" cy="' + sp[1].toFixed(1) + '" r="2.4" fill="' + (lb.st === 'dom' ? '#7dffcd' : '#7af0ff') + '">'
              + '<animate attributeName="opacity" values="0.35;1;0.35" dur="2s" repeatCount="indefinite"/></circle>';
      } else {
        var tc = lb.st === 'dom' ? '#9effd0' : lb.st === 'on' ? '#7af0ff' : 'rgba(120,200,225,0.5)';
        var fs = lb.small ? 6 : (lb.big ? 9 : 7.5);
        body += '<text x="' + sp[0].toFixed(1) + '" y="' + sp[1].toFixed(1) + '" text-anchor="middle" dominant-baseline="middle"'
              + ' font-family="JetBrains Mono, ui-monospace, monospace" font-size="' + fs + '" font-weight="600" letter-spacing="0.8"'
              + ' paint-order="stroke" stroke="#04080c" stroke-width="0.8" stroke-linejoin="round" fill="' + tc + '">' + lb.t + '</text>';
      }
    }
    return '<svg xmlns="http://www.w3.org/2000/svg" width="' + Wd.toFixed(0) + '" height="' + H.toFixed(0) + '" viewBox="' + vb + '">' + body + '</svg>';
  }

  function fixedBox(opts) {
    var b = build(opts || {}), all = b.faces.concat(b.glow);
    var mnx = 1e9, mny = 1e9, mxx = -1e9, mxy = -1e9, t, i, j, q;
    for (t = 0; t < 360; t += 15)
      for (i = 0; i < all.length; i++) for (j = 0; j < all[i].p.length; j++) {
        q = project(all[i].p[j], t);
        if (q[0] < mnx) mnx = q[0]; if (q[0] > mxx) mxx = q[0];
        if (q[1] < mny) mny = q[1]; if (q[1] > mxy) mxy = q[1];
      }
    var pad = 46;
    return [mnx - pad, mny - pad, (mxx - mnx) + 2 * pad, (mxy - mny) + 2 * pad];
  }

  return { build: build, renderSVG: renderSVG, fixedBox: fixedBox, project: project,
           dims: { GW: GX1 - GX0, HW: W, D: D, WALL: WALL, RIDGE: RIDGE } };
})();
