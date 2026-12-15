// Индекс строится один раз по снимку каталога. Цифры в кодах моделей и поколений значимы.
const letters = {
  а:'a',б:'b',в:'v',г:'g',д:'d',е:'e',ё:'e',ж:'zh',з:'z',и:'i',й:'y',к:'k',л:'l',м:'m',
  н:'n',о:'o',п:'p',р:'r',с:'s',т:'t',у:'u',ф:'f',х:'h',ц:'ts',ч:'ch',ш:'sh',щ:'sch',
  ь:'',ъ:'',ы:'y',э:'e',ю:'yu',я:'ya'
}
const aliases = {
  'бмв':'bmw','мерс':'mercedes','мерседес':'mercedes','бенц':'benz',
  'фольксваген':'volkswagen','фольцваген':'volkswagen','фольц':'volkswagen','vw':'volkswagen',
  'тойота':'toyota','тоёта':'toyota','кия':'kia','хендай':'hyundai','хёндай':'hyundai','хундай':'hyundai',
  'джили':'geely','хавейл':'haval','хавал':'haval','чери':'chery','черри':'chery',
  'эксид':'exeed','джейку':'jaecoo','зикр':'zeekr','порше':'porsche','порш':'porsche',
  'кашкай':'qashqai','джимни':'jimny','тигго':'tiggo','джолион':'jolion','кулрей':'coolray',
  'майбах':'maybach','бентли':'bentley','кадиллак':'cadillac','туксон':'tucson','туссан':'tucson',
  'икс':'x','джетта':'jetta','белджи':'belgee','хайлендер':'highlander','хайлюкс':'hilux',
  'каен':'cayenne','кайен':'cayenne','сельтос':'seltos','поло':'polo','камри':'camry','шкода':'skoda',
  'мск':'москва','питер':'санктпетербург','спб':'санктпетербург','moscow':'москва'
}
function searchTerms(text){
  const words=String(text||'').toLowerCase().match(/[a-zа-яё0-9]+/g)||[]
  return words.map(word=>(Object.hasOwn(aliases,word)?aliases[word]:word)
    .replace(/^(ку|кью)(?=\d)/,'q').replace(/^сх(?=\d)/,'cx').replace(/^х(?=\d)/,'x')
    .replace(/[а-яё]/g,ch=>letters[ch])).filter(Boolean)
}
function oneTypo(a,b){
  if(Math.max(a.length,b.length)<4 || Math.abs(a.length-b.length)>1 || /\d/.test(a+b)) return false
  let i=0
  while(i<a.length && a[i]===b[i]) i++
  if(a.length!==b.length) return a.slice(i+Number(a.length>b.length))===b.slice(i+Number(b.length>a.length))
  return a.slice(i+1)===b.slice(i+1) ||
    (a[i]===b[i+1] && a[i+1]===b[i] && a.slice(i+2)===b.slice(i+2))
}
function searchIndex(c){
  const generation=(c.generation||'').split('(')[0].trim()
  const name=joinName(c)
  const place=searchTerms(c.location).filter(word=>!/^\d/.test(word))
  const fields=[c.brand,c.model,generation,c.region,c.year]
  const words=new Set(fields.flatMap(searchTerms))
  for(const word of place) words.add(word)
  for(const field of [c.brand,c.model,name,c.region,name+' '+generation]){
    if(field) words.add(searchTerms(field).join(''))
  }
  return {words:[...words],generation}
}
function filterByQuery(rows,query){
  const terms=searchTerms(query)
  if(!terms.length) return rows
  if(terms.length===1 && /^\d{5,}$/.test(terms[0])) return rows.filter(c=>c.id.includes(terms[0]))
  const matches=(c,fuzzy)=>terms.every(term=>c.search.words.some(word=>
    term===word || (!/^\d+$/.test(term) && word.startsWith(term)) ||
    (/^\d$/.test(term) && String(c.model).startsWith(term)) || (fuzzy && oneTypo(term,word))))
  const exact=rows.filter(c=>matches(c,false))
  return exact.length?exact:rows.filter(c=>matches(c,true))
}

function setupSearch(input,menu,refresh){
  const recent=restore('recent')
  let selected=-1
  function remember(){
    const value=input.value.trim()
    if(!value) return
    recent.delete(value)
    recent.add(value)
    while(recent.size>5) recent.delete(recent.values().next().value)
    try { localStorage.setItem('autoscope.recent',JSON.stringify([...recent])) } catch {}
  }
  function close(){
    selected=-1
    menu.hidden=true
    input.setAttribute('aria-expanded','false')
    input.removeAttribute('aria-activedescendant')
  }
  function show(rows){
    close()
    menu.replaceChildren()
    if(document.activeElement!==input) return
    const query=input.value.trim()
    const choices=new Map()
    if(!query){
      for(const label of [...recent].reverse()) choices.set(label,'')
    }else{
      const terms=searchTerms(query)
      for(const c of rows){
        const name=joinName(c)
        const version=[name,c.search.generation].filter(Boolean).join(' ')
        const labels=[c.brand,name,version,c.region]
        if(c.region) labels.push(name+' '+c.region)
        if(c.region && terms.length>2) labels.push(version+' '+c.region)
        for(const label of new Set(labels)){
          if(!label) continue
          const words=searchTerms(label)
          words.push(words.join(''))
          if(label.startsWith(name)) words.push(searchTerms(name).join(''))
          if(terms.every(t=>words.some(w=>w.startsWith(t)||oneTypo(t,w))))
            choices.set(label,(choices.get(label)||0)+1)
        }
      }
    }
    if(!choices.size) return
    const items=[...choices].sort((a,b)=>b[1]-a[1]).slice(0,6)
    menu.innerHTML='<div class="suggest-title">'+(query?'Подсказки':'Недавние запросы')+'</div>'+
      items.map(([label,count],i)=>'<div role="option" id="choice-'+i+'" aria-selected="false" data-value="'+
        esc(label)+'">'+icon(query?'search':'clock')+'<span>'+esc(label)+'</span><small>'+count+'</small></div>').join('')
    menu.hidden=false
    input.setAttribute('aria-expanded','true')
  }
  function choose(option){
    if(option) input.value=option.dataset.value
    remember()
    close()
    refresh()
  }
  input.addEventListener('focus',()=>show(matches()))
  input.addEventListener('blur',close)
  input.addEventListener('keydown',e=>{
    if(e.key==='Escape' && !menu.hidden){
      e.preventDefault()
      close()
    }else if(e.key==='Enter'){
      e.preventDefault()
      choose(menu.hidden?null:menu.querySelector('[aria-selected=true]'))
    }else if(['ArrowUp','ArrowDown'].includes(e.key)){
      if(menu.hidden) show(matches())
      if(menu.hidden) return
      e.preventDefault()
      const items=menu.querySelectorAll('[role=option]')
      const step=e.key==='ArrowDown'?1:-1
      selected=selected<0?(step>0?0:items.length-1):(selected+step+items.length)%items.length
      items.forEach((el,i)=>el.setAttribute('aria-selected',i===selected))
      input.setAttribute('aria-activedescendant',items[selected].id)
    }
  })
  menu.addEventListener('mousedown',e=>e.preventDefault())
  menu.addEventListener('click',e=>{
    const option=e.target.closest('[role=option]')
    if(option) choose(option)
  })
  return {show,close,remember}
}
