let current, requestNumber=0
const zoom=$('#zoom')

function toggleZoom(){
  if(zoom.open){
    moveStageBack()
    zoom.close()
  }else{
    const stage=$('.stage')
    stage.querySelector('.enlarge').setAttribute('aria-label','Закрыть просмотр')
    zoom.append(stage)
    zoom.showModal()
  }
}
function moveStageBack(){
  const stage=zoom.querySelector('.stage')
  if(!stage) return
  stage.querySelector('.enlarge').setAttribute('aria-label','Увеличить фото')
  dialog.querySelector('.gallery').prepend(stage)
}
zoom.addEventListener('cancel',moveStageBack)

function gallery(c,photos){
  const multiple=photos.length>1
  return `<section class="gallery" aria-label="Фотографии автомобиля">
    <div class="stage">
      ${photo(c,photos[0]||null,null)}
      ${photos.length?`<button class="enlarge" aria-label="Увеличить фото">
        <svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4H4v5m0 6v5h5m6 0h5v-5m0-6V4h-5"/></svg>
        ${icon('x')}</button>`:''}
      ${multiple?`<button class="prev" aria-label="Предыдущее фото" data-step="-1">${icon('down')}</button>
      <button class="next" aria-label="Следующее фото" data-step="1">${icon('down')}</button>
      <span class="counter" aria-live="polite"></span>`:''}
    </div>
    ${multiple?`<div class="thumbs" title="Листать фото можно стрелками ← и →"></div>`:''}
  </section>`
}
function showAngle(index){
  const {c,photos}=current
  if(photos.length<2) return
  const i=(index+photos.length)%photos.length
  if(i!==current.index) $('.stage .photo').outerHTML=photo(c,photos[i],null)
  current.index=i
  $('.counter').textContent=(i+1)+' / '+photos.length
  const start=Math.max(0,Math.min(i-2,photos.length-6))
  if(start===current.start){
    dialog.querySelectorAll('.thumbs button').forEach(b=>b.setAttribute('aria-pressed',Number(b.dataset.angle)===i))
    return
  }
  current.start=start
  const focus=dialog.querySelector('.thumbs button:focus')
  $('.thumbs').innerHTML=photos.slice(start,start+6).map((src,n)=>
    `<button data-angle="${start+n}" aria-label="Фото ${start+n+1}" aria-pressed="${start+n===i}">${photo(c,src,null)}</button>`).join('')
  if(focus) $('.thumbs button[aria-pressed=true]').focus({preventScroll:true})
}
document.addEventListener('keydown',e=>{
  if(dialog.open&&current&&(e.key==='ArrowLeft'||e.key==='ArrowRight')){
    e.preventDefault()
    showAngle(current.index+(e.key==='ArrowLeft'?-1:1))
  }
})
function handleGallery(e){
  if(e.target===zoom||e.target.closest('.enlarge, .stage img')) return toggleZoom()
  const b=e.target.closest('button')
  if(!b) return
  if(b.hasAttribute('data-step')) showAngle(current.index+Number(b.dataset.step))
  if(b.hasAttribute('data-angle')) showAngle(Number(b.dataset.angle))
  if(b.hasAttribute('aria-controls')){
    for(const tab of dialog.querySelectorAll('[aria-controls]')){
      tab.setAttribute('aria-pressed',tab===b)
      document.getElementById(tab.getAttribute('aria-controls')).hidden=tab!==b
    }
    dialog.scrollTop=0
    if(b.getAttribute('aria-controls')!=='description'){
      $('.sections').scrollIntoView({block:'start'})
    }
  }
}
dialog.addEventListener('click',handleGallery)
zoom.addEventListener('click',handleGallery)
function information(c,{description,parameters,equipment}){
  const fields=Object.entries({
    'Год выпуска':c.year,'Пробег':c.km!=null?km(c.km):null,
    'Поколение':c.generation,'Комплектация':c.trim,'Модификация':c.modification,
    'Тип кузова':c.body,'Цвет':c.color,'Тип двигателя':c.fuel,'Объём двигателя':c.engine,
    'Мощность':c.power,'Коробка передач':c.gearbox,'Привод':c.drive,'Состояние':c.condition,
    ...parameters
  }).filter(([,v])=>v!=null&&v!=='')
  const groups=Object.entries(equipment)
  return `<div class="sections">
    <button aria-controls="description" aria-pressed="true">Описание</button>
    <button aria-controls="features" aria-pressed="false">Характеристики <span>${fields.length}</span></button>
    <button aria-controls="options" aria-pressed="false">Опции <span>${Object.values(equipment).flat().length}</span></button>
  </div>
  <p id="description">${esc(description||'В этом объявлении нет описания.')}</p>
  <dl hidden id="features">${fields.map(([key,v])=>`<div><dt>${esc(key)}</dt><dd>${esc(v)}</dd></div>`).join('')||'<dt>Характеристики не указаны</dt>'}</dl>
  <div hidden id="options">${groups.map(([section,items])=>`<section><h3>${esc(section)}</h3>
    <ul>${items.map(item=>`<li>${esc(item)}</li>`).join('')}</ul></section>`).join('')||'<p>Опции не указаны</p>'}</div>`
}
function link(url,label){
  return url?`<a class="link" target="_blank" rel="noopener noreferrer" href="${esc(url)}">${esc(label)} ↗</a>`:esc(label)
}
function sellerCard(s){
  return `<section class="box seller">
    <h3>Продавец</h3>
    <div class="identity">
      <span class="avatar">${esc(s.name?.[0]||'—')}</span>
      <div><strong>${link(s.url,s.name||'Имя не указано')}</strong><div>${esc(s.type)}</div></div>
      <div class="rating">${s.rating?`<strong><span>★</span> ${esc(s.rating)}</strong>`:''}<div>${esc(s.reviews)}</div></div>
    </div>
    ${s.contact_person?`<div class="contact">Контактное лицо · ${esc(s.contact_person)}</div>`:''}
  </section>`
}
function assessmentText(c){
  const ai=c.assessment.estimate
  if(ai){
    const delta=ai.delta_percent
    const diff=delta==null?'Цена продавца не указана.':delta===0?'Цена продавца совпадает с оценкой.':
      `Цена продавца на <b>${num(Math.abs(delta))}% ${delta<0?'ниже':'выше'}</b> оценки.`
    return `Расчётный диапазон: <b>${rub(ai.range_rub[0])} – ${rub(ai.range_rub[1])}</b>. ${diff}`
  }
  if(c.assessment.explanation) return esc(c.assessment.explanation)
  if(c.is_active===0) return 'Объявление больше не участвует в сравнении цен.'
  if(!c.price) return 'Продавец не указал цену. Сравнить предложение с аналогами пока нельзя.'
  if(!c.year||!c.model||!c.brand) return 'Для сравнения нужны марка, модель и год выпуска автомобиля.'
  if(!c.reference){
    const found=['Других похожих объявлений с ценой нет.','Есть только одно похожее объявление с ценой.','Есть только два похожих объявления с ценой.']
    return found[c.peerCount]+' Для оценки нужны хотя бы три.'
  }
  const diff=c.price-c.reference
  const difference=diff?`Продавец просит на <b>${rub(Math.abs(diff))} ${diff<0?'меньше':'больше'}</b>.`:'Цена совпадает с медианой.'
  return `Медиана цен аналогов — <b>${rub(c.reference)}</b>. ${difference}
    Предложений дороже — ${c.assessment.moreExpensive} из ${c.peerCount}.`
}
function valuation(c){
  const notes=[]
  if(c.assessment.estimate) notes.push(...(c.assessment.estimate.warnings||[]))
  if(c.is_active!==0 && c.ai_assessment?.unavailable) notes.push('Нейросеть: '+c.ai_assessment.unavailable)
  if(c.condition==='Битый') notes.push('Автомобиль отмечен как битый. Уточните объём повреждений и стоимость ремонта.')
  if(c.km==null) notes.push('Пробег в объявлении не указан.')
  if(c.is_active!==0 && !c.assessment.estimate && !c.assessment.explanation && c.year && c.model && c.price){
    notes.push('Сравниваем ту же модель с разницей в возрасте до двух лет. Учитываем поколение и состояние, если они указаны.')
  }
  return `<section class="box forecast">
    ${assessment(c,true)}
    <p>${assessmentText(c)}</p>
    ${notes.map(note=>`<small>${esc(note)}</small>`).join('')}
  </section>`
}
function historyBlock(data){
  if(data.history.length<2) return ''
  return `<section class="box history"><h3>История цены</h3>
    ${data.history.map(h=>`<div class="bar">${esc(date(h.observed_at)||'Первая цена')}<b>${rub(h.price_rub)}</b></div>`).join('')}</section>`
}
function renderBuyerAdvice(container,data){
  container.replaceChildren()
  function element(tag,text,parent=container){
    const node=document.createElement(tag)
    node.textContent=text
    parent.append(node)
    return node
  }
  if(data.question) element('p',data.question)
  if(Number.isInteger(data.mileage_km)) element('p','Пробег по объявлению — '+num(data.mileage_km)+' км.')
  if(data.coverage==='model'){
    element('h4','Возможные слабые места этой версии')
    element('small','По данным источников; наличие неисправности устанавливают при осмотре.')
  }else if(data.coverage==='component'){
    element('h4','Проверки по указанным характеристикам')
    element('small','Для точной версии пока нет сведений о характерных неисправностях.')
  }else{
    element('h4','Общие проверки автомобиля')
  }
  const checks=element('ul','')
  for(const check of data.checks){
    const item=element('li','',checks)
    if(data.status==='ok'&&data.focus&&check===data.checks[0]){
      const priority=element('small','В первую очередь',item)
      priority.className='advice-priority'
    }
    element('strong',check.risk||check.check,item)
    if(check.risk) element('p','Что проверить: '+check.check,item)
    if(check.mileage_basis){
      const label=check.mileage_priority==='high'?'Приоритет по пробегу. ':
        check.mileage_priority==='below'?'Пробег ниже ориентира. ':''
      const mileage=element('p',label+check.mileage_basis,item)
      mileage.className='advice-mileage'
    }
    element('p',check.why,item)
    const source=new URL(check.source)
    if(source.protocol==='https:'){
      const labels={review:'Обзор специалистов',schedule:'Регламент / руководство',bulletin:'Бюллетень производителя'}
      const anchor=element('a',(labels[check.source_kind]||'Источник')+' ↗',item)
      anchor.href=source.href
      anchor.target='_blank'
      anchor.rel='noopener noreferrer'
    }
  }
  if(data.status==='ok'){
    element('h4','Продавец утверждает')
    if(data.seller_claims.length){
      const claims=element('ul','')
      for(const quote of data.seller_claims) element('li','«'+quote+'»',claims)
    }else element('small','Подтверждённых технических цитат не выделено.')
    const details=element('details','')
    details.className='advice-unknowns'
    element('summary','Чего не знаем',details)
    const unknowns=element('ul','',details)
    for(const unknown of data.unknowns) element('li',unknown,unknowns)
  }
  element('small','Рекомендации требуют подтверждения при осмотре автомобиля.')
}
function buyerAdvice(c,data,token){
  if(!data) return
  const panel=dialog.querySelector('.buyer-advice')
  panel.hidden=false
  const content=panel.querySelector('.advice-content')
  const status=panel.querySelector('.advice-status')
  const button=panel.querySelector('button')
  const messages={
    ok:'Разбор готов.',
    unavailable:'Локальная модель недоступна. Чек-лист сохранён.',
    timeout:'Модель не успела ответить. Чек-лист сохранён.',
    invalid_response:'Ответ модели не прошёл проверку. Чек-лист сохранён.',
    no_sources:'Подходящих источников по этой теме нет.'
  }
  renderBuyerAdvice(content,data)
  button.addEventListener('click',async()=>{
    button.disabled=true
    status.textContent='Локальная модель готовит разбор…'
    try{
      const response=await fetch('/api/cars/'+encodeURIComponent(c.id)+'/advice',{
        method:'POST',headers:{'Content-Type':'application/json'},body:'{}'
      })
      if(!response.ok) throw new Error('HTTP '+response.status)
      const result=await response.json()
      if(token!==requestNumber||!dialog.open) return
      if(result.status==='ok') renderBuyerAdvice(content,result)
      else renderBuyerAdvice(content,data)
      status.textContent=messages[result.status]||'Разбор недоступен. Чек-лист сохранён.'
    }catch(error){
      if(token!==requestNumber||!dialog.open) return
      renderBuyerAdvice(content,data)
      status.textContent='Не удалось получить разбор. Чек-лист сохранён.'
    }finally{
      if(token===requestNumber&&dialog.open) button.disabled=false
    }
  })
}
async function details(c){
  const token=++requestNumber
  current=null
  const close=`<button data-action="close" aria-label="Закрыть" autofocus>${icon('x')}</button>`
  dialog.innerHTML=`<div class="sheet"><div class="detailHead"><div><h2 id="carTitle">${esc(c.title)}</h2>
    <div class="meta">${icon('pin')}${esc(join([c.region,date(c.first_seen_at)&&'Добавлено '+date(c.first_seen_at)]))}
    <span class="demo">${c.is_active===0?'Снято с публикации':c.is_active===1?'Было активно при проверке':'Активность не проверена'}</span></div></div>
    ${action(c,'saved',true)}${action(c,'compare',true)}${close}
    </div><div class="bodyContent">Загружаем объявление…</div></div>`
  dialog.showModal()
  dialog.scrollTop=0
  try{
    const data=await api('/'+encodeURIComponent(c.id))
    if(token!==requestNumber||!dialog.open) return
    current={c,photos:data.photos,index:0}
    $('.bodyContent').innerHTML=`<div class="columns">
      <div>${gallery(c,data.photos)}${information(c,data)}</div>
      <div class="overview">
        <section class="box asking">
          <h3>Цена продавца</h3>
          <div><strong class="price">${rub(c.price)}</strong>${priceBadge(c)}</div>
          <p>${summary(c)}</p>
          ${data.url?link(data.url,'Открыть на Авито'):''}
        </section>
        ${valuation(c)}
        <section class="box buyer-advice" hidden>
          <h3>Что проверить перед покупкой?</h3>
          <div class="advice-content"></div>
          <button type="button" class="advice-explain">Объяснить</button>
          <p class="advice-status" role="status"></p>
        </section>
        ${sellerCard(data.seller)}
        <section class="box address"><h3>Место осмотра</h3>
          <p>${esc(c.location||'Не указано')}</p>
          <small>№ ${esc(c.id)}${data.last_checked_at?' · Проверено '+esc(date(data.last_checked_at)):''}</small>
        </section>
        ${historyBlock(data)}
      </div>
    </div>`
    buyerAdvice(c,data.advice,token)
    showAngle(0)
    dialog.scrollTop=0
  }catch(error){
    if(token!==requestNumber||!dialog.open) return
    console.error(error)
    $('.bodyContent').innerHTML='Не удалось загрузить объявление. Закройте карточку и попробуйте ещё раз.'
  }
}
