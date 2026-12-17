"use client";

import { useEffect, useRef } from "react";

// Grain shader background (ported from web/shader.js): black to grey fbm blobs with film grain.
// Fallbacks: the CSS gradient under it shows when WebGL is missing, fails to compile or loses its context;
// DPR is capped at 1.5; it pauses while the tab is hidden; reduced motion draws one still frame.

const VS = "attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}";
const FS = [
  "precision mediump float;",
  "uniform vec2 r;uniform float t;",
  "float h(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}",
  "float n(vec2 p){vec2 i=floor(p),f=fract(p);vec2 u=f*f*(3.-2.*f);",
  " return mix(mix(h(i),h(i+vec2(1,0)),u.x),mix(h(i+vec2(0,1)),h(i+vec2(1,1)),u.x),u.y);}",
  "float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<5;i++){v+=a*n(p);p=p*2.02+vec2(1.7,9.2);a*=.5;}return v;}",
  "void main(){",
  " vec2 uv=gl_FragCoord.xy/r;",
  " vec2 q=(gl_FragCoord.xy-.5*r)/min(r.x,r.y);",
  " float s=t*.035;",
  " vec2 w=vec2(fbm(q*1.2+vec2(s,-s*.7)),fbm(q*1.2+vec2(-s*.6,s)+5.2));",
  " float f=fbm(q*1.1+w*1.6+vec2(s*.4,0.));",
  // two drifting soft blobs
  " vec2 b1=vec2(.35*sin(s*1.3)+.25,.18*cos(s*1.1)+.12);",
  " vec2 b2=vec2(-.4*cos(s*.9)-.15,-.22*sin(s*1.2)-.1);",
  " float m=smoothstep(.95,0.,length(q-b1))*.75+smoothstep(.8,0.,length(q-b2))*.5;",
  " float v=m*(.55+.65*f);",
  // vignette + darker top
  " float vig=smoothstep(1.15,.2,length((uv-vec2(.5,.45))*vec2(1.1,1.3)));",
  " v*=vig*mix(.55,1.,smoothstep(1.,.35,uv.y));",
  " vec3 c=mix(vec3(.02),vec3(.415),clamp(v,0.,1.));",
  // film grain
  " float g=h(gl_FragCoord.xy+fract(t*7.13)*vec2(311.7,183.3))-.5;",
  " c+=g*.075;",
  " gl_FragColor=vec4(c,1.);",
  "}",
].join("\n");

const DPR_CAP = 1.5;
const T_OFFSET = 20; // start mid-drift so the first frame is not the blobs' rest pose

function compile(gl: WebGLRenderingContext, type: number, src: string): WebGLShader {
  const sh = gl.createShader(type);
  if (!sh) throw new Error("shader");
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh) || "compile");
  return sh;
}

export default function GrainBackground() {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    // Hide the canvas so the CSS gradient behind it shows.
    const fail = () => {
      canvas.style.display = "none";
    };
    const gl = canvas.getContext("webgl", { antialias: false, alpha: false, powerPreference: "low-power" });
    if (!gl) return fail();

    let prog: WebGLProgram | null;
    try {
      prog = gl.createProgram();
      if (!prog) throw new Error("program");
      gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VS));
      gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, FS));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error("link");
    } catch {
      return fail();
    }
    gl.useProgram(prog);

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const uR = gl.getUniformLocation(prog, "r");
    const uT = gl.getUniformLocation(prog, "t");

    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    let raf = 0;
    let start = performance.now();
    let elapsed = 0;
    let lost = false;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, DPR_CAP);
      const w = Math.floor(window.innerWidth * dpr);
      const h = Math.floor(window.innerHeight * dpr);
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      gl.viewport(0, 0, w, h);
      gl.uniform2f(uR, w, h);
    };
    const draw = (time: number) => {
      gl.uniform1f(uT, time);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    const loop = (now: number) => {
      elapsed = (now - start) / 1000;
      draw(elapsed + T_OFFSET);
      raf = requestAnimationFrame(loop);
    };
    const play = () => {
      cancelAnimationFrame(raf);
      if (lost) return;
      if (reduce.matches || document.hidden) {
        draw(elapsed + T_OFFSET);
        return;
      }
      start = performance.now() - elapsed * 1000;
      raf = requestAnimationFrame(loop);
    };
    const onResize = () => {
      if (lost) return;
      resize();
      if (reduce.matches) draw(elapsed + T_OFFSET);
    };
    const onVisibility = () => {
      if (document.hidden) cancelAnimationFrame(raf);
      else play();
    };
    const onLost = (e: Event) => {
      e.preventDefault();
      lost = true;
      cancelAnimationFrame(raf);
      fail();
    };

    resize();
    play();
    window.addEventListener("resize", onResize);
    document.addEventListener("visibilitychange", onVisibility);
    reduce.addEventListener("change", play);
    canvas.addEventListener("webglcontextlost", onLost);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      document.removeEventListener("visibilitychange", onVisibility);
      reduce.removeEventListener("change", play);
      canvas.removeEventListener("webglcontextlost", onLost);
    };
  }, []);

  return (
    <>
      <div className="bg-fallback" aria-hidden="true" />
      <canvas id="shader" ref={ref} aria-hidden="true" />
    </>
  );
}
