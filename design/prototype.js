const paths = {
  moon:'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z',
  sun:'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
  camera:'M3 7h4l2-3h6l2 3h4v13H3ZM16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z',
  sparkle:'M10 4Q11 13 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 4ZM19 1v7m-3.5-3.5h7',
  compare:'M5 20v-8m7 8V4m7 16V8',
  heart:'M12 21 3.8 13C-2 6.4 6.1-.7 12 5.9 17.9-.7 26 6.4 20.2 13Z',
  pin:'M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0 M15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
  filters:'M3 7h3m5 0h10M3 17h10m5 0h3 M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0 M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0',
  sort:'M7 20V4L3 8m4-4 4 4m6-4v16l-4-4m4 4 4-4',
  down:'m6 9 6 6 6-6', search:'M18 10.5A7.5 7.5 0 1 1 3 10.5a7.5 7.5 0 0 1 15 0ZM16 16l5 5',
  grid:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  list:'M7 5h14M7 12h14M7 19h14M3 5h.1M3 12h.1M3 19h.1',
  x:'m6 6 12 12M6 18 18 6', fall:'M3 6l7 7 4-4 7 8m-7 0h7v-7',
  rise:'M3 18l7-7 4 4 7-8m-7 0h7v7', level:'M4 9h16M4 15h16'
}
const icon = key => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[key]}"/></svg>`
const $ = selector => document.querySelector(selector)
document.querySelectorAll('[data-icon]').forEach(el => el.outerHTML=icon(el.dataset.icon))
const esc = value => String(value??'').replace(/[&<>"']/g, ch=>({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
})[ch])
const num = n => n.toLocaleString('ru-RU')
const rub = n => n==null?'Цена не указана':num(n)+' ₽'
const km = n => n==null?'Пробег не указан':num(n)+' км'
const date = value => value?new Date(value).toLocaleDateString('ru-RU'):''
const join = parts => parts.filter(Boolean).join(' · ')
const $form=$('#filters')
const f=$form.elements
const dialog=$('dialog')
const titles={catalog:'Каталог автомобилей',saved:'Избранное',compare:'Сравнение'}
const priceThreshold=5
const batch=12
let cars=[], byId, page, list=false, timer, limit=batch
const searches=new Map()
const distinct=(key,rows=cars)=>[...new Set(rows.map(c=>c[key]).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'ru',{numeric:true}))
const opts=items=>items.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')
function restore(name){
  try { return new Set(JSON.parse(localStorage.getItem('autoscope.'+name)||'[]')) }
  catch { return new Set() }
}
const saved=restore('saved'), compare=restore('compare'), visited=restore('visited')
const searchBar=setupSearch($('#search'),$('#suggestions'),()=>{
  limit=batch
  render()
  window.scrollTo(0,0)
})
function theme(dark){
  document.documentElement.classList.toggle('dark',dark)
  $('#theme').setAttribute('aria-pressed',dark)
  $('#theme').title=dark?'Включить светлую тему':'Включить тёмную тему'
  $('#theme').innerHTML=icon(dark?'sun':'moon')
}
try { theme(localStorage.getItem('autoscope.theme')==='dark') } catch { theme(false) }
$('#theme').onclick=()=>{
  const dark=!document.documentElement.classList.contains('dark')
  theme(dark)
  try { localStorage.setItem('autoscope.theme',dark?'dark':'light') } catch {}
}
function notify(message){
  $('#notice').textContent=message
  clearTimeout(timer)
  timer=setTimeout(()=>$('#notice').textContent='',2100)
}
async function api(path){
  const response=await fetch('/api/cars'+path)
  if(!response.ok) throw new Error('HTTP '+response.status)
  return response.json()
}
const ranges=[['price','Цена, ₽'],['year','Год выпуска'],['km','Пробег, км'],['hp','Мощность, л.с.']]
const selectFields={
  fuel:'Топливо',engine:'Объём двигателя',gearbox:'Коробка передач',drive:'Привод',
  color:'Цвет',owners:'Владельцев по ПТС',condition:'Состояние',steering_wheel:'Руль',
  vehicle_passport:'ПТС',trim:'Комплектация',seller_type:'Продавец'
}
function rangeField([key,label]){
  return `<fieldset><legend>${label}</legend><div class="pair">${['От','До'].map((s,i)=>
    `<input name="${key+i}" inputmode="numeric" placeholder="${s}" maxlength="${key==='year'?4:12}"
       aria-label="${label} ${s}">`).join('')}</div></fieldset>`
}
function selectField(key,label=selectFields[key],values=distinct(key).map(v=>[v,v])){
  if(!values.length) return ''
  return `<fieldset><legend>${label}</legend><select name="${key}" aria-label="${label}">
    <option value="">Не важно</option>${values.map(([value,text])=>`<option value="${esc(value)}">${esc(text)}</option>`).join('')}
    </select></fieldset>`
}
function checkbox(name,label,value='on'){
  return `<label class="check"><input type="checkbox" name="${name}" value="${esc(value)}">${esc(label)}</label>`
}
function filterGroup(title,content){
  return `<details><summary>${title}<b></b>${icon('down')}</summary>${content}</details>`
}
function equipmentFields(){
  const groups=new Map()
  for(const car of cars){
    for(const [section,items] of Object.entries(car.equipment||{})){
      if(!groups.has(section)) groups.set(section,new Set())
      for(const option of items) groups.get(section).add(option)
    }
  }
  if(!groups.size) return ''
  return `<small>Все выбранные опции должны быть в объявлении</small>
    <input type="search" id="optionSearch" placeholder="Найти опцию" aria-label="Поиск по опциям">
    <div id="equipment">${[...groups.keys()].sort().map(section=>
      `<fieldset><legend>${esc(section)}</legend>${[...groups.get(section)].sort()
        .map(item=>checkbox('option',item,JSON.stringify([section,item]))).join('')}</fieldset>`).join('')}
      <small hidden>Нет подходящих опций</small></div>`
}
function findOptions(){
  if(!$('#optionSearch')) return
  const terms=searchTerms($('#optionSearch').value)
  for(const group of document.querySelectorAll('#equipment fieldset')){
    for(const label of group.querySelectorAll('label')){
      const text=searchTerms(group.firstElementChild.textContent+' '+label.textContent).join(' ')
      label.hidden=!terms.every(t=>text.includes(t))
    }
    group.hidden=!group.querySelector('label:not([hidden])')
  }
  $('#equipment small').hidden=!!$('#equipment fieldset:not([hidden])')
}
function filters(){
  $('#ranges').innerHTML=ranges.slice(0,3).map(rangeField).join('')
  f.brand.innerHTML='<option value="">Все марки</option>'+opts(distinct('brand'))
  $('#region').innerHTML='<option value="">Все регионы</option>'+opts(distinct('region'))
  const bodies=distinct('body').map(b=>checkbox('body',b,b)).join('')
  $('#advanced').innerHTML=[
    filterGroup('Двигатель и трансмиссия',
      selectField('fuel')+selectField('engine')+rangeField(ranges[3])+selectField('gearbox')+selectField('drive')),
    filterGroup('Кузов и состояние',
      (bodies?`<fieldset><legend>Кузов</legend>${bodies}</fieldset>`:'')+
      selectField('condition')+selectField('color')+selectField('owners')+selectField('steering_wheel')+selectField('vehicle_passport')),
    filterGroup('Комплектация и опции',selectField('trim')+equipmentFields()),
    filterGroup('Продавец и публикация',selectField('seller_type')+
      selectField('rating','Рейтинг продавца',[[4,'От 4'],[4.5,'От 4,5'],[4.8,'От 4,8'],[5,'Только 5']])+
      selectField('days','Дата публикации',[[1,'Сегодня'],[3,'За 3 дня'],[7,'За неделю'],[30,'За 30 дней']])+
      checkbox('active','Подтверждена активность')),
    filterGroup('Цена и оценка',checkbox('reduced','Цена снижена')+
      checkbox('hasPeers','Есть сравнение с аналогами'))
  ].join('')
  for(const group of document.querySelectorAll('#advanced details')){
    group.addEventListener('toggle',()=>{
      if(!group.open) return
      const rect=group.getBoundingClientRect()
      const bottom=Math.min(innerHeight,$form.getBoundingClientRect().bottom)
      if(rect.bottom>bottom) $form.scrollTop+=Math.min(rect.bottom-bottom+12,rect.top-$('.filterHead').getBoundingClientRect().bottom)
    })
  }
}
function activeFilters(){
  const buttons=[]
  const chip=(key,label,value='')=>buttons.push(
    `<button data-action="removeFilter" data-field="${key}" data-value="${esc(value)}" aria-label="Убрать фильтр · ${esc(label)}">${esc(label)}${icon('x')}</button>`)
  if($('#region').value) chip('region',$('#region').value)
  for(const el of $form.querySelectorAll('select,input:checked')){
    if(!el.value) continue
    if(el.type==='checkbox'){
      const label=el.name==='option'?JSON.parse(el.value).join(' · '):el.parentElement.textContent.trim()
      chip(el.name,label,el.value)
    }else{
      const title=el.getAttribute('aria-label')
      const label=el.selectedOptions[0].text
      chip(el.name,['brand','model','generation','days','seller_type','condition'].includes(el.name)?label:title+' · '+label)
    }
  }
  for(const [key,title] of ranges){
    const from=f[key+0].value,to=f[key+1].value
    if(from||to) chip(key,join([title,[from&&'от '+from,to&&'до '+to].filter(Boolean).join(' ')]))
  }
  $('#chips').innerHTML=buttons.join('')
  for(const group of document.querySelectorAll('#advanced details')){
    const count=[...group.querySelectorAll('[name]')].filter(el=>el.type==='checkbox'?el.checked:el.value).length
    group.querySelector('summary b').textContent=count||''
  }
}
function removeFilter({field,value}){
  if(field==='region') $('#region').value=''
  else if(ranges.some(([key])=>key===field)) f[field+0].value=f[field+1].value=''
  else if(value){
    for(const el of $form.querySelectorAll('input:checked')){
      if(el.name===field && el.value===value) el.checked=false
    }
  }else{
    f[field].value=''
    if(field==='brand') updateModels()
    if(field==='model') updateGenerations()
  }
  limit=batch
}
function updateModels(model){
  const models=distinct('model',cars.filter(c=>c.brand===f.brand.value))
  f.model.disabled=!f.brand.value
  f.model.innerHTML='<option value="">Все модели</option>'+opts(models)
  f.model.value=model??(models.length===1?models[0]:'')
  updateGenerations()
}
function updateGenerations(){
  const rows=f.model.value?cars.filter(c=>inCatalog(c) && c.brand===f.brand.value && c.model===f.model.value):[]
  const generations=distinct('generation',rows)
  const startYear=name=>Number(name.match(/\((\d{4})/)?.[1]||0)
  generations.sort((a,b)=>startYear(b)-startYear(a))
  f.generation.replaceChildren(new Option('Все поколения',''))
  for(const name of generations){
    const label=name.replace(/\((\d{4})\s*[-–—]\s*(\d{4})\)/,(_,from,to)=>
      from===to?`(${from})`:`(${from}–${to})`)
    f.generation.add(new Option(label,name))
  }
  f.generation.disabled=!generations.length
}
const value = key => Number(f[key].value.replace(/\D/g,''))
const inCatalog = c => page==='saved'?saved.has(c.id):c.is_active!==0
function matches(){
  const data=new FormData($form)
  const bodies=data.getAll('body')
  const options=data.getAll('option').map(item=>JSON.parse(item))
  const fields=['brand','model','generation',...Object.keys(selectFields)].filter(k=>data.get(k))
  const bounds=ranges.filter(([k])=>f[k+0].value || f[k+1].value)
    .map(([k])=>[k,value(k+0),f[k+1].value?value(k+1):Infinity])
  const sorts={
    recent:()=>0, low:(a,b)=>(a.price??Infinity)-(b.price??Infinity),
    high:(a,b)=>(b.price??-1)-(a.price??-1), km:(a,b)=>(a.km??Infinity)-(b.km??Infinity),
    deal:(a,b)=>(a.delta??Infinity)-(b.delta??Infinity)
  }
  const rows=cars.filter(c=>
    inCatalog(c) &&
    (!f.discount.checked||c.delta<=-priceThreshold) &&
    (!$('#region').value||c.region===$('#region').value) &&
    (!bodies.length||bodies.includes(c.body)) &&
    fields.every(k=>data.get(k)===String(c[k])) &&
    bounds.every(([k,from,to])=>c[k]!=null && c[k]>=from && c[k]<=to) &&
    (!f.rating.value||parseFloat(String(c.seller_rating).replace(',','.'))>=Number(f.rating.value)) &&
    (!f.days.value||(c.age>=0 && c.age<Number(f.days.value))) &&
    (!f.active.checked||c.is_active===1) &&
    (!f.reduced.checked||c.reduction>0) &&
    (!f.hasPeers.checked||c.reference!=null) &&
    options.every(([section,item])=>c.equipment?.[section]?.includes(item))
  )
  return filterByQuery(rows,$('#search').value).sort(sorts[$('#sort').value])
}
function median(rows){
  const prices=rows.map(c=>c.price).sort((a,b)=>a-b)
  const m=prices.length/2
  return Math.round((prices[Math.floor(m)]+prices[Math.ceil(m)-1])/2)
}
function peers(c){
  if(!c.year||!c.brand||!c.model) return []
  return cars.filter(other=>other.id!==c.id && other.is_active!==0 && other.price>0 &&
    c.brand===other.brand && c.model===other.model && (!c.generation||c.generation===other.generation) &&
    other.year!=null && Math.abs(c.year-other.year)<=2 &&
    (!c.condition||other.condition===c.condition))
}
function priceComparison(delta){
  if(delta<=-priceThreshold) return {tone:'fall',label:'Ниже медианы'}
  if(delta>=priceThreshold) return {tone:'rise',label:'Выше медианы'}
  return {tone:'level',label:'Близко к медиане'}
}
function assess(c,similar){
  const tags=[]
  if(c.condition==='Битый') tags.push('Битый')
  if(String(c.owners)==='1') tags.push('Один владелец')
  if(c.is_active===0) return {source:'Статус объявления',label:'Снято с публикации',tags}

  // Оценку модели показываем только с её собственным заключением.
  const ai=c.ai_assessment
  if(ai?.price_rub){
    const tone=ai.verdict==='Ниже оценки'?'fall':ai.verdict==='Выше оценки'?'rise':'level'
    return {source:'Оценка нейросети',label:ai.verdict,tone,tags,estimate:ai}
  }
  if(ai?.verdict && ai.explanation){
    const tone=ai.verdict==='Выгодно'?'fall':ai.verdict==='Невыгодно'?'rise':'level'
    return {source:'Оценка нейросети',label:ai.verdict,tone,explanation:ai.explanation,
      tags:[...new Set([...tags,...(ai.tags||[])])]}
  }

  const source='Сравнение цен'
  if(c.delta==null) return {source,label:c.price>0?'Мало аналогов':'Нет цены',tags}
  const moreExpensive=similar.filter(other=>other.price>c.price).length
  if(c.delta<=-priceThreshold && moreExpensive>=similar.length*0.75) tags.push('По низу рынка')
  return {source,...priceComparison(c.delta),tags,moreExpensive}
}
function assessment(c,full=false){
  const {source,label,tone='level',tags,explanation,estimate}=c.assessment
  const title=full?'h3':'div'
  const delta=estimate?estimate.delta_percent:(!explanation&&c.is_active!==0?c.delta:null)
  const showDelta=!full && delta!=null
  const change=showDelta?Math.round(delta):0
  return `<${title} class="assessment-title">${icon(explanation||estimate?'sparkle':'compare')}${esc(source)}
      ${showDelta?`<span class="${tone}" title="${estimate?'Отклонение от оценки нейросети':'Отклонение от медианы аналогов'}">${change>0?'+':''}${change}%</span>`:''}
    </${title}>
    ${estimate?`<div class="neural-price"><strong>${rub(estimate.price_rub)}</strong>
      <small>${estimate.current_market_supported?'Данные':'Историческая оценка'} · ${esc(date(estimate.reference_date))}</small></div>`:''}
    <div class="tags">
      <span class="badge ${tone}">${esc(label)}</span>
      ${tags.map(tag=>`<span class="badge ${tag==='Битый'?'damage':'fact'}">${esc(tag)}</span>`).join('')}
    </div>${!full&&c.is_active!==0&&c.ai_assessment?.unavailable?'<small class="neural-note">Нейросеть: оценка недоступна</small>':''}`
}
function priceBadge(c){
  if(c.delta==null||c.is_active===0) return ''
  const {tone,label}=priceComparison(c.delta)
  const text=tone==='level'?label:`${Math.round(Math.abs(c.delta))}% ${label.toLowerCase()}`
  return `<span class="badge ${tone}">${icon(tone)}${text}</span>`
}
function photo(c,src=c.cover,fallback=c.fallback,priority=false){
  return `<div class="photo"><span>${src?'Фото недоступно':'Нет фотографии'}</span>
    ${src?`<img ${priority?'fetchpriority="high"':'loading="lazy"'} referrerpolicy="no-referrer" alt="${esc(c.title)}" src="${esc(src)}" data-fallback="${esc(fallback)}">`:''}</div>`
}
document.addEventListener('error',({target})=>{
  if(!(target instanceof HTMLImageElement)) return
  if(target.dataset.fallback){
    target.src=target.dataset.fallback
    target.dataset.fallback=''
  }else target.remove()
},true)
function action(c,key,full=false){
  const fav=key==='saved', on=(fav?saved:compare).has(c.id)
  const label=fav?(on?'В избранном':'В избранное'):(on?'В сравнении':'Сравнить')
  return `<button data-action="${key}" data-id="${esc(c.id)}" class="${full?'control':key}" aria-pressed="${on}"
    aria-label="${label} · ${esc(c.title)}" title="${label}">${icon(fav?'heart':'compare')}${full?label:''}</button>`
}
const summary=c=>`${esc(join([km(c.km),c.engine,c.power]))}<br>${esc(join([c.gearbox,c.fuel,c.drive&&c.drive+' привод']))}`
function preview(c,priority){
  const size=c.preview?.length||0
  const frames=size>1?`<div class="frames" aria-hidden="true">${c.preview.map((_,i)=>
    `<i class="${i===0?'current':''}"></i>`).join('')}</div>`:''
  const count=c.photo_count>1?`<div class="photoCount">${icon('camera')}${num(c.photo_count)}</div>`:''
  const fresh=c.age>=0 && c.age<2 && c.is_active!==0
  const status=visited.has(c.id)?'Просмотрено':fresh?'Новое':''
  return `<div class="preview" data-id="${esc(c.id)}">
    ${photo(c,c.cover,c.fallback,priority)}${frames}${count}
    <span class="status${visited.has(c.id)?' viewed':''}">${status}</span></div>`
}
let hovered
function showFrame(box,index){
  if(Number(box.dataset.index||0)===index) return
  box.dataset.index=index
  const c=byId.get(box.dataset.id)
  const frame=box.querySelector('.photo')
  function display(img){
    frame.querySelector('.angle')?.remove()
    if(img) frame.append(img)
    box.querySelectorAll('.frames i').forEach((el,i)=>el.classList.toggle('current',i===index))
  }
  if(index===0) return display()
  // Сохраняем предыдущий кадр, пока новый не загрузится с Авито.
  const img=new Image()
  img.className='angle'
  img.alt=''
  img.referrerPolicy='no-referrer'
  img.onload=()=>{
    if(box.isConnected && Number(box.dataset.index)===index) display(img)
  }
  img.src=c.preview[index]
}
function clearPreview(){
  if(hovered) showFrame(hovered,0)
  hovered=null
}
$('#results').addEventListener('pointermove',e=>{
  const box=e.target.closest('article')?.querySelector('.preview')
  if(box!==hovered) clearPreview()
  if(!box) return
  const size=byId.get(box.dataset.id).preview?.length
  if(!size || size<2) return
  const rect=box.getBoundingClientRect()
  if(e.clientX<rect.left||e.clientX>=rect.right||e.clientY<rect.top||e.clientY>=rect.bottom) return clearPreview()
  hovered=box
  showFrame(box,Math.floor((e.clientX-rect.left)*size/rect.width))
})
$('#results').addEventListener('pointerleave',clearPreview)
function markVisited(c){
  visited.add(c.id)
  try { localStorage.setItem('autoscope.visited',JSON.stringify([...visited])) } catch {}
  const badge=document.querySelector('#results .preview[data-id="'+CSS.escape(c.id)+'"] .status')
  if(badge){
    badge.classList.add('viewed')
    badge.textContent='Просмотрено'
  }
}
function card(c,index){
  const priceDrop=c.reduction>0?`<div class="price-drop"><s>${rub(c.previous_price)}</s>
    <span>${icon('fall')}${rub(c.reduction)}</span></div>`:''
  const published=c.age===0?'Сегодня':c.age===1?'Вчера':c.published_on?
    new Date(c.published_on+'T00:00:00').toLocaleDateString('ru-RU',{day:'numeric',month:'short',year:'numeric'}):''
  return `<article>
    ${preview(c,index<(list?1:3))}${action(c,'saved')}
    <div class="info">
      <h2><button data-action="open" data-id="${esc(c.id)}">${esc(c.title)}</button></h2>
      ${c.generation?`<div class="generation">${esc(c.generation.replace(/(\d{4})—\1/,'$1').replace('—','–'))}</div>`:''}
      <div class="price">${rub(c.price)}</div>${priceDrop}
      <p>${summary(c)}</p>
      <div class="assessment">${assessment(c)}</div>
      <footer><div><div class="city">${icon('pin')}${esc(c.region||'Регион не указан')}</div>
        <div class="posted">${esc(join([c.seller_type,published]))}</div></div>${action(c,'compare')}</footer>
    </div>
  </article>`
}
function empty(title,body,reset=false){
  return `<div class="empty panel"><h2>${title}</h2><p>${body}</p>${reset?
    '<button class="primary" data-action="reset">Сбросить фильтры</button>':
    '<a href="#catalog" class="primary">В каталог</a>'}</div>`
}
const specs=[
  ['Цена',c=>rub(c.price)],['Медиана аналогов',c=>c.reference&&rub(c.reference)],['Пробег',c=>km(c.km)],
  ['Поколение',c=>c.generation],['Комплектация',c=>c.trim],['Кузов',c=>c.body],
  ['Двигатель',c=>join([c.engine,c.fuel])],['Мощность',c=>c.power],
  ['Коробка',c=>c.gearbox],['Привод',c=>c.drive],['Состояние',c=>c.condition],
  ['Владельцев',c=>c.owners],['Цвет',c=>c.color],['Регион',c=>c.region],['Продавец',c=>c.seller_type]
]
function comparison(){
  if(!compare.size) return empty('Добавьте машины для сравнения','Нажмите на значок столбиков в карточке автомобиля.')
  const rows=[...compare].map(id=>byId.get(id))
  return `<div class="panel scroll"><table><thead><tr><th><a class="link" href="#catalog">+ Из каталога</a></th>
    ${rows.map(c=>`<th>${photo(c)}<button class="link" data-action="open" data-id="${esc(c.id)}">${esc(c.title)}</button>
    ${action(c,'compare')}</th>`).join('')}</tr></thead><tbody>
    ${specs.map(([label,get])=>`<tr><th>${label}</th>${rows.map(c=>`<td>${esc(get(c)||'—')}</td>`).join('')}</tr>`).join('')}
    </tbody></table></div>`
}
function counters(){
  $('#savedCount').textContent=saved.size||''
  $('#compareCount').textContent=compare.size||''
}
function render(){
  counters()
  const catalog=['catalog','saved'].includes(page)
  $('#catalogPanel').hidden=!catalog
  $('#extra').hidden=catalog
  $('.tools').hidden=$('.search').hidden=!catalog
  clearPreview()
  $('h1').textContent=titles[page]
  if(!catalog){
    $('#results').replaceChildren()
    $('#extra').innerHTML=comparison()
    return
  }
  $('#extra').replaceChildren()
  const rows=matches()
  activeFilters()
  $('#search').placeholder=page==='saved'?'Поиск в избранном':'Марка, модель, поколение или город'
  $('h1').innerHTML+=`<span aria-live="polite">${rows.length}</span>`
  $('#area').textContent=$('#region').selectedOptions[0].text
  $('#sortName').textContent=$('#sort').selectedOptions[0].text
  $('#show').textContent='Показать · '+rows.length
  $('#explanation').hidden=!f.discount.checked
  $('#explanation').textContent=`Показаны машины с ценой минимум на ${priceThreshold}% ниже медианы аналогов.`
  $('.switch button:first-child').setAttribute('aria-pressed',!list)
  $('.switch button:last-child').setAttribute('aria-pressed',list)
  $('#results').className=list?'list':'grid'
  $('#results').innerHTML=rows.length?rows.slice(0,limit).map(card).join(''):
    page==='saved'&&!saved.size?empty('Здесь будут избранные автомобили','Нажмите на сердце на фотографии в каталоге.'):
    empty('Ничего не найдено','Измените запрос или расширьте диапазон поиска.',true)
  $('#more').hidden=rows.length<=limit
  $('#more').textContent='Показать ещё · '+Math.max(0,Math.min(batch,rows.length-limit))
  return rows
}
function reset(){
  searchBar.close()
  $form.reset()
  $form.scrollTop=0
  findOptions()
  updateModels()
  $('#search').value=$('#region').value=''
  $('#sort').value='recent'
  limit=batch
}
function route(){
  if(page && !$('#catalogPanel').hidden){
    searches.set(page,{filters:new FormData($form),query:$('#search').value,
      region:$('#region').value,sort:$('#sort').value,limit})
  }
  const hash=location.hash.slice(1)
  page=Object.hasOwn(titles,hash)?hash:'catalog'
  if($('#zoom').open) $('#zoom').close()
  if(dialog.open) dialog.close()
  $('#aside').classList.remove('expanded')
  document.querySelectorAll('header a').forEach(a=>a.classList.toggle('active',a.hash==='#'+page))
  document.title=titles[page]+' · Автоскоп'
  reset()
  const state=searches.get(page)
  if(state){
    f.brand.value=state.filters.get('brand')
    updateModels(state.filters.get('model'))
    for(const field of $form.elements){
      if(!field.name) continue
      if(field.type==='checkbox') field.checked=state.filters.getAll(field.name).includes(field.value)
      else if(state.filters.has(field.name)) field.value=state.filters.get(field.name)
    }
    $('#search').value=state.query
    $('#region').value=state.region
    $('#sort').value=state.sort
    limit=state.limit
  }
  render()
  window.scrollTo(0,0)
}
document.addEventListener('input',({target:t})=>{
  if(t.id==='optionSearch') return findOptions()
  if(t===f.brand) updateModels()
  if(t===f.model) updateGenerations()
  if(t.inputMode==='numeric'){
    const digits=t.value.replace(/\D/g,'')
    t.value=!digits||t.name.startsWith('year')?digits:num(Number(digits))
  }
  limit=batch
  const rows=render()
  if(t.id==='search'){
    searchBar.show(rows)
    window.scrollTo(0,0)
  }
})
$form.addEventListener('submit',e=>{
  e.preventDefault()
  $('#aside').classList.remove('expanded')
})
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-action]')
  if(!button) return
  const {action:key,id}=button.dataset
  const c=byId.get(id)
  if(key==='open'){
    if(page!=='compare') searchBar.remember()
    markVisited(c)
    return details(c)
  }
  if(key==='removeFilter') removeFilter(button.dataset)
  if(key==='close') return dialog.close()
  if(key==='expand'||key==='collapse') return $('#aside').classList.toggle('expanded',key==='expand')
  if(key==='saved'||key==='compare'){
    const set=key==='saved'?saved:compare
    const remove=set.has(id)
    if(remove) set.delete(id)
    else set.add(id)
    if(!dialog.open) notify((remove?'Удалено из ':'Добавлено в ')+(key==='saved'?(remove?'избранного':'избранное'):(remove?'сравнения':'сравнение'))+' · '+c.title)
    try { localStorage.setItem('autoscope.'+key,JSON.stringify([...set])) }
    catch { notify('Выбор сохранён только до закрытия вкладки') }
    if(page===key) render()
    else{
      counters()
      document.querySelectorAll(`main [data-action="${key}"]`).forEach(b=>{
        if(b.dataset.id===id) b.outerHTML=action(c,key)
      })
    }
    if(dialog.open){
      button.outerHTML=action(c,key,true)
      dialog.querySelector(`[data-action="${key}"]`).focus({preventScroll:true})
    }
    return
  }
  if(key==='reset') reset()
  if(key==='list'||key==='grid') list=key==='list'
  if(key==='more') limit+=batch
  render()
})
document.addEventListener('keydown',e=>{if(e.key==='Escape') $('#aside').classList.remove('expanded')})
dialog.onclick=e=>{if(e.target===dialog) dialog.close()}
async function start(){
  if(location.protocol==='file:'){
    $('#extra').innerHTML='<div class="panel">Запустите start_web.bat из папки проекта и <a class="link" href="http://127.0.0.1:8766/">откройте каталог</a>.</div>'
    return
  }
  try{
    cars=await api('')
    byId=new Map(cars.map(c=>[c.id,c]))
    for(const set of [saved,compare,visited]) for(const id of set) if(!byId.has(id)) set.delete(id)
    const now=new Date()
    const today=Date.UTC(now.getFullYear(),now.getMonth(),now.getDate())
    for(const c of cars){
      c.search=searchIndex(c)
      c.hp=Number.parseInt(c.power,10)
      c.reduction=c.price>0 && c.previous_price>c.price?c.previous_price-c.price:0
      c.age=c.published_on?(today-Date.parse(c.published_on))/86400000:NaN
      c.title=[joinName(c),c.year].filter(Boolean).join(', ')
      const similar=peers(c)
      c.peerCount=similar.length
      if(c.price>0&&similar.length>=3){
        c.reference=median(similar)
        c.delta=(c.price-c.reference)*100/c.reference
      }
      c.assessment=assess(c,similar)
    }
    const last=cars.map(c=>c.last_seen_at).filter(Boolean).sort().at(-1)
    if(last){
      $('#stamp').textContent='Данные на '+date(last)
      $('#stamp').hidden=false
    }
    filters()
    window.onhashchange=route
    route()
  }catch(error){
    console.error(error)
    $('#extra').hidden=false
    $('#extra').innerHTML='<div class="panel">Не удалось загрузить каталог. Проверьте сервер и output/cars.sqlite3. <a class="link" href="/">Повторить</a></div>'
  }
}
function joinName(c){
  return [c.brand,c.model].filter(Boolean).join(' ')||'Автомобиль'
}
start()
