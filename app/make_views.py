"""Turns the approved design (../design/build.py) into live templates plus the starting data.
Run after changing the design:  python3 make_views.py          (templates only)
                                python3 make_views.py --seed   (also rewrites seed.json)"""
import re, json, os, shutil, sys
HERE=os.path.dirname(os.path.abspath(__file__)); D=os.path.join(HERE,'..','design')
n={}
exec(open(os.path.join(D,'build.py')).read().split('def sw(x,rep)')[0], n)
PG,hdr,FT,doc,title,SC,head=(n[k] for k in('PG','hdr','FT','doc','title','SC','head'))
def cut(x,a,b,new):
    i=x.index(a); j=x.index(b,i); return x[:i]+new+x[j:]
def swap(x,a,new):
    assert a in x, a[:80]; return x.replace(a,new)
FORM='''{{FORMMSG}}<form method="post" action="/fraga#svar"><input type="hidden" name="produkt" value="{{ASKID}}"><div class="hp" aria-hidden="true"><label>Lämna tomt<input name="webb" tabindex="-1" autocomplete="off"></label></div><div class="g2 one" style="gap:20px"><label class="fld"><span>Namn</span><input name="namn" value="{{ASKNAME}}" required maxlength="100" autocomplete="name"></label><label class="fld"><span>E-post</span><input type="email" name="epost" value="{{ASKMAIL}}" required maxlength="200" autocomplete="email"></label></div><label class="fld ta" style="margin:20px 0"><span>Meddelande</span><textarea name="meddelande" required maxlength="3000">{{ASKTEXT}}</textarea></label><button class="btn">Skicka</button></form>'''
V={k:b for k,(t,b) in PG.items() if k!='produkt'}
x=V['index']
x=cut(x,'<div class="g3 one"><div class="card buy',"</section>",'{{FEATURED}}')
x=swap(x,'Två matchande plankor från 10&nbsp;000&nbsp;kr','{{HEROPRICE}}'); x=swap(x,'Fem plankor och trissor, från 4&nbsp;000 till 18&nbsp;000&nbsp;kr.','{{RANGE}}'); 
TW='<div class="twigs" aria-hidden="true"><svg class="twig" viewBox="0 0 210 44"><path pathLength="1" d="M4 27C50 21 90 31 130 23s50-4 76-9"/><path pathLength="1" style="--d:300ms" d="M48 25C50 12 60 7 72 6c-1 11-9 19-24 19z"/><path pathLength="1" style="--d:550ms" d="M88 27c4 10 14 13 25 12-3-9-12-14-25-12z"/><path pathLength="1" style="--d:800ms" d="M132 23c1-11 10-17 22-19 0 11-8 19-22 19z"/><path pathLength="1" style="--d:1000ms" d="M168 18c6 8 15 9 24 6-5-7-14-10-24-6z"/></svg></div>'
i=x.index('<section class="sec"><div class="head"><h2 class="d">Byggt av våra kunder'); j=x.index('</section>',i)+10
x=x[:i]+TW+'<section class="sec">'+head('Hemma hos våra kunder','Hela kundgalleriet','kundgalleri.html')+'<div class="home">'+''.join(f'<figure>{n["img"](a,c)}<figcaption>{b}</figcaption></figure>' for a,b,c in [('g-room','Matsson Marnell','Soffbord i ett ljust vardagsrum'),('g-interior','Matsson Marnell','Bord och pallar i massivt trä'),('g-burltable','Lucas Johansson','Bord i Mappa Burl')])+'</div></section>'+x[j:]
x=swap(x,'Ett matbord som ingen annan har','Plankor till ditt matbord'); x=swap(x,'Välj en unik planka i ek eller valnöt. Köp den här och hämta i butik.','{{HEROPRICE}}'); x=swap(x,'<p class="mut">{{HEROPRICE}}</p>','')
x=swap(x,'Hämta i Stockholm, Göteborg eller Halmstad.','Hämta i {{PICKUP}}.')
V['index']=x
x=V['bordsplankor']; x=cut(x,'<div class="chips scroll"','<div class="g3">','{{CHIPS}}'); i=x.index('<div class="g3">'); V['bordsplankor']=x[:i]+'{{PLANKS}}</section>'
x=V['mobler']; V['mobler']=x[:x.index('<section class="pad">')]+'{{FURNITURE}}{{TOPS}}'
x=V['specialtra']; x=cut(x,'<div class="c5 chips"','</div></div>','<div class="c5 chips" style="align-content:flex-end">{{SPECCHIPS}}'); V['specialtra']=x[:x.index('<section class="pad" id="kniv"')]+'{{SPECIAL}}'
x=V['prislista']; x=cut(x,'<a class="chip" style','</div></div>','{{PCHIPS}}'); x=cut(x,'<div class="sp" id="','<div class="row" style="border-top:2px','{{PRICES}}'); V['prislista']=x
x=V['aktuellt']; i=x.index('<section class="pad" style="padding-bottom:88px">'); V['aktuellt']=x[:i]+'{{SPECIAL_HOURS}}<section class="pad">{{POSTS}}</section>'
x=V['butiker']; x=cut(x,'<section class="pad" style="padding-top:72px">','<section class="sec">','{{SPECIAL_HOURS}}'); V['butiker']=swap(x,n['W'],'{{WEEK}}')
V['tom']='{{BODY}}'
C=dict(PG); names={k:t for k,(t,b) in C.items()}
def web(h):
    h=h.replace('</body>','<script src="/motion.js" defer></script><script src="/sound.js" defer></script></body>')
    h=h.replace('<a href="#top">Till toppen ↑</a></div></footer>','<button type="button" class="ljud" aria-pressed="true" hidden>Ljud på</button><a href="#top">Till toppen ↑</a></div></footer>')
    h=re.sub(r'href="([a-zåäö0-9-]+)\.html(#[^"]*)?"',lambda m:f'href="/{"" if m[1]=="index" else m[1]}{m[2] or ""}"',h)
    return h.replace('"img/','"/img/').replace('href="style.css"','href="/style.css"')
note=hdr('index'); a=note.index('<div class="note">'); NOTE=note[a:note.index('</div>',a)+6]
FT=swap(FT,'<li>Stockholm, Länna</li><li>Göteborg, Mölnlycke</li><li>Halmstad</li><li>Nävekvarn, lager</li>','{{SHOPS}}')
def meta(t,b): # what a shared link shows; the text is the page's own first lines
    d=re.sub('<[^>]+>','',re.search('<p class="lead[^>]*>(.*?)</p>',b)[1])
    return f'<meta name="description" content="{d}"><meta property="og:title" content="{n["e"](t)}"><meta property="og:description" content="{d}"><meta property="og:image" content="{{{{BASE}}}}/img/hero.jpg">'
META={k:meta('Näfveqvarns Slab & Wood Shop' if k=='index' else names[k],PG[k][1]) for k in V if k!='tom'}
for k,b in V.items():
    b=b.replace(n['stores'](),'{{STORES}}').replace(n['FORM'],FORM)
    cur='produkt' if k=='tom' else k
    h=doc('{{TITLE}}' if k=='tom' else names[k], hdr(cur).replace(NOTE,'{{NOTICE}}')+'<main>'+b+'</main>'+FT).replace('<link rel',META.get(k,'{{META}}')+'<link rel',1)
    open(f'{HERE}/views/{k}.html','w').write(web(h))
m=doc('Meny',hdr('',True).replace(NOTE,'{{NOTICE}}').replace(f'Stäng {n["P"]}','Stäng <i class="plus minus"></i>')+n['MM'])
for (k,t,_) in n['SUB']: m=m.replace(f'<a href="#">{n["e"](t)}<span>',f'<a href="{k.replace("#",".html#") if "#" in k else k+".html"}">{n["e"](t)}<span>')
m=web(m); assert m.count('class="menu" href="/meny">Stäng')==1; m=m.replace('class="menu" href="/meny">Stäng','class="menu" href="/">Stäng')
open(f'{HERE}/views/meny.html','w').write(m)
kx=n['KASSA']; open(f'{HERE}/views/kassa.html','w').write(web(doc('Kassa',kx[:kx.index('<a class="u" href="produkt.html"')]+'{{BACK}}</header>{{BODY}}')))
css=open(f'{D}/style.css').read().replace('url(font/','url(/font/')+'''
/* live form controls, drawn like the design's fields */
.hp{position:absolute;left:-9999px}
button.btn{border:0;font-family:inherit;font-size:16px;}button.btn.xl{font-size:19px}
.fld input,.fld textarea{display:block;width:100%;height:52px;border:1px solid var(--sage-deep);border-radius:0;background:var(--paper);padding:0 16px;font:inherit;color:var(--ink)}.fld textarea{height:auto;min-height:148px;max-height:60vh;field-sizing:content;resize:none;padding:13px 16px}
label.opt{position:relative}.opt input{position:absolute;opacity:0}.opt .rd{background:var(--paper)}
.opt:has(input:checked){border:2px solid var(--ink);padding:17px 15px}.opt:has(input:checked) .rd{border:6px solid var(--ink)}.opt:has(input:focus-visible){outline:2px solid var(--ink);outline-offset:3px}
.msg{border:2px solid var(--ink);padding:16px 18px;margin-bottom:24px}.sold{background:var(--sage-pale);color:var(--ink);}
.thumbs{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:12px}.thumbs div{aspect-ratio:1;overflow:hidden}
.btn:hover{background:#2f3230}.btn.o:hover{background:var(--sage-pale)}a.sold:hover,.sold:hover{background:var(--sage-pale)}
'''
open(f'{HERE}/public/style.css','w').write(css+open(f'{HERE}/theme.css').read())
for d in('img','font'): shutil.copytree(f'{D}/{d}',f'{HERE}/public/{d}',dirs_exist_ok=True)
left=[f for f in os.listdir(f'{HERE}/views') if re.search(r'href="#"',open(f'{HERE}/views/{f}').read())]; print('views',len(os.listdir(f'{HERE}/views')),'dead links in:',left)
if '--seed' in sys.argv:
    J=lambda i:f'/img/{i}.jpg'; P=[]
    def add(slug,name,cat,wood='',size='',fit='',descr='',price=None,ptext='',note='',online=1,specs=(),images=()):
        P.append(dict(slug=slug,name=name,category=cat,wood=wood,size=size,fit=fit,descr=descr,price=price,price_text=ptext,price_note=note,buy_online=online,stock=1 if online else 0,published=1,sort=len(P)+1,specs=[dict(l=a,v=b) for a,b in specs],images=[J(i) for i in images]))
    num=lambda s:int(re.sub(r'\D','',s))
    W=['Ek','Valnöt','Valnöt','Alm','Mappa Burl']; T=['Två ekplankor ur samma stock. Lagda sida vid sida speglar de varandra och blir en hel bordsskiva med naturlig kant.','Två plankor i amerikansk valnöt som läggs sida vid sida, så att mönstret speglas.','Två plankor i europeisk valnöt som läggs sida vid sida, så att mönstret speglas.','En skiva sågad tvärs över stammen, med alla årsringar synliga.','En skiva sågad tvärs över stammen, med livlig teckning i virket.']
    for i,(im,nm,sz,pr) in enumerate(n['PLK']): add(n['e'](nm).lower().replace(' ','-').replace('ö','o').replace('å','a').replace('ä','a'),nm,'bordsplankor',W[i],sz,n['FIT'][i],T[i],num(pr),'','Priset gäller hela paret' if i<3 else 'Priset gäller en trissa',1,[('Kant','Okantad')],[im])
    add('breda-ekplankor','Breda ekplankor','bordsplankor','Ek','300 × 50+ × 5 cm','Säljs per styck efter klass','Okantad europeisk ek. Välj två plankor ur samma stock för ett bookmatchat par. Priserna är ex moms.',None,'2 500–4 500 kr st ex moms','',0,[('Klass 1','4 500 kr'),('Klass 2','3 500 kr'),('Klass 3','2 500 kr'),('Tillägg för bookmatchat par','2 000 kr')],['krister-slabs'])
    add('soffbord-turkisk-valnot','Soffbord i turkisk valnöt','mobler','Valnöt','170 × 90 × 47 cm','','Underrede av 5 300 år gammal svart ek',25000,images=['m1a','m1b'])
    add('soffbord-europeisk-valnot','Soffbord i europeisk valnöt','mobler','Valnöt','135 × 62 × 57 cm','','Skiva med naturlig kant',20000,images=['m2a','m2b'])
    add('bordsskiva-amerikansk-valnot','Bordsskiva i amerikansk valnöt','bordsskivor','Valnöt','250 × 90 × 4 cm','','Slipad och behandlad med hårdvaxolja i tre omgångar.',None,'15 000 kr ex moms',online=0,images=['top-walnut'])
    add('kniv','Knivämnen','specialtra',descr='Många olika träslag med vacker ådring och naturliga flammor i virket. Vi har alltid ett lager hemma.',size='120 × 40 × 30 mm och större',ptext='100–150 kr st',online=0,images=['knife'])
    add('svarv','Svarvämnen','specialtra',descr='Massor av svarvämnen i butiken, i olika träslag och storlekar.',size='60 mm och tjockare',ptext='100–600 kr',online=0,images=['turn'])
    add('gitarr','Gitarrämnen','specialtra',descr='Tillsammans med våra leverantörer tar vi fram vackert virke till gitarrbyggare och andra instrumentbyggare.',size='På förfrågan',ptext='På förfrågan',online=0,images=['guitar'])
    add('burl','Mappa Burl-plattor','specialtra','Mappa Burl',descr='Tunna, inoljade plattor för väggen. Skärs med vinkelhake och vass mattkniv, och fästs med dubbelhäftande tejp. Priserna är ex moms.',size='17 × 17 × 0,4 cm',ptext='Från 50 kr',online=0,specs=[('10 st','450 kr'),('36 st, cirka 1 m²','1 400 kr')],images=['tile2'])
    R=[]
    for sp,rows in n['PR']:
        for a,b,c in rows:
            d=re.sub(r'\D','',c); R.append(dict(species=sp,label=a,dim=b,amount=int(d) if d else None,unit='kr/m³' if re.fullmatch('[0-9 ]+',c) else 'kr st' if c.endswith('st') else 'kr' if d else 'På förfrågan'))
    day=['Måndag','Tisdag','Onsdag','Torsdag','Fredag','Lördag','Söndag']
    S=[dict(name=a,address=b,hours=[dict(h).get(d,'') for d in day],booking=int(a=='Nävekvarn')) for a,b,h,_ in n['ST']]
    N=[('2026-10-26','Nya öppettider i Halmstad','Från och med vecka 44 har vi öppet onsdagar 16.30–19.00 och söndagar 11.00–14.00.',[]),('2026-05-26','Ny butik utanför Halmstad','Den 30–31 maj har vi premiär för vår nya butik på Smedvägen 10.',['halmstad1','halmstad2']),('2026-04-28','Ny butik utanför Göteborg','Första helgen i maj öppnar vi på Växthusvägen 5 i Mölnlycke.',['gbg1','gbg2']),('2025-08-17','Peruansk valnöt och Santos mahogny','Tillbaka från semestern, med lite nyheter i lager. Båda kostar 45 000 kr/m³.',['peru','pallet']),('2025-03-14','Mappa Burl för väggen','Tillsammans med vår samarbetspartner i Serbien har vi tagit fram tunna plattor av Mappa Burl.',['tile1','tile2'])]
    json.dump(dict(products=P,prices=R,stores=S,posts=[dict(date=d,title=t,body=b,images=[J(i) for i in im],published=1) for d,t,b,im in N],settings=dict(notice='Jultider. Mellandagsrea i alla butiker 27 december kl. 11–16',special_title='Julschema och mellandagsrea',special_text='Beställningar går bra under hela perioden. Därefter gäller samma tider som tidigare.',special_rows='Göteborg: Stängt 23/12–8/1\nHalmstad: Stängt 23/12–9/1\nStockholm: Stängt 23/12–9/1\nMellandagsrea, alla butiker: 27/12 kl. 11–16')),open(f'{HERE}/seed.json','w'),ensure_ascii=False,indent=1)
    print('seed',len(P),'products',len(R),'prices')
