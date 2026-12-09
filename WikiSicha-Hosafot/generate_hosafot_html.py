#!/usr/bin/env python3
"""Generate WikiSicha's consolidated Hosafot reading pages from Hosafot.csv.
No AI, PDF access, network access, or spreadsheet modification required.
Usage: python generate_hosafot_html.py Hosafot.csv --page hosafotshmotall --out-dir .
Omit --page to generate every existing HTML Page value in the CSV.
"""
from __future__ import annotations
import argparse, csv, html, re
from collections import OrderedDict
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

FIELDS=['#','HTML Page','Order','Heading','Volume','Page','URL PgNum','Header','Subject','URL','HosafaId','SubId','Entry Type','Type','End Page','TOC Orig','English Summary','Hebrew Summary','Origin','Stage','Status','Run ID','Start Time','End Time','Notes','HTML Commit']
TITLES={'hosafotshmotall':('Shmot','שמות'),'hosafotvayikraall':('Vayikra','ויקרא'),'hosafotbamidbarall':('Bamidbar','במדבר'),'hosafotdevarimall':('Devarim','דברים')}
HEADINGS={'Shmot':'שמות','Chof Dalet Tevet':'כ״ד טבת','Rosh Chodesh Shvat':'ראש חודש שבט','Va’eira':'וארא','Bo':'בא','Yud Shvat':'י׳ שבט','Beshalach':'בשלח','Yitro':'יתרו','Mishpatim':'משפטים','Terumah':'תרומה','Tetzaveh':'תצוה','Tisa':'תשא','Vayakhel':'ויקהל','Pekudei':'פקודי','Adar':'אדר','Purim':'פורים','Tu B’shvat':'ט״ו בשבט'}

def esc(s): return html.escape(str(s or ''),quote=True)
def is_header(r): return r['Header'].strip()=='1' or r['Type'].lower()=='header'
def order(r): return Decimal(r['Order'] or '0')
STAGES={'':0,'Unprocessed':0,'Sourced':1,'Summarized':2,'Validated':3,'Generated':4}
def stage(r): return STAGES[r['Stage']]
def read_rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        if reader.fieldnames!=FIELDS: raise ValueError('CSV columns differ from the agreed 26-column schema')
        rows=list(reader)
    ids=set(); keys=set()
    for r in rows:
        if not r['#'] or r['#'] in ids: raise ValueError('Missing/duplicate # '+r['#'])
        ids.add(r['#']); order(r)
        if not r['HTML Page']: raise ValueError('Missing HTML Page: '+r['#'])
        if is_header(r):
            if r['HosafaId'] or r['SubId']: raise ValueError('Header has document ID: '+r['#'])
            continue
        if bool(r['HosafaId'])!=bool(r['SubId']): raise ValueError('Incomplete ID: '+r['#'])
        if r['HosafaId']:
            key=(r['HosafaId'],r['SubId'])
            if key in keys: raise ValueError('Duplicate key: '+str(key))
            keys.add(key)
            if not re.fullmatch(r'\d{4}(?:\.\d{4})*',r['SubId']): raise ValueError('Invalid SubId: '+str(key))
            if stage(r)>=2 and (not r['English Summary'] or '\n' not in r['Hebrew Summary']): raise ValueError('Incomplete bilingual content: '+r['#'])
    for r in rows:
        if r['HosafaId']:
            if (r['HosafaId'],'0000') not in keys: raise ValueError('Missing main row: '+r['HosafaId'])
            if '.' in r['SubId'] and (r['HosafaId'],r['SubId'].rsplit('.',1)[0]) not in keys: raise ValueError('Missing parent: '+r['SubId'])
    return rows

def html_entry(r,level):
    key=(r['HosafaId']+'-'+r['SubId']) if r['HosafaId'] else 'legacy-'+r['#']
    he,sep,hs=r['Hebrew Summary'].partition('\n'); he=he if sep and he else (r['TOC Orig'] or r['Subject']); hs=hs if sep else ''
    pending=stage(r)<2
    pp=r['Page']+('–'+r['End Page'] if r['End Page'] and r['End Page']!=r['Page'] else '')
    tooltip_en=f'Likkutei Sichos · Vol. {r["Volume"]} · p. {pp}'+(' · existing reference, not yet reviewed' if pending else '')
    tooltip_he=f'לקוטי שיחות · כרך {r["Volume"]} · עמ׳ {pp}'+(' · טרם נבדק' if pending else '')
    url=r['URL']; valid=urlparse(url).scheme in ('https','http') and bool(urlparse(url).netloc)
    def link(t,tip): return f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer" title="{esc(tip)}">{esc(t)}</a>' if valid else f'<span>{esc(t)}</span>'
    vol=lambda lang: f'<span class="volume-label">{"כרך" if lang=="he" else "Vol."} {esc(r["Volume"])}</span>' if level==3 and r['Volume'] else ''
    orig=f' data-toc="{esc(r["TOC Orig"])}"'
    return f'<div class="entry" id="{esc(key)}"{orig}><h{level} class="en">{link(r["Subject"],tooltip_en)}{vol("en")}</h{level}><h{level} class="he" lang="{"he" if sep or r["TOC Orig"] else "en"}">{link(he,tooltip_he)}{vol("he")}</h{level}><p class="summary en">{esc(r["English Summary"])}</p><p class="summary he" lang="he">{esc(hs)}</p></div>'

def doc_html(group):
    main=next((r for r in group if r['SubId']=='0000'),group[0]); complete=all(stage(r)>=2 for r in group); group=sorted(group,key=lambda r:r['SubId']) if complete else group
    vol=main['Volume']; section=main['Heading']; prefix=f'<section class="document" data-volume="{esc(vol)}" data-heading="{esc(section)}" data-heading-he="{esc(HEADINGS.get(section,section))}" data-reviewed="{str(complete).lower()}">'
    body=html_entry(main,3)
    if len(group)>1:
        body+='<div class="children">'
        for r in group:
            if r is main:continue
            depth=r['SubId'].count('.')
            indent=depth if depth else (1 if r['Entry Type']=='Subtopic' else 0)
            level=5 if r['Entry Type']=='Subtopic' or depth else 4
            body+=f'<div class="topic{" addition" if indent else ""}" style="--depth:{indent}">'+html_entry(r,level)+'</div>'
        body+='</div>'
    return prefix+body+'</section>'

def generate(rows,page):
    title,hetitle=TITLES.get(page,(page,page)); selected=sorted([r for r in rows if r['HTML Page']==page],key=order)
    vols=sorted({r['Volume'] for r in selected if r['Volume']},key=lambda v:int(v) if v.isdigit() else 9999)
    chunks=[]; group=[]; last=None; header=None; pending=0
    def flush():
        nonlocal group
        if group:chunks.append(doc_html(group));group=[]
    def start_section(r):
        h=r['Heading'] or r['Subject']; return f'<h2 class="section-heading" data-section="{esc(h)}"><span class="en">{esc(h)}</span><span class="he">{esc(HEADINGS.get(h,h))}</span></h2>'
    for r in selected:
        if is_header(r):
            flush();chunks.append(start_section(r));last=None;header=r['Heading'];continue
        if r['Origin']=='Original' and stage(r)<2:pending+=1
        key=r['HosafaId'] or 'legacy-'+r['#']
        if key!=last:flush();last=key
        group.append(r)
    flush()
    opts='<option value="all">All volumes</option>'+''.join(f'<option value="{esc(v)}">Volume {esc(v)}</option>' for v in vols)
    notice=(f'<div class="checkpoint"><p class="en">Working index: {pending} original subjects still await source verification and bilingual summaries. Existing links for these subjects are retained as supplied; Hebrew summaries appear as they are completed.</p><p class="he">אינדקס בעבודה: {pending} נושאים מקוריים עדיין ממתינים לאימות המקור ולסיכומים בעברית ובאנגלית.</p></div>' if pending else '')
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>WikiSicha — {esc(title)} Hosafot</title><style>{CSS}</style></head><body data-lang="en" data-summaries="visible"><main><header><div class="eyebrow en">WikiSicha / Hosafot</div><div class="eyebrow he">ויקישיחה / הוספות</div><h1 class="en">{esc(title)}</h1><h1 class="he">{esc(hetitle)}</h1><h2 class="en">Hosafot</h2><h2 class="he">הוספות</h2><div class="controls" aria-label="Language"><button type="button" data-choice="en" aria-pressed="true">English</button><button type="button" data-choice="he" aria-pressed="false" lang="he">עברית</button></div><div class="searchbar"><input type="search" id="topic-search" aria-label="Search subjects and summaries" placeholder="Search subjects and summaries…"><select id="volume-filter" aria-label="Volume">{opts}</select><button id="summary-toggle" type="button" aria-pressed="false">Hide summaries</button></div><p id="search-status" class="search-status" aria-live="polite"></p>{notice}</header><div id="index">{''.join(chunks)}</div><div id="results" class="search-results" hidden></div></main><script>{JS}</script></body></html>'''

def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('csv',type=Path);a.add_argument('--page',action='append');a.add_argument('--out-dir',type=Path,default=Path('.'));args=a.parse_args();rows=read_rows(args.csv)
    pages=args.page or list(dict.fromkeys(r['HTML Page'] for r in rows));args.out_dir.mkdir(parents=True,exist_ok=True)
    for page in pages:
        if not re.fullmatch(r'[A-Za-z0-9_-]+',page):raise ValueError('Invalid page name')
        if not any(r['HTML Page']==page for r in rows):raise ValueError('Unknown page '+page)
        out=args.out_dir/(page+'.html');out.write_text(generate(rows,page),encoding='utf-8');print(out)

CSS=r'''*{box-sizing:border-box}body{margin:0;background:#fff;color:#25292d;font-family:system-ui,-apple-system,Arial,sans-serif;line-height:1.65}main{max-width:850px;margin:auto;padding:40px 28px 64px}header{border-bottom:1px solid #c8cdd1;padding-bottom:22px}.eyebrow{font-size:12px;letter-spacing:.12em;text-transform:uppercase;color:#666c73;font-weight:600}h1{font-family:Georgia,serif;font-size:clamp(30px,5vw,45px);line-height:1.15;color:#233b51;margin:12px 0}h2{font-size:22px;color:#233b51;margin:0 0 8px}p{margin:0 0 10px}.controls,.searchbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:18px}button,input,select{font:inherit;font-size:14px;border:1px solid #aeb8c0;border-radius:5px;padding:8px 12px;background:white;color:#233b51}button{cursor:pointer}button[aria-pressed=true]{background:#233b51;color:white;border-color:#233b51}.searchbar input{flex:1;min-width:180px}.search-status{font-size:13px;color:#59616a;margin:8px 0 0}.checkpoint{font-size:13px;color:#59616a;margin-top:12px}.checkpoint p{margin:0}.section-heading{font-size:26px;margin:32px 0 2px;font-weight:650;color:#233b51}.document{padding:26px 0;border-bottom:1px solid #b9c1c7}.document h3,.document h4,.document h5{line-height:1.4;margin:0 0 7px}.document h3{font-size:23px;font-weight:650;color:#344e41}.document h4{font-size:19px;font-weight:600;color:#285780}.document h5{font-size:16px;font-weight:600;color:#285780}.document a,.search-result a{color:inherit;text-decoration:none}.document a:hover,.search-result a:hover{text-decoration:underline;text-underline-offset:3px}.children{margin-inline-start:24px}.topic{margin:24px 0 0}.addition{margin-inline-start:calc(24px * var(--depth,1))}.addition p{font-size:14px}.summary{max-width:75ch;margin-bottom:0}.summary:empty{display:none!important}.volume-label{display:inline-block;margin-inline-start:.65em;font-size:12px;font-weight:500;color:#68737a;white-space:nowrap;vertical-align:middle}.he{display:none}body[data-lang=he] .en{display:none}body[data-lang=he] .he{display:block}body[data-lang=he] main{direction:rtl}body[data-lang=he] h1{font-family:Arial,sans-serif}.search-result{padding:18px 0;border-bottom:1px solid #d8d4cb}.search-result h3{font-size:18px;color:#285780;margin:0 0 7px}.search-context{font-size:12px;color:#68737a;margin-bottom:5px}[hidden]{display:none!important}body[data-summaries=hidden] .summary{display:none!important}body[data-summaries=hidden] .document{padding-block:16px}body[data-summaries=hidden] .topic{margin-block:10px}body[data-summaries=hidden] .search-result{padding-block:12px}a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid #436b91;outline-offset:3px}@media(max-width:600px){main{padding:24px 16px}.children{margin-inline-start:12px}.addition{margin-inline-start:calc(12px * var(--depth,1))}.document h3{font-size:20px}.document h4{font-size:18px}.document{padding:22px 0}.searchbar input{flex-basis:100%}}'''
JS=r'''const input=document.getElementById('topic-search'),filter=document.getElementById('volume-filter'),toggle=document.getElementById('summary-toggle'),status=document.getElementById('search-status'),results=document.getElementById('results'),index=document.getElementById('index');const docs=[...index.querySelectorAll('.document')],heads=[...index.querySelectorAll('.section-heading')];const normalize=t=>t.toLowerCase().normalize('NFD').replace(/[\u0591-\u05bd\u05bf-\u05c7]/g,'').replace(/[\u2018\u2019\u05f3]/g,"'").replace(/[\u201c\u201d\u05f4]/g,'"');function render(){const he=document.body.dataset.lang==='he',lang=he?'he':'en',hidden=document.body.dataset.summaries==='hidden',q=normalize(input.value.trim()),v=filter.value;input.placeholder=he?'חיפוש נושאים וסיכומים…':'Search subjects and summaries…';input.setAttribute('aria-label',input.placeholder);filter.setAttribute('aria-label',he?'כרך':'Volume');for(const o of filter.options)o.text=o.value==='all'?(he?'כל הכרכים':'All volumes'):(he?'כרך ':'Volume ')+o.value;toggle.textContent=he?(hidden?'הצג סיכומים':'הסתר סיכומים'):(hidden?'Show summaries':'Hide summaries');toggle.setAttribute('aria-pressed',String(hidden));results.replaceChildren();results.hidden=!q;index.hidden=!!q;let count=0;for(const doc of docs){const ok=v==='all'||doc.dataset.volume===v;doc.hidden=!ok;if(!q||!ok)continue;for(const entry of doc.querySelectorAll('.entry')){const text=normalize(entry.textContent+' '+(entry.dataset.toc||''));if(!q.split(/\s+/).every(w=>text.includes(w)))continue;count++;const article=document.createElement('article');article.className='search-result';const meta=document.createElement('div');meta.className='search-context';meta.textContent=(he?doc.dataset.headingHe:doc.dataset.heading)+' · '+(he?'כרך ':'Vol. ')+doc.dataset.volume;const h=document.createElement('h3');const heading=entry.querySelector('h3.'+lang+',h4.'+lang+',h5.'+lang);if(heading){const a=heading.querySelector('a');if(a)h.append(a.cloneNode(true));else h.textContent=heading.textContent;}const p=document.createElement('p');p.className='summary';p.textContent=entry.querySelector('p.'+lang)?.textContent||'';article.append(meta,h,p);results.append(article);}}for(const head of heads){let n=head.nextElementSibling,visible=false;while(n&&!n.classList.contains('section-heading')){if(n.classList.contains('document')&&!n.hidden)visible=true;n=n.nextElementSibling;}head.hidden=!visible;}status.textContent=q?(he?count+' תוצאות':count+' matching entries'):'';if(q&&!count){const p=document.createElement('p');p.textContent=he?'לא נמצאו תוצאות.':'No matching entries.';results.append(p);}}input.addEventListener('input',render);filter.addEventListener('change',render);toggle.addEventListener('click',()=>{document.body.dataset.summaries=document.body.dataset.summaries==='hidden'?'visible':'hidden';render();});document.querySelectorAll('[data-choice]').forEach(b=>b.addEventListener('click',()=>{document.body.dataset.lang=b.dataset.choice;document.documentElement.lang=b.dataset.choice;document.querySelectorAll('[data-choice]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));render();}));render();'''
if __name__=='__main__':main()
