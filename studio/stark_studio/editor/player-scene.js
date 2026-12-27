import * as T from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';

// Coordinates in step paths are absolute world-space metre OFFSETS, not CAD local lengths.
function curve(points) {
  if (!Array.isArray(points) || points.length<2 || points.some(v=>!Array.isArray(v)||v.length!==3||!v.every(Number.isFinite))) return null;
  const vectors = points.map(v=>new T.Vector3(...v)), ends=[0];
  for(let i=1;i<vectors.length;i++) ends.push(ends[i-1]+vectors[i].distanceTo(vectors[i-1]));
  return ends.at(-1)>0 ? {vectors,ends} : null;
}
function offset(c,t){
  const d=t*c.ends.at(-1); let i=1;
  while(i<c.ends.length-1 && c.ends[i]<d) i++;
  const a=c.ends[i-1], b=c.ends[i];
  return c.vectors[i-1].clone().lerp(c.vectors[i],b===a?1:(d-a)/(b-a));
}
export async function makeScene(box,url,project) {
  const renderer=new T.WebGLRenderer({antialias:true});
  let controls, observer, frame=0, stopped=false;
  const scene=new T.Scene(),cam=new T.PerspectiveCamera(38,1,.001,100);
  function clean(){
    if(stopped)return; stopped=true; cancelAnimationFrame(frame); observer?.disconnect(); controls?.dispose();
    const gs=new Set(),ms=new Set(); scene.traverse(o=>{if(o.isMesh){gs.add(o.geometry);for(const m of [].concat(o.material))ms.add(m);}});
    gs.forEach(g=>g.dispose());ms.forEach(m=>m.dispose());renderer.dispose(); renderer.domElement.remove();
  }
  try {
    const r=await fetch(url); if(!r.ok) throw Error('model');
    const manager=new T.LoadingManager();
    // Server-generated GLB has no external references. Never dereference an imported URI.
    manager.setURLModifier(u=>{if(u.startsWith('blob:'))return u;throw Error('external resource');});
    const root=(await new GLTFLoader(manager).parseAsync(await r.arrayBuffer(),'')).scene;
    scene.add(root); root.updateMatrixWorld(true);
    const bounds=new T.Box3().setFromObject(root), center=bounds.getCenter(new T.Vector3());
    const radius=bounds.getSize(new T.Vector3()).length()/2;
    if(!(radius>0) || !Number.isFinite(radius))throw Error('empty');
    const steps=new Map();
    project.steps.forEach((s,i)=>{
      for(const id of s.parts)steps.set(id,{i,fast:false,path:curve(s.partPaths?.[id] ?? (s.parts.length===1 ? s.insertPath : null))});
      for(const f of s.fasteners||[]) for(const id of f.partIds)steps.set(id,{i,fast:true,path:curve(f.partPaths?.[id])});
    });
    const nodes=project.parts.map(p=>{
      const o=root.getObjectByName(p.id), st=steps.get(p.id);
      if(!o || !st)throw Error('missing part');
      const mats=[];o.traverse(m=>{if(m.isMesh){m.material=m.material.clone();mats.push(m.material);}});
      return {...st,obj:o,mats,fast:st.fast || (p.tags || []).includes('fastener'),base:o.position.clone(),inv:new T.Matrix3().setFromMatrix4(o.parent.matrixWorld.clone().invert())};
    });
    renderer.setClearColor(0x242c35); renderer.setPixelRatio(Math.min(devicePixelRatio,2)); box.append(renderer.domElement);
    renderer.domElement.setAttribute('aria-label','3D-модель: перетащите для вращения, прокрутите для масштаба');
    controls=new OrbitControls(cam,renderer.domElement); controls.enableDamping=false;
    scene.add(new T.HemisphereLight(0xffffff,0x677080,2));
    const light=new T.DirectionalLight(0xffffff,2.5);light.position.set(2,4,2);scene.add(light);
    let active=[],started=null;
    function draw(t) {
      frame=0; if(stopped)return;
      if(started!==null) {
        const k=Math.min(1,Math.max(0,(t-started)/1500));
        for(const n of active){n.obj.position.copy(n.base);if(n.path && k<1)n.obj.position.add(offset(n.path,k).applyMatrix3(n.inv));}
        if(k<1) invalidate(); else started=null;
      }
      renderer.render(scene,cam);
    }
    function invalidate(){if(!stopped && !frame)frame=requestAnimationFrame(draw);}
    controls.addEventListener('change',invalidate);
    function reset(){
      const half=T.MathUtils.degToRad(cam.fov/2), angle=Math.min(half,Math.atan(Math.tan(half)*cam.aspect));
      cam.position.copy(center).add(new T.Vector3(1,.8,1.25).normalize().multiplyScalar(radius*1.12/Math.sin(angle)));
      cam.near=radius/200;cam.far=radius*200;cam.updateProjectionMatrix(); controls.target.copy(center);controls.update();invalidate();
    }
    function resize(){const w=box.clientWidth,h=box.clientHeight;if(!w||!h)return;renderer.setSize(w,h,false);cam.aspect=w/h;cam.updateProjectionMatrix();invalidate();}
    resize();reset();observer=new ResizeObserver(resize);observer.observe(box);
    // A restored back-forward-cache document must retain its viewer.
    addEventListener('pagehide',e=>{if(!e.persisted)clean();},{once:true});
    return {reset,canReplay:()=>active.some(n=>n.path),replay(){started=performance.now();invalidate();},select(i,isolated){
      started=null;active=[];
      for(const n of nodes){
        const cur=i===n.i; n.obj.position.copy(n.base);n.obj.visible=cur || (!isolated && n.i<i);
        for(const m of n.mats)m.color.setHex(cur?(n.fast?0xff902a:0x52d1f5):0x8f9aaa);
        if(cur)active.push(n);
      }
      invalidate();
    }};
  } catch(e){clean();throw e;}
}
