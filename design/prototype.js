const paths = {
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
const titles={catalog:'Каталог автомобилей',deals:'Ниже медианы',saved:'Избранное',compare:'Сравнение',market:'Аналитика рынка',estimate:'Оценка авто'}
const batch=12
let cars=[], byId, page, list=false, timer, limit=batch
const searches=new Map()
const distinct=(key,rows=cars)=>[...new Set(rows.map(c=>c[key]).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'ru',{numeric:true}))
const opts=items=>items.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')
function restore(name){
  try { return new Set(JSON.parse(localStorage.getItem('autoscope.'+name)||'[]')) }
  catch { return new Set() }
}
const saved=restore('saved'), compare=restore('compare')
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
const ranges=[['price','Цена, ₽'],['year','Год выпуска'],['km','Пробег, км']]
function filters(){
  $('#ranges').innerHTML=ranges.map(([key,label])=>`<fieldset><legend>${label}</legend>
    <div class="pair">${['От','До'].map((s,i)=>`<input name="${key+i}" inputmode="numeric" placeholder="${s}"
    maxlength="${key==='year'?4:12}" aria-label="${label} ${s}">`).join('')}</div></fieldset>`).join('')
  $('#bodies').innerHTML=distinct('body').map(b=>`<label class="check"><input type="checkbox" name="body" value="${esc(b)}">${esc(b)}</label>`).join('')
  for(const [key,title] of Object.entries({brand:'Все марки',gearbox:'Любая',drive:'Любой',seller_type:'Любой'})){
    f[key].innerHTML=`<option value="">${title}</option>`+opts(distinct(key))
  }
  $('#region').innerHTML='<option value="">Все регионы</option>'+opts(distinct('region'))
}
function updateModels(){
  f.model.disabled=!f.brand.value
  f.model.innerHTML='<option value="">Все модели</option>'+opts(distinct('model',cars.filter(c=>c.brand===f.brand.value)))
}
const normalize = s => s.toLowerCase().replace(/ё/g,'е').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/[ -]/g,'')
const value = key => Number(f[key].value.replace(/\D/g,''))
function matches(){
  const bodies=new FormData($form).getAll('body')
  const query=normalize($('#search').value.trim())
  const sorts={
    recent:()=>0, low:(a,b)=>(a.price??Infinity)-(b.price??Infinity),
    high:(a,b)=>(b.price??-1)-(a.price??-1), km:(a,b)=>(a.km??Infinity)-(b.km??Infinity),
    deal:(a,b)=>(a.delta??Infinity)-(b.delta??Infinity)
  }
  return cars.filter(c=>
    (page==='saved'?saved.has(c.id):c.is_active!==0) &&
    (!(page==='deals'||f.discount.checked)||c.delta<=-5) &&
    (!$('#region').value||c.region===$('#region').value) &&
    (!bodies.length||bodies.includes(c.body)) &&
    ['brand','model','drive','gearbox','seller_type'].every(k=>!f[k].value||f[k].value===c[k]) &&
    ranges.every(([k])=>(!f[k+0].value&&!f[k+1].value)||
      (c[k]!=null && c[k]>=value(k+0)&&(!f[k+1].value||c[k]<=value(k+1)))) &&
    (normalize(c.title).includes(query)||normalize(c.location||'').includes(query)||c.id.includes(query))
  ).sort(sorts[$('#sort').value])
}
function median(rows){
  const prices=rows.map(c=>c.price).sort((a,b)=>a-b)
  const m=prices.length/2
  return Math.round((prices[Math.floor(m)]+prices[Math.ceil(m)-1])/2)
}
const criteria='Та же марка и модель, год выпуска ±2 года. Для сравнения нужны хотя бы три цены.'
function offers(brand,model,year=null){
  if(!brand||!model) return []
  return cars.filter(c=>c.is_active!==0 && c.price>0 && c.brand===brand && c.model===model &&
    (year==null || (c.year!=null && Math.abs(year-c.year)<=2)))
}
function peers(c){
  if(!c.year) return []
  return offers(c.brand,c.model,c.year).filter(other=>other.id!==c.id &&
    (!c.generation||other.generation===c.generation) &&
    (!c.condition||other.condition===c.condition))
}
function badge(c){
  if(c.is_active===0) return '<span class="badge level">Снято с публикации</span>'
  if(c.delta==null) return c.condition==='Битый'?'<span class="badge rise">Битый</span>':''
  const [type,label]=c.delta<=-5?['fall',Math.round(-c.delta)+'% ниже медианы']:
    c.delta>=5?['rise',Math.round(c.delta)+'% выше медианы']:['level','Близко к медиане']
  return `<span class="badge ${type}">${icon(type)}${label}</span>`
}
function photo(c,src=c.cover,fallback=c.fallback){
  return `<div class="photo"><span>${src?'Фото недоступно':'Нет фотографии'}</span>
    ${src?`<img loading="lazy" referrerpolicy="no-referrer" alt="${esc(c.title)}" src="${esc(src)}" data-fallback="${esc(fallback)}">`:''}</div>`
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
function card(c){
  return `<article>
    ${photo(c)}${action(c,'saved')}
    <div class="info">
      <h2><button data-action="open" data-id="${esc(c.id)}">${esc(c.title)}</button></h2>
      <div class="price">${rub(c.price)}</div>
      ${badge(c)}
      <p>${summary(c)}</p>
      <footer>${icon('pin')}${esc(c.region||'Регион не указан')}${action(c,'compare')}</footer>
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
function market(){
  const rows=cars.filter(c=>c.is_active!==0&&c.price>0)
  if(!rows.length) return empty('Нет данных о ценах','В каталоге пока нет автомобилей с ценой.')
  const stats=distinct('body',rows).map(body=>{
    const group=rows.filter(c=>c.body===body)
    return {body,count:group.length,price:median(group)}
  }).sort((a,b)=>b.count-a.count)
  const max=Math.max(...stats.map(s=>s.price))
  return `<div class="panel summary"><h2>Медианная цена по типу кузова</h2>
    <p>Цены продавцов в каталоге. Объявлений с ценой — ${rows.length}, общая медиана — ${rub(median(rows))}. В разбивке учтены только машины с указанным кузовом.</p>
    ${stats.map(s=>`<div class="bar">${esc(s.body)} (${s.count})<b>${rub(s.price)}</b></div>
        <progress value="${s.price}" max="${max}"></progress>`).join('')}</div>`
}
function estimate(){
  return `<div class="panel summary"><h2>Сколько просят за похожие автомобили</h2>
    <p>По умолчанию сравниваем все годы выпуска модели. Если выбрать год, в выборку попадут машины с разницей до двух лет в обе стороны. Для медианы нужны хотя бы три цены.</p>
    <p>Сравнение по объявлениям не учитывает состояние, пробег и комплектацию. Нейросеть пока не подключена.</p>
    <form id="valuation">
      <label>Марка<select required name="make"><option value="">Выберите марку</option>${opts(distinct('brand'))}</select></label>
      <label>Модель<select required disabled name="series"><option value="">Выберите модель</option></select></label>
      <label>Год выпуска<select disabled name="year"><option value="">Все годы</option></select></label>
      <button class="primary">Найти аналоги</button>
    </form></div><div id="sample"></div>`
}
function updateYears(fields){
  const rows=offers(fields.make.value,fields.series.value)
  const years=[...new Set(rows.map(c=>c.year).filter(Number.isInteger))].sort((a,b)=>b-a)
  fields.year.innerHTML='<option value="">Все годы</option>'+opts(years)
  fields.year.disabled=!years.length
}
function sample(){
  const fields=$('#valuation').elements
  const year=fields.year.value?Number(fields.year.value):null
  const rows=offers(fields.make.value,fields.series.value,year)
  $('#sample').innerHTML=`<div class="panel"><h2>${rows.length>=3?'Медиана цен · '+rub(median(rows)):'Недостаточно аналогов для оценки'}</h2>
    <p>Найдено предложений с ценой — ${rows.length}</p></div><div class="grid">${rows.map(card).join('')}</div>`
}
function counters(){
  $('#savedCount').textContent=saved.size||''
  $('#compareCount').textContent=compare.size||''
}
function render(){
  counters()
  const catalog=['catalog','saved','deals'].includes(page)
  $('#catalogPanel').hidden=!catalog
  $('#extra').hidden=catalog
  $('.place').hidden=!catalog
  $('h1').textContent=titles[page]
  if(!catalog){
    $('#results').replaceChildren()
    $('#extra').innerHTML=({compare:comparison,market,estimate})[page]()
    return
  }
  $('#extra').replaceChildren()
  const rows=matches()
  $('h1').innerHTML+=`<span aria-live="polite">${rows.length}</span>`
  $('#area').textContent=$('#region').selectedOptions[0].text
  $('#sortName').textContent=$('#sort').selectedOptions[0].text
  $('#show').textContent='Показать · '+rows.length
  f.discount.parentElement.hidden=page==='deals'
  $('#explanation').hidden=page!=='deals'&&!f.discount.checked
  $('#explanation').textContent='Цена ниже медианы минимум на 5%. '+criteria+' Учитываем поколение и отметку об аварийном состоянии, если они есть.'
  $('.switch button:first-child').setAttribute('aria-pressed',!list)
  $('.switch button:last-child').setAttribute('aria-pressed',list)
  $('#results').className=list?'list':'grid'
  $('#results').innerHTML=rows.length?rows.slice(0,limit).map(card).join(''):
    page==='saved'&&!saved.size?empty('Здесь будут избранные автомобили','Нажмите на сердце на фотографии в каталоге.'):
    empty('Ничего не найдено','Измените запрос или расширьте диапазон поиска.',true)
  $('#more').hidden=rows.length<=limit
  $('#more').textContent='Показать ещё · '+Math.max(0,Math.min(batch,rows.length-limit))
}
function reset(){
  $form.reset()
  updateModels()
  $('#search').value=$('#region').value=''
  $('#sort').value=page==='deals'?'deal':'recent'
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
    updateModels()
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
  if(t.form?.id==='valuation'){
    $('#sample').replaceChildren()
    const fields=t.form.elements
    if(t===fields.make){
      const models=distinct('model',cars.filter(c=>c.brand===t.value))
      fields.series.disabled=!t.value
      fields.series.innerHTML='<option value="">Выберите модель</option>'+opts(models)
      if(models.length===1) fields.series.selectedIndex=1
    }
    if(t===fields.make||t===fields.series) updateYears(fields)
    return
  }
  if(t===f.brand) updateModels()
  if(t.inputMode==='numeric'){
    const digits=t.value.replace(/\D/g,'')
    t.value=!digits||t.name.startsWith('year')?digits:num(Number(digits))
  }
  limit=batch
  render()
})
document.addEventListener('submit',e=>{
  e.preventDefault()
  if(e.target.id==='valuation') sample()
  else $('#aside').classList.remove('expanded')
})
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-action]')
  if(!button) return
  const {action:key,id}=button.dataset
  const c=byId.get(id)
  if(key==='open') return details(c)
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
    for(const set of [saved,compare]) for(const id of set) if(!byId.has(id)) set.delete(id)
    for(const c of cars){
      c.title=[joinName(c),c.year].filter(Boolean).join(', ')
      const similar=peers(c)
      if(c.price>0&&similar.length>=3){
        c.reference=median(similar)
        c.peerCount=similar.length
        c.delta=(c.price-c.reference)*100/c.reference
      }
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
