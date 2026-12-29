'use strict';
const $=s=>document.querySelector(s);
/* كل النصوص تُضاف كنص عادي، فلا يمكن حقن HTML */
function h(tag,attrs,...kids){const e=document.createElement(tag);for(const[k,v]of Object.entries(attrs||{})){
  if(v==null||v===false)continue;if(k.startsWith('on'))e.addEventListener(k.slice(2),v);else if(k in e&&k!=='list')e[k]=v;else e.setAttribute(k,v)}
  e.append(...kids.flat().filter(x=>x!=null&&x!==false));return e}
const store={get(k,d){try{return JSON.parse(localStorage.getItem('mahal.'+k))??d}catch{return d}},
  set(k,v){try{localStorage.setItem('mahal.'+k,JSON.stringify(v));return true}catch{return false}}};
const uuid=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
let user=null, data=store.get('catalog',{products:[],customers:[],settings:{shop:'محل',currency:'درهم',quick:true,margin:15}}), tab='sell', cart=[], stream=null;
const num=n=>Number(n).toLocaleString('en-US',{maximumFractionDigits:2,minimumFractionDigits:2});
const cash=n=>h('span',{className:'num'},num(n)+' '+data.settings.currency);
const toNum=v=>Number(String(v).trim().replace(/[٠-٩]/g,d=>'٠١٢٣٤٥٦٧٨٩'.indexOf(d)).replace(/[,٫]/,'.'));
const latin=v=>String(v).replace(/[٠-٩]/g,d=>'٠١٢٣٤٥٦٧٨٩'.indexOf(d)).trim();
function toast(msg,bad){const t=$('#toast');t.textContent=msg;t.className=bad?'bad':'';t.hidden=false;clearTimeout(t.timer);t.timer=setTimeout(()=>t.hidden=true,bad?5000:2500)}

async function api(path,body){
  let r;
  try{r=await fetch(path,body?{method:'POST',headers:{'Content-Type':'application/json','X-Mahal':'1'},body:JSON.stringify(body)}:{})}
  catch{const e=new Error('لا يوجد اتصال بالخادم');e.offline=true;throw e}
  const j=await r.json().catch(()=>({error:'رد غير مفهوم من الخادم'}));
  if(!r.ok){const e=new Error(j.error||'خطأ');e.status=r.status;if(r.status===401&&user&&path!=='/api/login'){user=null;store.set('user',null);start()}throw e}
  return j}
/* ينفذ الإجراء ويعرض الخطأ، ويمنع النقر المزدوج */
let busy=false;
async function act(fn){if(busy)return;busy=true;try{await fn()}catch(e){toast(e.message,true)}finally{busy=false}}

/* ---------- العمل بدون إنترنت ---------- */
const queue=()=>store.get('queue',[]);
function netNote(offline){const mine=queue().filter(q=>q.user===user?.id), n=mine.filter(q=>!q.error).length, bad=mine.length-n, el=$('#net');
  const parts=[];if(offline)parts.push('بدون اتصال');if(n)parts.push(`${n} عملية تنتظر الإرسال`);if(bad)parts.push(`${bad} عملية رفضها الخادم (انظر الإعدادات)`);
  el.textContent=parts.join('، ');el.hidden=!parts.length}
let syncing=false;
async function sync(){if(syncing||!user)return;syncing=true;let off=!navigator.onLine,sent=0;
  try{for(const item of queue()){if(item.user!==user.id||item.error)continue;
      try{await api(item.path,item.body);store.set('queue',queue().filter(q=>q.body.uuid!==item.body.uuid));sent++}
      catch(e){if(e.offline){off=true;break}if(e.status===401||e.status>=500||e.status===429)break;
        store.set('queue',queue().map(q=>q.body.uuid===item.body.uuid?{...q,error:e.message}:q))}}
    if(sent&&!off)await load()}catch{}finally{syncing=false;netNote(off)}}
/* تُحفظ العملية في الجهاز أولاً ثم تُرسل، فلا تضيع إن انقطع الاتصال */
async function record(path,body,label){
  if(!store.set('queue',[...queue(),{path,body,user:user.id,label}]))throw new Error('ذاكرة الجهاز ممتلئة. لم تُحفظ العملية');
  await sync();
  const left=queue().find(q=>q.body.uuid===body.uuid);
  if(left?.error){store.set('queue',queue().filter(q=>q.body.uuid!==body.uuid));netNote(false);throw new Error(left.error)}
  return !left}
async function load(){data=await api('/api/catalog');store.set('catalog',data);$('#shop').textContent=data.settings.shop;document.title=data.settings.shop}

/* ---------- الدخول ---------- */
function field(label,attrs){return h('label',null,label,h('input',attrs))}
function form(title,fields,button,submit){const f=h('form',{className:'form',noValidate:true,onsubmit:e=>{e.preventDefault();act(()=>submit(Object.fromEntries(new FormData(f)),f))}},h('h2',null,title),fields,h('button',{className:'go',type:'submit'},button));return f}
async function start(){
  stopCamera();$('#box').close();let s;
  try{s=await api('/api/state')}catch(e){const saved=store.get('user');if(e.offline&&saved){user=saved;return enter(true)}$('#view').replaceChildren(h('p',null,e.message+'. شغّل الخادم ثم أعد تحميل الصفحة.'));return}
  if(s.user){user=s.user;store.set('user',user);return enter(false)}
  user=null;cart=[];$('#tabs').hidden=true;$('#who').hidden=true;$('#net').hidden=true;
  const login=async v=>{await api(s.setup?'/api/setup':'/api/login',v);tab='sell';await start()};
  $('#view').replaceChildren(s.setup?form('إعداد المحل لأول مرة',[field('رمز الإعداد (يظهر في نافذة الخادم)',{name:'code',inputMode:'numeric',autocomplete:'off'}),field('اسم المحل',{name:'shop',maxLength:40}),field('اسمك',{name:'name',maxLength:30,autocomplete:'username'}),field('كلمة السر (6 على الأقل)',{name:'password',type:'password',autocomplete:'new-password'})],'إنشاء المحل',login)
    :form('الدخول',[field('الاسم',{name:'name',autocomplete:'username'}),field('كلمة السر',{name:'password',type:'password',autocomplete:'current-password'})],'دخول',login))}
async function enter(offline){
  if(!offline){try{await load()}catch(e){if(!e.offline)throw e;offline=true}}
  $('#shop').textContent=data.settings.shop;const w=$('#who');w.hidden=false;w.textContent=user.name+': خروج';
  w.onclick=()=>act(async()=>{if(queue().some(q=>q.user===user.id)&&!confirm('توجد عمليات لم تُرسل بعد. ستبقى في هذا الجهاز حتى تدخل من جديد. الخروج؟'))return;
    await api('/api/logout',{});store.set('user',null);store.set('catalog',{products:[],customers:[],settings:data.settings});data=store.get('catalog');user=null;await start()});
  const tabs=[['sell','البيع'],['today','السجل'],['debt','الكريدي']];
  if(user.role==='owner')tabs.push(['goods','السلع'],['costs','المصاريف'],['profit','الأرباح'],['more','الإعدادات']);else tabs.push(['more','حسابي']);
  const nav=$('#tabs');nav.hidden=false;nav.replaceChildren(...tabs.map(([k,n])=>h('button',{type:'button',className:'tab',id:'tab-'+k,onclick:()=>show(k)},n)));
  netNote(offline);show(tab);sync()}
function show(k){tab=k;stopCamera();document.querySelectorAll('.tab').forEach(b=>b.id==='tab-'+k?b.setAttribute('aria-current','page'):b.removeAttribute('aria-current'));
  $('#view').replaceChildren();Promise.resolve(views[k]()).catch(e=>{if(tab===k)$('#view').replaceChildren(h('p',null,e.offline?'هذه الصفحة تحتاج إلى اتصال بالخادم.':e.message))})}

/* ---------- البيع ---------- */
function dialog(...kids){const d=$('#box');d.replaceChildren(...kids,h('button',{type:'button',className:'link',onclick:()=>d.close()},'إغلاق'));if(!d.open)d.showModal()}
$('#box').addEventListener('close',e=>{stopCamera();if(!e.target.open)e.target.replaceChildren()});
function addToCart(p){const l=cart.find(x=>x.p.id===p.id);
  if(p.unit==='kg'){dialog(form(p.name,[field('الوزن بالكيلو (مثلاً 0.5)',{name:'qty',inputMode:'decimal',autofocus:true,value:l?l.qty:''})],'أضف إلى السلة',v=>{const q=toNum(v.qty);if(!(q>=0.001&&q<=10000))throw new Error('اكتب وزناً صحيحاً');l?l.qty=q:cart.push({p,qty:q});$('#box').close();drawCart()}));return}
  if(l)l.qty=Math.min(10000,l.qty+1);else cart.push({p,qty:1});drawCart()}
function byCode(code){const p=data.products.find(x=>x.code===latin(code));if(p){addToCart(p);toast(p.name)}else toast('لا توجد سلعة بهذا الرمز',true);return !!p}
const lineTotal=l=>Math.round(Math.round(l.p.sell*100)*l.qty)/100;
function drawCart(){const box=$('#cart');if(!box)return;const total=cart.reduce((s,l)=>s+lineTotal(l),0);
  const jump=$('#jump');jump.hidden=!cart.length;jump.textContent=`السلة (${cart.length}): ${num(total)} ${data.settings.currency}. ادفع`;
  box.replaceChildren(...cart.map((l,i)=>h('div',{className:'line'},h('span',{className:'what'},l.p.name),
      h('input',{inputMode:'decimal',value:l.qty,'aria-label':'كمية '+l.p.name,onchange:e=>{const q=toNum(e.target.value);const ok=q>0&&q<=10000&&(l.p.unit==='kg'||Number.isInteger(q));if(ok)l.qty=q;else toast('كمية غير صحيحة',true);drawCart()}}),
      cash(lineTotal(l)),h('button',{type:'button',className:'link','aria-label':'حذف '+l.p.name,onclick:()=>{cart.splice(i,1);drawCart()}},'حذف'))),
    cart.length?'':h('p',{className:'soft'},'اضغط على سلعة أو امسح رمزها.'),
    h('div',{className:'total'},h('span',null,'المجموع'),cash(total)),
    h('div',{className:'pay'},h('button',{type:'button',className:'go',id:'paycash',disabled:!cart.length,onclick:()=>checkout(null)},'بيع نقداً'),
      h('button',{type:'button',className:'debt',id:'paydebt',disabled:!cart.length,onclick:pickCustomer},'كريدي')),
    data.settings.quick?h('button',{type:'button',className:'link',onclick:quickSale},'بيع سريع بالمبلغ فقط'):'')}
function checkout(customer,quick){act(async()=>{
  const body={uuid:uuid(),ts:Math.floor(Date.now()/1000),items:quick?[]:cart.map(l=>({product_id:l.p.id,qty:l.qty,price:l.p.sell}))};
  if(quick)body.quick_amount=quick;if(customer)body.customer_id=customer.id;
  const sent=await record('/api/sale',body,quick?'بيع سريع '+quick:cart.map(l=>l.p.name).join('، '));
  if(!quick)cart=[];$('#box').close();drawCart();toast(sent?(customer?'سُجّل في دفتر '+customer.name:'تم البيع'):'حُفظ في الجهاز وسيُرسل عند عودة الاتصال')})}
function quickSale(){dialog(form('بيع سريع',[field('المبلغ',{name:'amount',inputMode:'decimal',autofocus:true}),h('p',{className:'soft'},'ربح هذا البيع تقديري. ولا يمسّ السلة الحالية.')],'سجّل البيع',v=>{const a=toNum(v.amount);if(!(a>=0.01&&a<=10000000))throw new Error('اكتب مبلغاً صحيحاً');busy=false;checkout(null,a)}))}
function newCustomer(done){dialog(form('زبون جديد',[field('الاسم',{name:'name',maxLength:40,autofocus:true}),field('الهاتف (اختياري)',{name:'phone',inputMode:'tel',maxLength:20})],'حفظ',async v=>{v.phone=latin(v.phone);const r=await api('/api/customer',v);await load();done(data.customers.find(c=>c.id===r.id))}))}
function pickCustomer(){dialog(h('h2',null,'على حساب من؟'),...data.customers.map(c=>h('div',{className:'line'},h('button',{type:'button',className:'what',onclick:()=>checkout(c)},c.name),cash(c.balance))),
  h('button',{type:'button',onclick:()=>newCustomer(c=>{busy=false;checkout(c)})},'زبون جديد'))}
function stopCamera(){stream?.getTracks().forEach(t=>t.stop());stream=null}
async function camera(){
  const det=new BarcodeDetector();const video=h('video',{autoplay:true,playsInline:true,muted:true});
  stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:'environment'}});video.srcObject=stream;dialog(h('h2',null,'وجّه الكاميرا نحو الرمز'),video);
  const mine=stream;const tick=async()=>{if(stream!==mine)return;try{const found=await det.detect(video);if(found.length){$('#box').close();stopCamera();byCode(found[0].rawValue);return}}catch{}setTimeout(tick,200)};tick()}
const views={};
views.sell=()=>{
  const shelf=h('div',{className:'shelf',id:'shelf'});
  const draw=q=>{const list=data.products.filter(p=>p.name.toLowerCase().includes(q.toLowerCase())||p.code===latin(q));
    shelf.replaceChildren(...list.slice(0,120).map(p=>h('button',{type:'button',className:'good',onclick:()=>addToCart(p)},p.photo?h('img',{src:p.photo,alt:''}):'',h('span',{className:'name'},p.name),h('span',{className:'price num'},num(p.sell)+(p.unit==='kg'?' / كلغ':'')))),
      list.length?'':h('p',null,data.products.length?'لا توجد سلعة بهذا الاسم.':'لا توجد سلع بعد. يضيفها صاحب المحل من صفحة السلع.'))};
  const search=h('input',{type:'search',id:'search',placeholder:'اكتب اسم السلعة أو امسح رمزها','aria-label':'بحث',oninput:e=>draw(e.target.value),
    onkeydown:e=>{if(e.key!=='Enter'||!e.target.value.trim())return;const q=e.target.value;const exact=data.products.some(p=>p.code===latin(q));
      const hits=data.products.filter(p=>p.name.toLowerCase().includes(q.toLowerCase()));if(exact)byCode(q);else if(hits.length===1)addToCart(hits[0]);else if(!hits.length)byCode(q);else return;e.target.value='';draw('')}});
  $('#view').replaceChildren(h('div',{className:'sell'},h('section',null,h('div',{className:'row'},search,'BarcodeDetector'in window&&navigator.mediaDevices?h('button',{type:'button',onclick:()=>camera().catch(()=>toast('تعذّر فتح الكاميرا',true))},'الكاميرا'):''),shelf),h('section',{className:'receipt',id:'cart'})),
    h('button',{type:'button',id:'jump',className:'go',onclick:()=>$('#cart').scrollIntoView({block:'start'})}));
  draw('');drawCart();
  /* يختفي الشريط عندما تظهر السلة نفسها، حتى لا يغطي أزرار الدفع */
  new IntersectionObserver(([e])=>$('#jump')?.classList.toggle('away',e.isIntersecting),{rootMargin:'0px 0px -45% 0px'}).observe($('#cart'))};

/* ---------- سجل اليوم ---------- */
let logDay=null;
views.today=async()=>{const day=logDay||iso(new Date());const r=await api('/api/sales?day='+day);if(tab!=='today')return;
  $('#view').replaceChildren(h('h2',null,'سجل المبيعات'),h('input',{type:'date',value:day,className:'form','aria-label':'اليوم',onchange:e=>{logDay=e.target.value===iso(new Date())?null:e.target.value;show('today')}}),h('p',null,'النقد من المبيعات: ',cash(r.cash)),
    h('div',{className:'ledger'},r.sales.length?r.sales.map(s=>h('div',{className:'line'+(s.voided?' void':'')},h('span',{className:'what'},s.lines.map(l=>l.name+(l.qty!==1?' × '+l.qty:'')).join('، '),h('br'),
      h('span',{className:'soft'},new Date(s.ts*1000).toLocaleTimeString('ar-MA',{hour:'2-digit',minute:'2-digit'})+'، '+s.seller+(s.customer?'، كريدي: '+s.customer:'')+(s.voided?'، ملغاة':''))),
      cash(s.total),s.voided?'':h('button',{type:'button',className:'link',onclick:()=>{if(confirm('إلغاء هذه العملية؟'))act(async()=>{await api('/api/void',{id:s.id});await load();show('today')})}},'إلغاء'))):h('p',null,'لا توجد عمليات في هذا اليوم.')),
    h('p',null,h('button',{type:'button',onclick:spoilForm},'سجّل سلعة تالفة')))};
function spoilForm(){if(!data.products.length)return toast('أضف السلع أولاً',true);
  dialog(form('سلعة تالفة',[h('label',null,'السلعة',h('select',{name:'product_id'},data.products.map(p=>h('option',{value:p.id},p.name)))),field('الكمية',{name:'qty',inputMode:'decimal'})],'سجّل',async v=>{await api('/api/spoil',{product_id:Number(v.product_id),qty:latin(v.qty)});$('#box').close();toast('سُجّلت')}))}

/* ---------- الكريدي ---------- */
views.debt=async()=>{try{await load()}catch(e){if(!e.offline)throw e}if(tab!=='debt')return;
  const total=data.customers.reduce((s,c)=>s+c.balance,0);
  $('#view').replaceChildren(h('h2',null,'دفتر الكريدي'),h('p',null,'مجموع الديون: ',cash(total)),h('p',null,h('button',{type:'button',onclick:()=>newCustomer(()=>{$('#box').close();show('debt')})},'زبون جديد')),
    h('div',{className:'ledger'},data.customers.length?[...data.customers].sort((a,b)=>b.balance-a.balance).map(c=>h('div',{className:'line'},h('button',{type:'button',className:'link what',onclick:()=>account(c)},c.name),h('span',{className:c.balance>0?'neg':''},cash(c.balance)))):h('p',null,'لا يوجد زبائن بعد.')))};
function account(c){act(async()=>{const r=await api('/api/ledger?id='+c.id);
  dialog(h('h2',null,c.name),c.phone?h('p',null,h('a',{href:'tel:'+c.phone},c.phone)):'',h('p',null,'الباقي عليه: ',cash(c.balance)),
    c.balance>0?form('تسديد',[field('المبلغ المدفوع',{name:'amount',inputMode:'decimal'})],'سجّل الدفعة',async v=>{const a=toNum(v.amount);if(!(a>0))throw new Error('اكتب مبلغاً صحيحاً');const sent=await record('/api/payment',{uuid:uuid(),customer_id:c.id,amount:a,ts:Math.floor(Date.now()/1000)},'دفعة من '+c.name);$('#box').close();toast(sent?'سُجّلت الدفعة':'حُفظت وستُرسل لاحقاً');show('debt')}):'',
    h('div',{className:'ledger'},r.rows.map(x=>h('div',{className:'line'},h('span',{className:'what'},new Date(x.ts*1000).toLocaleDateString('ar-MA')+'، '+(x.type==='sale'?'أخذ':'دفع')),h('span',{className:x.type==='sale'?'neg':'pos'},cash(x.amount))))))})}

/* ---------- السلع ---------- */
function shrink(file){return new Promise((ok,no)=>{const img=new Image(),url=URL.createObjectURL(file);img.onload=()=>{const c=h('canvas',{width:240,height:180}),x=c.getContext('2d'),k=Math.max(240/img.width,180/img.height);x.fillStyle='#fff';x.fillRect(0,0,240,180);x.drawImage(img,(240-img.width*k)/2,(180-img.height*k)/2,img.width*k,img.height*k);URL.revokeObjectURL(url);ok(c.toDataURL('image/jpeg',.7))};img.onerror=()=>no(new Error('ملف الصورة غير صالح'));img.src=url})}
function productForm(p){
  dialog(form(p?'تعديل السلعة':'سلعة جديدة',[field('الاسم',{name:'name',value:p?.name||'',maxLength:60}),field('ثمن الشراء',{name:'buy',inputMode:'decimal',value:p?.buy??''}),field('ثمن البيع',{name:'sell',inputMode:'decimal',value:p?.sell??''}),
    h('label',null,'تُباع',h('select',{name:'unit'},h('option',{value:'piece'},'بالحبة'),h('option',{value:'kg',selected:p?.unit==='kg'},'بالكيلو'))),
    field('الباركود (اتركه فارغاً إن لم يوجد)',{name:'code',value:p?.code||'',maxLength:64,dir:'ltr',onkeydown:e=>{if(e.key==='Enter')e.preventDefault()}}),field('صورة (اختياري)',{name:'file',type:'file',accept:'image/*'})],'حفظ',async(v,f)=>{
      const file=f.elements.file.files[0];const body={name:v.name,unit:v.unit,buy:latin(v.buy),sell:latin(v.sell),code:latin(v.code)};if(p)body.id=p.id;if(file)body.photo=await shrink(file);
      if(toNum(v.sell)<toNum(v.buy)&&!confirm('ثمن البيع أقل من ثمن الشراء. هل هذا مقصود؟'))return;
      await api('/api/product',body);await load();$('#box').close();show('goods');toast('حُفظت السلعة')}),
    p?h('button',{type:'button',className:'link neg',onclick:()=>{if(confirm('حذف '+p.name+'؟'))act(async()=>{await api('/api/product',{id:p.id,delete:true});await load();$('#box').close();show('goods')})}},'حذف السلعة'):'')}
function qrSvg(code){const m=qrModules(code),n=m.length,ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg'),p=document.createElementNS(ns,'path'),bg=document.createElementNS(ns,'rect');
  s.setAttribute('viewBox',`-4 -4 ${n+8} ${n+8}`);s.setAttribute('shape-rendering','crispEdges');bg.setAttribute('x',-4);bg.setAttribute('y',-4);bg.setAttribute('width',n+8);bg.setAttribute('height',n+8);bg.setAttribute('fill','#fff');
  let d='';m.forEach((r,y)=>r.forEach((v,x)=>{if(v)d+=`M${x} ${y}h1v1h-1z`}));p.setAttribute('d',d);s.append(bg,p);return s}
function labels(){$('#view').replaceChildren(h('div',{className:'row noprint'},h('button',{type:'button',className:'go',onclick:()=>print()},'اطبع'),h('button',{type:'button',onclick:()=>show('goods')},'رجوع')),
  h('div',{className:'labels'},data.products.map(p=>h('div',{className:'label'},qrSvg(p.code),h('div',null,p.name),h('div',{className:'num'},num(p.sell))))))}
views.goods=async()=>{await load().catch(e=>{if(!e.offline)throw e});if(tab!=='goods')return;
  const list=h('div',{className:'ledger'});const draw=q=>list.replaceChildren(...data.products.filter(p=>p.name.toLowerCase().includes(q.toLowerCase())).map(p=>h('div',{className:'line'},h('span',{className:'what'},p.name,h('br'),h('span',{className:'soft'},'شراء '+num(p.buy)+'، بيع '+num(p.sell)+(p.unit==='kg'?' للكيلو':''))),h('button',{type:'button',onclick:()=>productForm(p)},'تعديل'))));
  $('#view').replaceChildren(h('h2',null,`السلع (${data.products.length})`),h('div',{className:'row'},h('input',{type:'search',placeholder:'ابحث','aria-label':'ابحث في السلع',oninput:e=>draw(e.target.value)}),h('button',{type:'button',className:'go',id:'newgood',onclick:()=>productForm()},'سلعة جديدة'),data.products.length?h('button',{type:'button',onclick:labels},'رموز QR للطبع'):''),list);draw('')};

/* ---------- المصاريف ---------- */
const KINDS={electricity:['الكهرباء',3,false],rent:['الكراء',1,true],wages:['أجور العمال',1,true],water_net:['الماء والإنترنت',1,true],tax:['الضرائب',12,true],other:['مصروف آخر',0,false]};
const PERIOD={0:'مرة واحدة',1:'كل شهر',3:'3 أشهر',12:'سنة'};
const iso=d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
views.costs=async()=>{const r=await api('/api/expenses');if(tab!=='costs')return;
  const months=h('select',{name:'months'},Object.entries(PERIOD).map(([v,n])=>h('option',{value:v},n))),repeats=h('input',{type:'checkbox',name:'repeats'});
  const preset=k=>{months.value=KINDS[k][1];repeats.checked=KINDS[k][2]};
  const kind=h('select',{name:'kind',onchange:e=>preset(e.target.value)},Object.entries(KINDS).map(([v,n])=>h('option',{value:v},n[0])));preset('electricity');
  const f=form('مصروف جديد',[h('label',null,'النوع',kind),field('المبلغ',{name:'amount',inputMode:'decimal'}),h('label',null,'يغطي',months),field('ابتداءً من',{name:'start',type:'date',value:iso(new Date())}),h('label',{className:'check'},repeats,'يتكرر بنفس المبلغ'),field('ملاحظة (اختياري)',{name:'label',maxLength:60}),h('p',{className:'soft'},'للكهرباء: اكتب تاريخ بداية الفترة التي تغطيها الفاتورة. يُقسم المبلغ على أيامها.')],'أضف المصروف',async v=>{await api('/api/expense',{...v,amount:latin(v.amount),months:Number(v.months),repeats:repeats.checked});show('costs');toast('أُضيف المصروف')});
  $('#view').replaceChildren(f,h('h2',null,'المصاريف المسجلة'),h('div',{className:'ledger'},r.expenses.length?r.expenses.map(e=>h('div',{className:'line'},h('span',{className:'what'},KINDS[e.kind][0]+(e.label?': '+e.label:''),h('br'),h('span',{className:'soft'},PERIOD[e.months]+' من '+e.start+(e.repeats?'، يتكرر':'')+(e.stop?'، توقف '+e.stop:''))),cash(e.amount),
    e.repeats&&!e.stop?h('button',{type:'button',className:'link',onclick:()=>{if(confirm('إيقاف التكرار بعد اليوم؟'))act(async()=>{await api('/api/expense',{stop:e.id});show('costs')})}},'إيقاف'):'',
    h('button',{type:'button',className:'link',onclick:()=>{if(confirm('حذف المصروف نهائياً من الحساب؟'))act(async()=>{await api('/api/expense',{delete:e.id});show('costs')})}},'حذف'))):h('p',null,'لا توجد مصاريف بعد.')))};

/* ---------- الأرباح ---------- */
let month=iso(new Date()).slice(0,7);
const signed=n=>h('span',{className:n<0?'neg':'pos'},cash(n));
views.profit=async()=>{const r=await api('/api/report?month='+month);if(tab!=='profit')return;
  const t=r.total, today=r.days.find(d=>d.day===iso(new Date()));
  const sum=(n,v)=>h('div',{className:'line'},h('span',{className:'what'},n),cash(v));
  $('#view').replaceChildren(
    h('input',{type:'month',value:month,'aria-label':'الشهر',className:'form',onchange:e=>{if(e.target.value){month=e.target.value;show('profit')}}}),
    today?h('p',null,'ربح اليوم الصافي',h('span',{className:'big'},signed(today.net))):'',
    h('p',null,'ربح الشهر الصافي',h('span',{className:'big',id:'monthnet'},signed(t.net))),
    r.estimated?h('p',{className:'soft'},'جزء من الحساب تقديري (بيع سريع أو فاتورة كهرباء لم تصل بعد).'):'',
    h('div',{className:'ledger sums'},sum('المبيعات',t.sales),sum('ربح السلع المباعة',t.gross),sum('ناقص المصاريف',t.expenses),sum('ناقص التالف',t.spoiled),sum('منها بيع بالكريدي',t.credit),sum('ديون لم تُسدّد (كل المدة)',r.debt)),
    h('h2',null,'يوماً بيوم'),h('table',null,h('thead',null,h('tr',null,['اليوم','المبيعات','المصاريف','الصافي'].map(x=>h('th',null,x)))),
      h('tbody',null,r.days.map(d=>h('tr',null,h('td',{className:'num'},d.day.slice(8)+(d.estimated?' *':'')),h('td',{className:'num'},num(d.sales)),h('td',{className:'num'},num(d.expenses+d.spoiled)),h('td',{className:'num '+(d.net<0?'neg':'pos')},num(d.net)))))),
    r.spoils.length?[h('h2',null,'السلع التالفة'),h('div',{className:'ledger'},r.spoils.map(s=>h('div',{className:'line'},h('span',{className:'what'},s.name+' × '+s.qty+'، '+s.day),cash(s.loss),h('button',{type:'button',className:'link',onclick:()=>{if(confirm('حذف هذا السطر؟'))act(async()=>{await api('/api/spoil',{delete:s.id});show('profit')})}},'حذف'))))]:[])};

/* ---------- الإعدادات ---------- */
views.more=async()=>{const s=data.settings,out=[];
  const rejected=queue().filter(q=>q.user===user.id&&q.error);
  if(rejected.length)out.push(h('h2',null,'عمليات رفضها الخادم'),h('div',{className:'ledger'},rejected.map(q=>h('div',{className:'line'},h('span',{className:'what'},q.label+': '+q.error),h('button',{type:'button',className:'link',onclick:()=>{if(confirm('حذف هذه العملية؟')){store.set('queue',queue().filter(x=>x.body.uuid!==q.body.uuid));netNote(false);show('more')}}},'حذف')))));
  if(user.role==='owner'){
    const quick=h('input',{type:'checkbox',name:'quick',checked:s.quick});
    out.push(form('المحل',[field('اسم المحل',{name:'shop',value:s.shop,maxLength:40}),field('العملة',{name:'currency',value:s.currency,maxLength:12}),h('label',{className:'check'},quick,'السماح بالبيع السريع'),field('هامش الربح التقديري للبيع السريع (%)',{name:'margin',value:s.margin,inputMode:'numeric'})],'حفظ',async v=>{await api('/api/settings',{...v,margin:latin(v.margin),quick:quick.checked});await load();toast('حُفظ')}));
    const u=await api('/api/users');if(tab!=='more')return;
    out.push(h('h2',null,'العمال'),h('div',{className:'ledger sums'},u.users.filter(x=>x.role==='worker').map(x=>h('div',{className:'line'},h('span',{className:'what'+(x.active?'':' void')},x.name),
      h('button',{type:'button',onclick:()=>dialog(form('كلمة سر جديدة لـ '+x.name,[field('كلمة السر',{name:'password',type:'password'})],'غيّر',async v=>{if(v.password.length<6)throw new Error('6 على الأقل');await api('/api/user',{id:x.id,password:v.password});$('#box').close();toast('تغيّرت')}))},'كلمة السر'),
      h('button',{type:'button',onclick:()=>act(async()=>{await api('/api/user',{id:x.id,active:!x.active});show('more')})},x.active?'أوقف':'فعّل')))),
      form('عامل جديد',[field('الاسم',{name:'name',maxLength:30,autocomplete:'off'}),field('كلمة السر',{name:'password',type:'password',autocomplete:'new-password'})],'أضف العامل',async v=>{await api('/api/user',v);show('more')}),
      h('h2',null,'نسخة احتياطية'),h('p',null,h('a',{href:'/api/backup',download:''},'نزّل نسخة من قاعدة البيانات')))}
  out.push(form('تغيير كلمة السر',[field('الحالية',{name:'old',type:'password',autocomplete:'current-password'}),field('الجديدة',{name:'new',type:'password',autocomplete:'new-password'})],'غيّر',async(v,f)=>{await api('/api/password',v);f.reset();toast('تغيّرت كلمة السر')}));
  $('#view').replaceChildren(...out)};

addEventListener('online',sync);addEventListener('offline',()=>netNote(true));setInterval(()=>{if(queue().length)sync()},15000);
if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
act(start);
