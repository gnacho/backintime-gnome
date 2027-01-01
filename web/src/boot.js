{
document.documentElement.classList.add('js');
// The root is the English page. Someone arriving there for the first time is
// taken to their own language, unless they already chose one or are coming
// from another page of this site.
const PAGES=/*pages*/{};
let chosen=null;
try{chosen=localStorage.getItem('lang')}catch{}
if(location.pathname==='/'&&!document.referrer.startsWith(location.origin)){
const near={ca:'es',gl:'es',eu:'es'};
const find=l=>{const s=l.toLowerCase(),b=s.split('-')[0];return PAGES[s]??PAGES[b]??PAGES[near[b]]};
let to;
for(const l of chosen?[chosen]:navigator.languages||[navigator.language]){to=find(l);if(to)break}
if(to&&to!=='/')location.replace(to+location.hash);
}
}
