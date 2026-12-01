'use strict';
// Orthographic 3D renderer: world coordinates, orbit, depth sorting and hit tests.
window.WarehouseScene = class {
 constructor(canvas, data, options) {this.canvas=canvas;this.data=data;this.options=options;this.angle=options.angle??-.63;this.zoom=options.zoom??1;this.hits=[];this.bind();this.draw();}
 bind(){const c=this.canvas;let start=null,moved=false;
  c.onpointerdown=e=>{start=[e.clientX,e.clientY,this.angle];moved=false;c.setPointerCapture(e.pointerId)};
  c.onpointermove=e=>{if(start){if(Math.abs(e.clientX-start[0])>4)moved=true;this.angle=start[2]+(e.clientX-start[0])*.006;this.draw()}};
  c.onpointerup=e=>{if(!moved){const r=c.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;const hit=[...this.hits].reverse().find(h=>this.inside(x,y,h.poly));if(hit)this.options.select(hit.slot)}start=null;this.options.view?.(this.angle,this.zoom)};
  c.onwheel=e=>{e.preventDefault();this.zoom=Math.min(2,Math.max(.6,this.zoom-e.deltaY*.001));this.draw();this.options.view?.(this.angle,this.zoom)};
 }
 inside(x,y,poly){let hit=false;for(let i=0,j=poly.length-1;i<poly.length;j=i++){let a=poly[i],b=poly[j];if((a[1]>y)!==(b[1]>y)&&x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])hit=!hit}return hit}
 draw(){const c=this.canvas,r=c.getBoundingClientRect(),dpr=window.devicePixelRatio||1;c.width=r.width*dpr;c.height=r.height*dpr;const ctx=c.getContext('2d');ctx.scale(dpr,dpr);const w=r.width,h=r.height;ctx.fillStyle='#102b2c';ctx.fillRect(0,0,w,h);
  const scale=Math.min(w/19,h/15)*this.zoom,co=Math.cos(this.angle),si=Math.sin(this.angle);
  const project=(x,y,z=0)=>{x-=4.5;y-=6;return [w*.5+(x*co-y*si)*scale,h*.61+(x*si+y*co)*scale*.48-z*scale*.78]};
  const polygon=(points,fill,stroke)=>{ctx.beginPath();points.forEach((p,i)=>i?ctx.lineTo(...p):ctx.moveTo(...p));ctx.closePath();if(fill){ctx.fillStyle=fill;ctx.fill()}if(stroke){ctx.strokeStyle=stroke;ctx.lineWidth=.6;ctx.stroke()}};
  polygon([[-1,-1],[11,-1],[11,12.5],[-1,12.5]].map(p=>project(...p)),'#19393a','#40605e');
  for(let x=-1;x<=11;x++){ctx.beginPath();ctx.moveTo(...project(x,-1));ctx.lineTo(...project(x,12.5));ctx.strokeStyle='#234344';ctx.stroke()}
  for(let y=-1;y<=12;y++){ctx.beginPath();ctx.moveTo(...project(-1,y));ctx.lineTo(...project(11,y));ctx.strokeStyle='#234344';ctx.stroke()}
  const text=(text,x,y,z,color='#b8d2cb',size=12)=>{ctx.fillStyle=color;ctx.font=`600 ${size}px system-ui`;ctx.textAlign='center';ctx.fillText(text,...project(x,y,z))};
  if(this.options.route?.length){ctx.beginPath();this.options.route.forEach((p,i)=>{const q=project(p[0],p[1],.05);i?ctx.lineTo(...q):ctx.moveTo(...q)});ctx.strokeStyle='#b6f478';ctx.lineWidth=3;ctx.setLineDash([7,5]);ctx.stroke();ctx.setLineDash([])}
  const objects=[],occupied=new Map(this.data.products.filter(p=>p.location).map(p=>[p.location,p]));
  const addBox=(x,y,z,sx,sy,sz,color,slot)=>objects.push({x,y,z,sx,sy,sz,color,slot,depth:(x*si+y*co)+z*.01});
  for(const rack of this.data.layout.objects.filter(r=>/^R[1-4]$/.test(r.name))){
   for(let bay=0;bay<=rack.sx;bay++){for(const yy of [-.5,.5])addBox(rack.x+bay,rack.y+yy,0,.045,.045,5.5,'#73a29d')}
   for(let l=0;l<=5;l++)addBox(rack.x,rack.y-.5,l*1.1,rack.sx,1,.045,l<3?'#829f79':'#4a716e');
   text(rack.name,rack.x+rack.sx/2,rack.y,5.9,'#e1eee7',14);
  }
  for(const s of this.data.slots){const p=occupied.get(s.code);if(!p)continue;let color=p.abc==='A'?'#afd76c':p.abc==='B'?'#64b3b4':'#a0aebc';if(p.wms_committed)color='#e7b563';if(p.five_s&&p.five_s.status!=='restored')color='#b48aaa';if(this.options.selected===s.code)color='#f7fcea';addBox(s.x-.125,s.y-.38,s.z-.42,.25,.76,.84,color,s)}
  const mesa=this.data.layout.objects.find(o=>o.name==='Mesa_Packing');if(mesa){addBox(mesa.x-.5,mesa.y-1,0,mesa.sx,mesa.sy,mesa.sz,'#d8bc83');text('PACKING',mesa.x,mesa.y,1.4,'#f6e2ba')}
  const despacho=this.data.layout.objects.find(o=>o.name==='Zona_Despacho');if(despacho){addBox(despacho.x,despacho.y,0,despacho.sx,despacho.sy,.05,'#376766');text('DESPACHO',despacho.x+1,despacho.y+.7,.1)}
  this.hits=[];
  const tint=(hex,m)=>'#'+hex.slice(1).match(/../g).map(v=>Math.min(255,Math.round(parseInt(v,16)*m)).toString(16).padStart(2,'0')).join('');
  for(const o of objects.sort((a,b)=>a.depth-b.depth)){
   const {x,y,z,sx,sy,sz}=o,P=(dx,dy,dz)=>project(x+dx,y+dy,z+dz);
   const faces=[{v:[[0,0,0],[sx,0,0],[sx,0,sz],[0,0,sz]],m:.74},{v:[[sx,0,0],[sx,sy,0],[sx,sy,sz],[sx,0,sz]],m:.88},{v:[[0,sy,0],[0,0,0],[0,0,sz],[0,sy,sz]],m:.8},{v:[[sx,sy,0],[0,sy,0],[0,sy,sz],[sx,sy,sz]],m:.9}];
   const visible=faces.filter((f,i)=>[co<0,si>0,si<0,co>0][i]);visible.push({v:[[0,0,sz],[sx,0,sz],[sx,sy,sz],[0,sy,sz]],m:1.08});
   for(const f of visible){const poly=f.v.map(p=>P(...p));polygon(poly,tint(o.color,f.m),'#173b39');if(o.slot)this.hits.push({slot:o.slot,poly})}
  }
  for(const rack of this.data.layout.objects.filter(r=>/^R[1-4]$/.test(r.name)))text(rack.name,rack.x+rack.sx/2,rack.y,5.9,'#e1eee7',14);
  const selected=this.data.slots.find(s=>s.code===this.options.selected);if(selected){const p=project(selected.x,selected.y,selected.z+.65);ctx.beginPath();ctx.arc(p[0],p[1],7,0,Math.PI*2);ctx.strokeStyle='#fff';ctx.lineWidth=2;ctx.stroke()}
  for(const door of this.data.layout.objects.filter(o=>o.name.startsWith('Puerta')||o.name==='Porton'))text(door.name.replaceAll('_',' ').toUpperCase(),door.x,door.y,.15,'#7fa4a1',10);
  ctx.textAlign='left';ctx.fillStyle='#a6c6be';ctx.font='12px system-ui';ctx.fillText('Arrastra para girar · Rueda para acercar · Selecciona un producto',20,h-20);
 }
};
