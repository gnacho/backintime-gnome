{
// Texts come from the page, in its own language: the key is the Spanish original
const TX=JSON.parse(document.getElementById('i18n').textContent),LANG=document.documentElement.lang,
tr=(t,v={})=>(TX[t]??t).replace(/\{(\w+)\}/g,(m,k)=>v[k]??m),
$=i=>document.getElementById(i),pic=n=>`<svg viewBox="0 0 160 120" aria-hidden="true"><use href="#${n}"/></svg>`,L=n=>'<i></i>'.repeat(n),
ph=(n,c)=>['print',pic(n)+`<b>${tr(c)}</b>`],sh=(t,n)=>['sheet',tr(t)+L(n)];

// Language menu: remember an explicit choice, close on Escape or outside click
$('lang').addEventListener('click',e=>{const a=e.target.closest('a');if(a)try{localStorage.setItem('lang',a.hreflang)}catch{}});
addEventListener('keydown',e=>{if(e.key==='Escape'&&$('lang').open){$('lang').open=false;$('lang').firstElementChild.focus()}});
addEventListener('click',e=>{if(!$('lang').contains(e.target))$('lang').open=false});

$('scene').innerHTML=[[ph('tranvia','Lisboa, 2019'),330,-210,6],[sh('Propuesta, martes',6),-290,190,-5],[ph('dibujo','Su primer dibujo'),300,230,-7],[ph('playa','El último día de playa'),-250,-250,5],[sh('Carta a Marta',7),430,20,4],[ph('cumple','Cumplir 30'),60,300,-4],[ph('monte','La acampada'),120,-310,-6],[ph('gato','Nube, en su ventana'),-370,-20,7],[sh('Tesis, capítulo 4',6),390,-120,-3],[ph('playa','Verano en Cádiz'),230,330,5]]
.map(([[c,h],x,y,r],i)=>`<div class="fly ${c}" style="--x:${x}px;--y:${y}px;--r:${r}deg;--i:${i};--z:${-2800+i*310}px">${h}</div>`).join('');
$('tiles').innerHTML=Array.from({length:12},(_,n)=>{const x=n%4,y=n/4|0;return`<svg viewBox="${x*40} ${y*40} 40 40" style="--n:${(n*5)%12};--tx:${(x-1.5)*90}px;--ty:${(y-1)*100+40}px;--tr:${(n%2?1:-1)*(40+n*9)}deg"><use href="#tranvia" width="160" height="120"/></svg>`}).join('');
$('deck').innerHTML=[['Viernes, 18:40',5,9],['Jueves, 12:05',3,8],['Martes, 20:16',2,8],['Martes, 09:30',4,7],['Lunes, 10:12',1,5]].map(([d,k,n],i)=>`<div class="sheet" style="--i:${i}"><small>${tr(d)}</small>${tr('Propuesta para el ayuntamiento')}${Array.from({length:n},(_,j)=>`<i${j===k?' class="k"':''}></i>`).join('')}</div>`).join('');
const wave=`<svg viewBox="0 0 190 60" aria-hidden="true">${Array.from({length:24},(_,i)=>{const h=8+Math.abs(Math.sin(i*1.7)*Math.cos(i*.45))*46;return`<rect x="${i*8}" y="${30-h/2}" width="4" height="${h}" rx="2" fill="#e0558f"/>`}).join('')}</svg>`,
belt=[ph('gato','Nube, en su ventana'),['sheet',tr('Croquetas: la bechamel, sin prisa. Y nuez moscada, pero poca.')+`<b>${tr('receta-abuela.txt')}</b>`],ph('dibujo','Su primer dibujo'),['sheet',wave+`<b>${tr('nota-de-voz.ogg')}</b>`],ph('cumple','Cumplir 30'),['sheet',tr('Querida Marta: te escribo desde el tren, que va con retraso.')+`<b>${tr('carta-marta.odt')}</b>`],ph('monte','La acampada'),ph('playa','El último día de playa')].map(([c,h],i)=>`<div class="${c}" style="--r:${[-2,1.5,2,-1.5][i%4]}deg">${h}</div>`).join('');
$('belt').innerHTML=belt+belt.replaceAll('<div ','<div aria-hidden="true" ');
// Without motion the belt scrolls by hand, so the keyboard has to reach it
if(matchMedia('(prefers-reduced-motion:reduce)').matches)$('belt').parentElement.tabIndex=0;
$('pause').addEventListener('click',()=>{const s=document.documentElement.classList.toggle('still');$('pause').textContent=tr(s?'Reanudar animaciones':'Pausar animaciones')});

// Dates and "5 days ago" are worded by the browser in the language of the page
const REL=new Intl.RelativeTimeFormat(LANG,{numeric:'always'}),
DAY=new Intl.DateTimeFormat(LANG==='en'?'en-GB':LANG,{weekday:'long',day:'numeric',month:'long'}),
day=n=>{const d=new Date();d.setDate(d.getDate()-n);return DAY.format(d).replace(LANG==='es'?',':'','')},
P=[{n:9,get d(){return day(9)},h:'09:00',f:[['playa','playa.jpg'],['','carta-marta.odt','c']]},{n:5,get d(){return day(5)},h:'20:16',f:[['tranvia','lisboa.jpg','d'],['playa','playa.jpg'],['','carta-marta.odt','c']]},{n:2,get d(){return day(2)},h:'09:00',f:[['cumple','cumple.jpg'],['playa','playa.jpg'],['','carta-marta.odt','c']]},{d:tr('Ahora'),f:[['cumple','cumple.jpg'],['playa','playa.jpg'],['','carta-marta.odt']]}],
B={c:`<em>${tr('Cambió después')}</em>`,d:`<em class="d">${tr('Se borró después')}</em>`};let timer=0;
function draw(){const k=+$('t').value,p=P[k],now=k===3;$('probar').classList.toggle('now',now);$('when').textContent=now?p.d:p.d+' · '+p.h;$('pos').textContent=now?tr('Tus archivos, hoy'):tr('{rel}, punto {k} de 3',{rel:REL.format(-p.n,'day'),k:k+1});$('t').setAttribute('aria-valuetext',p.d);
$('view').innerHTML=`<h3>${p.d}</h3><p>${now?tr('Así está tu carpeta Recuerdos'):tr('Así estaba tu carpeta Recuerdos a las {h}',{h:p.h})}</p><div class="files">${p.f.map(([s,n,b],i)=>`<button type="button" data-f="${n}" aria-pressed="false" style="--n:${i}">${s?pic(s):`<span class="doc">${L(5)}</span>`}${tr(n)}${B[b]||''}</button>`).join('')}</div><div class="act" id="act">${tr(now?'¿Echas algo en falta? Retrocede en la línea de tiempo.':'Elige un archivo para traerlo de vuelta.')}</div>`}
function stop(){clearInterval(timer);timer=0}
$('track').insertAdjacentHTML('afterbegin',[0,1,2,3].map(i=>`<span style="left:calc(14px + (100% - 28px)*${i/3} - 1px)"></span>`).join(''));
$('t').addEventListener('input',()=>{stop();draw()});$('back').addEventListener('click',()=>{stop();$('t').value=3;draw()});
$('play').addEventListener('click',()=>{if(timer)return stop();$('t').value=0;draw();timer=setInterval(()=>{$('t').value=+$('t').value+1;draw();if(+$('t').value===3)stop()},1900)});
$('view').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;stop();const k=+$('t').value;
if(b.dataset.f){document.querySelectorAll('.files button').forEach(x=>x.setAttribute('aria-pressed',x===b));if(k<3)$('act').innerHTML=`<button type="button" class="btn" data-r="${b.dataset.f}">${tr('Recuperar {f}',{f:tr(b.dataset.f)})}</button>`}
else{const n=b.dataset.r,o=P[k].f.find(x=>x[1]===n),w=P[3].f;if(!w.some(x=>x[1]===n))w.unshift([o[0],n]);$('act').textContent=tr('{f} ha vuelto, como estaba el {d}.',{f:tr(n),d:P[k].d})}});
draw();

// Without JavaScript the panels are a plain list; here they become tabs
const panels=[...document.querySelectorAll('[role=tabpanel]')];
$('tabs').innerHTML=panels.map((p,i)=>`<button type="button" role="tab" id="tab${i}" aria-controls="p${i}">${p.querySelector('h3').textContent}</button>`).join('');const tb=[...$('tabs').children];
function tab(i,f){tb.forEach((b,j)=>{b.setAttribute('aria-selected',i===j);b.tabIndex=i===j?0:-1;panels[j].hidden=i!==j});if(f)tb[i].focus()}
tb.forEach((b,i)=>{panels[i].setAttribute('aria-labelledby','tab'+i);b.addEventListener('click',()=>tab(i));b.addEventListener('keydown',e=>{const d={ArrowRight:1,ArrowLeft:-1}[e.key];if(d)tab((i+d+tb.length)%tb.length,1)})});
tab(0);
document.querySelector('.tabs').addEventListener('click',async e=>{const b=e.target.closest('.c');if(!b)return;const c=b.previousElementSibling;try{await navigator.clipboard.writeText(c.textContent);b.textContent=tr('Copiado')}catch{getSelection().selectAllChildren(c);b.textContent=tr('Seleccionado')}setTimeout(()=>b.textContent=tr('Copiar'),1800)});
}
