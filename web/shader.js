// Grain shader background shared by index.html and site.html. Needs <canvas id="shader"> in the page.
(function () {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
  var canvas = document.getElementById('shader');
  var gl = canvas.getContext('webgl', { antialias: false, alpha: false, powerPreference: 'low-power' });
  if (!gl) { canvas.style.display = 'none'; return; }

  var vs = 'attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}';
  var fs = [
    'precision mediump float;',
    'uniform vec2 r;uniform float t;',
    'float h(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}',
    'float n(vec2 p){vec2 i=floor(p),f=fract(p);vec2 u=f*f*(3.-2.*f);',
    ' return mix(mix(h(i),h(i+vec2(1,0)),u.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),u.x),u.y);}',
    'float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<5;i++){v+=a*n(p);p=p*2.02+vec2(1.7,9.2);a*=.5;}return v;}',
    'void main(){',
    ' vec2 uv=gl_FragCoord.xy/r;',
    ' vec2 q=(gl_FragCoord.xy-.5*r)/min(r.x,r.y);',
    ' float s=t*.035;',
    ' vec2 w=vec2(fbm(q*1.2+vec2(s,-s*.7)),fbm(q*1.2+vec2(-s*.6,s)+5.2));',
    ' float f=fbm(q*1.1+w*1.6+vec2(s*.4,0.));',
    // two drifting soft blobs
    ' vec2 b1=vec2(.35*sin(s*1.3)+.25,.18*cos(s*1.1)+.12);',
    ' vec2 b2=vec2(-.4*cos(s*.9)-.15,-.22*sin(s*1.2)-.1);',
    ' float m=smoothstep(.95,0.,length(q-b1))*.75+smoothstep(.8,0.,length(q-b2))*.5;',
    ' float v=m*(.55+.65*f);',
    // vignette + darker top
    ' float vig=smoothstep(1.15,.2,length((uv-vec2(.5,.45))*vec2(1.1,1.3)));',
    ' v*=vig*mix(.55,1.,smoothstep(1.,.35,uv.y));',
    ' vec3 c=mix(vec3(.02),vec3(.415),clamp(v,0.,1.));',
    // film grain
    ' float g=h(gl_FragCoord.xy+fract(t*7.13)*vec2(311.7,183.3))-.5;',
    ' c+=g*.075;',
    ' gl_FragColor=vec4(c,1.);',
    '}'
  ].join('\n');

  function sh(type, src) {
    var o = gl.createShader(type); gl.shaderSource(o, src); gl.compileShader(o);
    if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) { throw new Error(gl.getShaderInfoLog(o)); }
    return o;
  }
  var prog;
  try {
    prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, vs));
    gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error('link');
  } catch (err) { canvas.style.display = 'none'; return; }
  gl.useProgram(prog);

  var buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 3,-1, -1,3]), gl.STATIC_DRAW);
  var loc = gl.getAttribLocation(prog, 'p');
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
  var uR = gl.getUniformLocation(prog, 'r');
  var uT = gl.getUniformLocation(prog, 't');

  function resize() {
    var dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    var w = Math.floor(window.innerWidth * dpr), h = Math.floor(window.innerHeight * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    gl.viewport(0, 0, w, h);
    gl.uniform2f(uR, w, h);
  }

  var raf = 0, start = performance.now(), elapsed = 0;
  function draw(time) { gl.uniform1f(uT, time); gl.drawArrays(gl.TRIANGLES, 0, 3); }
  function loop(now) {
    elapsed = (now - start) / 1000;
    draw(elapsed + 20);
    raf = requestAnimationFrame(loop);
  }
  function play() {
    cancelAnimationFrame(raf);
    if (reduce.matches || document.hidden) { draw(elapsed + 20); return; }
    start = performance.now() - elapsed * 1000;
    raf = requestAnimationFrame(loop);
  }
  resize(); play();
  window.addEventListener('resize', function () { resize(); if (reduce.matches) draw(elapsed + 20); });
  document.addEventListener('visibilitychange', function () { if (document.hidden) cancelAnimationFrame(raf); else play(); });
  if (reduce.addEventListener) reduce.addEventListener('change', play);
  canvas.addEventListener('webglcontextlost', function (e) { e.preventDefault(); cancelAnimationFrame(raf); canvas.style.display = 'none'; });
})();
