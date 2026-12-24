"""Caza de chollos: compara cada anuncio nuevo de Wallapop con lo que las tiendas han VENDIDO de verdad.

referencias.json guarda ventas reales sin nombres de vendedores ni enlaces (el repositorio es público):
  [plataforma, título, precio, fecha AAAA-MM-DD, origen, versión]   origen: 'es' = tienda o revendedor español en Wallapop,
                                                           'fr' = tienda francesa en eBay
Las ventas españolas se actualizan solas cada 8 h con las valoraciones de los revendedores (secreto REVENDEDORES).
Las de eBay se añaden a mano: eBay no deja consultarlas desde aquí.

Un anuncio suelto avisa si precio + protección + envío deja margen vendiéndolo a la mediana de esas ventas.
Un lote avisa si solo con los juegos reconocidos en el texto ya hay margen (lo no reconocido cuenta como 0 €).
"""
import math
import json, os, re, statistics, time, urllib.parse

import alerta_wallapop as aw
import retro as R
import revendedores as RV

AQUI = os.path.dirname(os.path.abspath(__file__))
REFS = os.path.join(AQUI, 'referencias.json')
DIAS_REF = 150
KM_EN_MANO = 30                      # Iván (24/12): con envío, da igual lo lejos que esté; en mano, solo Madrid y alrededores
nn = aw.nn

# Plataformas: las de revendedores.py más estas. Van delante las que podrían confundirse con otra.
PLATAFORMAS = [
    ('3ds', 'Nintendo 3DS', r' (3ds|nintendo 3ds) ', ['nintendo 3ds']),
    ('gc', 'GameCube', r' (gamecube|game cube) ', ['gamecube']),
    ('mcd', 'Mega CD', r' (mega ?cd) ', ['mega cd']),
    ('ms', 'Master System', r' (master system) ', ['master system']),
    ('gg', 'Game Gear', r' (game ?gear) ', ['game gear']),
    ('ps3', 'PS3', r' (ps3|playstation 3|play 3) ', ['ps3']),
    ('sw', 'Switch', r' (switch) ', ['juego nintendo switch']),
    ('vita', 'PS Vita', r' (ps ?vita|playstation vita) ', ['ps vita']),
] + RV.PLATAFORMAS + [('nes', 'NES', r' (nes|nintendo nes) ', ['nes nintendo'])]
OTRAS = r' (ps4|ps5|playstation [45]|xbox one|xbox series|series [xs]|switch 2|pc|steam|3do|jaguar|amiga|spectrum|msx|neo geo) '
NOMBRES = {c: n for c, n, _, _ in PLATAFORMAS}
MODERNAS = ('sw', 'ps3', '3ds', 'vita', 'wiiu')            # aquí casi nadie escribe «completo»
LOTE = r' (lote|lotes|pack|coleccion) '
# Consolas mini, clónicas o con juegos metidos dentro: nombran muchos juegos pero no los llevan
EMULADAS = r' (mini|classic edition|preinstalad\w*|instalados|incorporados|integrados|emulador\w*|retropie|raspberry|r36s|anbernic|juegos en 1|en 1|everdrive|recalbox|batocera) '
# Copias, cajas vacías, faltas y versiones que retro.py no cubre
NO_VALE = (r' (si buscas (?:la|el|una|un) (?:\w+ )?original\w*|edicion no original|semi rep|rep|reprint|reproducciones|chapas|not for resale|promotional|no tiene manual|no tiene caja|no tengo la caja|no tengo el manual|'
           r'sin portada|sin caratula|sin la caja|sin el manual|falta la caja|falta la portada|falta portada|jp|japonesas|videogioco|\\[r\\]|'
           r'le falta el|le falta la|solo la caja|portada no original|caratula no original) ')
EMPIEZA_MAL = r' (caja|cajas|funda|fundas|caratula|portada|chapas|poster|guia|manual|estuche|figura|camiseta) '
NUEVO = r' (nuevo|nueva|precintado|precintada|sellado|sellada|a estrenar) '
# Palabras sueltas demasiado corrientes para reconocer por sí solas un juego dentro de un lote
CORRIENTES = set('batman tekken turok pinball baloncesto demo rayman aladdin alien sonic mario zelda pokemon fifa soccer tennis '
                 'tenis racing football basket cars simpsons spiderman superman formula rally golf mercs'.split())


def plataforma(t):
    for c, _, rx, _ in PLATAFORMAS:
        if re.search(rx, t):
            return c
    return None


RELLENO = set('videojuego juego legend video videogame complet platinum classics sega nintendo sony muy para con jogo gioco pegi disco '
              'envio incluido estado gran buen'.split())
# Sagas: el nombre a secas no identifica el juego
SAGAS = CORRIENTES | set('final fantasy fire emblem star wars resident evil castlevania metal gear solid tomb raider harry potter '
                         'dragon ball quest golden tales crash bandicoot spyro kain legacy ys street fighter mortal kombat god war '
                         'metroid prime wario land donkey kong country shadow fighting grand theft auto wwf devil silent hill '
                         'world kingdom hearts assassin creed captain rogue squadron'.split())
VARIANTES = set('turbo hyper alpha deluxe impacto impact doble zero gold collection'.split())


def sin_plataforma(t):
    for _, _, rx, _ in PLATAFORMAS:
        t = re.sub(rx, ' ', t)
    return t


def palabras(titulo):
    return [w for w in RV.palabras(sin_plataforma(nn(re.sub(r'\([^)]*\)|\[[^\]]*\]', ' ', titulo)))) if w not in RELLENO]


def corto(titulo):
    """Nombre sin subtítulo («Flashback: The Quest…» -> flashback; «Spyro 2 Gateway…» -> spyro), o None si sería ambiguo."""
    todas = set(palabras(titulo))
    m = re.match(r'(.{3,}?\s(?:\d|II|III|IV|V|VI|VII|VIII|IX)\b)', titulo)
    base = m.group(1) if m else titulo.split(':')[0] if ':' in titulo else ''
    ws = set(palabras(base))
    if not ws or ws == todas or todas & VARIANTES or 'street' in ws or (not m and ws <= SAGAS):
        return None
    return frozenset(ws)


def sobra(ws, r):
    """Palabras del anuncio que no son del juego: si las hay, es otro juego."""
    return [w for w in ws - r['ws'] if len(w) >= 3 or w in ('dx', 'ex', 'gt', 'hd', 'xd')]


def casa(r, ws, num):
    return r['nums'] == num and (r['ws'] <= ws or (r['corto'] and r['corto'] <= ws)) and not sobra(ws, r)


def nums(titulo):
    t = re.sub(r' (3ds|2ds|mega cd|playstation [1-5]|ps[1-5]|xbox 360|nintendo 64) ', ' ', nn(titulo))
    return RV.numeros(sin_plataforma(t))


def cargar():
    try:
        return json.load(open(REFS, encoding='utf-8'))
    except FileNotFoundError:
        return {'ultima': 0, 'ventas': []}


def guardar(r):
    with open(REFS, 'w', encoding='utf-8') as f:
        f.write('{"ultima": %d, "ventas": [\n' % r['ultima'])
        f.write(',\n'.join(json.dumps(v, ensure_ascii=False) for v in r['ventas']))
        f.write('\n]}\n')


def venta_util(titulo, desc, precio):
    """Plataforma de la venta si sirve de referencia para un usado completo; None si no."""
    t, full = nn(titulo), nn(titulo + ' ' + desc)
    if not precio or not 15 <= precio <= 1000 or '+' in titulo:
        return None
    if re.search(OTRAS, t) or re.search(NUEVO, t) or re.search(RV.ACCESORIOS, t) or re.search(LOTE, t):
        return None
    if re.search(R.EXCLUIR_TITULO, t) or re.search(R.EXCLUIR_TEXTO, full) or re.search(R.INCOMPLETO, full):
        return None
    if re.search(r' (precintado|precintada|sellado|sellada|a estrenar|sin abrir) ', full):   # lo precintado se vende mucho más caro
        return None
    if re.search(R.ESP_NO, re.sub(R.QUITAR_ESP, ' ', full)):
        return None
    if re.search(r' (consola|console|expansion pak|pikachu edition|demo|edicion coleccionista|coleccionista|collector|limitada|edicion plata) ', t):
        return None
    if set(palabras(titulo)) <= RV.RESTO_CONSOLA:                # consola suelta
        return None
    return plataforma(t) if [w for w in palabras(titulo) if len(w) > 2] else None


def version(texto):
    """Versión que declara el anuncio vendido: 'PAL España' o '' si no lo dice (las de otros países ya se descartan)."""
    return 'PAL España' if re.search(R.ESP_SI, nn(texto)) or '🇪🇸' in texto else ''


def actualizar():
    """Añade las ventas nuevas de los revendedores (como mucho cada 8 h). Devuelve cuántas."""
    ids, r = RV.ids_revendedores(), cargar()
    if not ids or time.time() - r['ultima'] < 8 * 3600:
        return 0
    desde, n = max(r['ultima'], time.time() - 60 * 86400), 0
    ya = {(v[0], nn(v[1]), v[3]) for v in r['ventas']}
    for uid in ids:
        for x in RV.ventas_nuevas(uid, int(desde * 1000), set(), paginas=8):
            if not plataforma(nn(x['item'].get('title') or '')):
                continue
            d = RV.detalle(x)
            p = venta_util(d['titulo'], d['desc'], d['precio'])
            f = time.strftime('%Y-%m-%d', time.localtime(x['review']['date'] / 1000))
            if p and (p, nn(d['titulo']), f) not in ya:
                ya.add((p, nn(d['titulo']), f))
                r['ventas'].append([p, d['titulo'], d['precio'], f, 'es', version(d['titulo'] + ' ' + d['desc'])])
                n += 1
            time.sleep(0.3)
    lim = time.strftime('%Y-%m-%d', time.localtime(time.time() - DIAS_REF * 86400))
    r['ventas'] = [v for v in r['ventas'] if v[3] >= lim]
    r['ultima'] = int(time.time())
    guardar(r)
    return n


def tabla():
    """Un producto por plataforma + palabras + número, con la mediana vendida. Las ventas españolas mandan sobre las francesas."""
    g = {}
    for p, tit, precio, f, o, *ver in cargar()['ventas']:
        w = palabras(tit)
        if w:
            g.setdefault((p, frozenset(w), frozenset(nums(tit))), []).append((f, precio, o, tit, w, ver[0] if ver else ''))
    out = []
    for (p, ws, num), vs in g.items():
        es = [v for v in vs if v[2] == 'es']
        usar = es or vs
        vs.sort()
        out.append({'plat': p, 'ws': ws, 'nums': num, 'corto': corto(usar[-1][3]), 'lista': usar[-1][4], 'titulo': usar[-1][3], 'n': len(usar),
                    'venta': round(statistics.median(v[1] for v in usar), 2), 'origen': 'es' if es else 'fr',
                    'ultima': max(v[0] for v in usar), 'ventas': [v[:3] + (v[5],) for v in reversed(vs)]})
    return out


DONDE = {'es': 'Wallapop, tienda española', 'fr': 'eBay, tienda francesa'}


def descripcion_ref(r, n=3):
    """Dónde y cuándo se vendió, venta a venta: «149 € el 18/12/2026 (Wallapop, tienda española)»."""
    out = [f"{aw.eur(p)} el {f[8:10]}/{f[5:7]}/{f[:4]} ({DONDE[o]}, {ver or 'no indica la versión'})" for f, p, o, ver in r['ventas'][:n]]
    mas = len(r['ventas']) - n
    return '; '.join(out) + (f' y {mas} más' if mas > 0 else '')


def coste(it):
    p = it['price']['amount']
    return p * 1.05 + 5 if (it.get('shipping') or {}).get('user_allows_shipping') else p


def es_completo(full):
    """Dice «completo», o nombra a la vez la caja y el manual (un cartucho con su manual no vale)."""
    if not re.search(R.COMPLETO, full):
        return False
    return bool(re.search(r' (completo|completa|completos|cib) ', full) or
                (re.search(r' (caja|estuche) ', full) and re.search(r' (manual|manuales|instrucciones) ', full)))


def descartado(it, t, full):
    lat = (it.get('location') or {}).get('latitude')
    if lat is not None and lat < 30:                       # Canarias: aduana y envío aparte
        return True
    return bool(re.search(NO_VALE, full) or re.match(EMPIEZA_MAL, t) or re.search(r'\[\s*r\s*\]', it['title'].lower()))


def competencia(it, r):
    """Precios de otros anuncios activos del mismo juego. Si muchos lo piden barato, la venta de la tienda fue una excepción."""
    q = {'keywords': ' '.join(r['lista'][:5] + sorted(r['nums'])) + ' ' + next(p[3][0] for p in PLATAFORMAS if p[0] == r['plat']),
         'latitude': aw.LAT, 'longitude': aw.LON, 'source': 'search_box', 'category_ids': '24200'}
    d = aw.get_json('https://api.wallapop.com/api/v3/search?' + urllib.parse.urlencode(q))
    out = []
    for c in (d or {}).get('data', {}).get('section', {}).get('payload', {}).get('items', []):
        t, full = nn(c['title']), nn(c['title'] + ' ' + (c.get('description') or ''))
        if c['id'] == it['id'] or plataforma(t) != r['plat'] or not casa(r, set(palabras(c['title'])), nums(c['title'])):
            continue
        if (descartado(c, t, full) or re.search(R.EXCLUIR_TITULO, t) or re.search(R.EXCLUIR_TEXTO, full) or re.search(R.INCOMPLETO, full)
                or re.search(R.ESP_NO, re.sub(R.QUITAR_ESP, ' ', full))):
            continue
        if r['plat'] not in MODERNAS and not es_completo(full):
            continue
        out.append(c['price']['amount'])
    return sorted(out)


def suelto(it, refs):
    """None o los datos del aviso de un juego suelto."""
    tit, raw = it['title'], it['title'] + ' ' + (it.get('description') or '')
    t, full = nn(tit), nn(raw)
    if (it.get('reserved') or {}).get('flag') or re.search(OTRAS, t) or re.search(RV.ACCESORIOS, t) or descartado(it, t, full):
        return None
    if re.search(R.EXCLUIR_TITULO, t) or re.search(R.EXCLUIR_TEXTO, full) or re.search(R.INCOMPLETO, full):
        return None
    if re.search(r' (cartucho|solo recibiras lo que ves|steelbook|banda sonora|demo|promo|trial|sin funcionar) ', full) and not re.search(R.COMPLETO, full):
        return None
    if re.search(R.ESP_NO, re.sub(R.QUITAR_ESP, ' ', full)) or '🇯🇵' in raw or '🇺🇸' in raw:
        return None
    plat = plataforma(t)
    if not plat:
        return None
    ws, num = set(palabras(tit)), nums(tit)
    for r in refs:
        if r['plat'] != plat or not casa(r, ws, num):
            continue
        c = coste(it)
        venta = r['venta'] * 0.95
        moderno = plat in MODERNAS
        objetivo = max(15, round(c * 0.3))
        if venta - c < objetivo or it['price']['amount'] < r['venta'] * 0.1:
            return None
        return {'v': {'busco': f"juego {NOMBRES[plat]}", 'max': int((venta - 15 - 5) / 1.05) if venta < 85 else int((venta / 1.3 - 5) / 1.05),
                      'venta': round(venta, 2), 'margen_obj': objetivo, 'vendido': descripcion_ref(r), 'nota': ''},
                'dice_completo': moderno or es_completo(full), 'esp_confirmado': R.es_espanol(raw, full), 'margen': venta - c, 'ref': r}
    return None


def lote(it, refs):
    """None o los datos del aviso de un lote: suma solo los juegos con venta real conocida."""
    raw = it['title'] + ' . ' + (it.get('description') or '')
    t, full = nn(it['title']), nn(raw)
    if not (re.search(LOTE, t) or re.search(r' (juegos|videojuegos) ', t)) or (it.get('reserved') or {}).get('flag'):
        return None
    if descartado(it, t, full) or len(re.findall(r'\d\s?(?:€|eur)', raw.lower())) >= 2 or re.search(r' (precios|precio en las fotos|chapas) ', full):
        return None                                        # lista de precios sueltos, no un lote
    if re.search(EMULADAS, full) or re.search(R.EXCLUIR_TEXTO, full) or re.search(OTRAS, t) or re.search(r' (cada uno|cada juego|por separado|precio unidad|sueltos a|a elegir) ', full):
        return None
    if re.search(R.ESP_NO, re.sub(R.QUITAR_ESP, ' ', full)):
        return None
    completos = bool(re.search(R.COMPLETO + r'| (completos|con sus manuales|con manuales|cajas y manuales) ', full)) and not re.search(
        R.INCOMPLETO + r'| (cartuchos|sin manuales|sin cajas) ', full)
    # Un trozo por línea, guion, coma…: así «Golden Axe» no casa dentro de «Golden Axe II»
    trozos = [x for x in re.split(r'[\n,;•·|/]|\s[-–+]\s|^\s*-|\d[.)]\s', raw) if x.strip()]
    plats = {c for c, _, rx, _ in PLATAFORMAS if re.search(rx, full)}
    hallados, usados = [], set()
    for tr in trozos:
        ws, num = set(palabras(tr)), nums(tr)
        if not ws or len(ws) > 8:
            continue
        p_tr = plataforma(nn(tr))
        for r in sorted(refs, key=lambda r: -len(r['ws'])):
            if r['plat'] != p_tr if p_tr else (len(plats) != 1 or r['plat'] not in plats):
                continue
            if not casa(r, ws, num):
                continue
            if len(r['ws']) == 1 and next(iter(r['ws'])) in CORRIENTES and len(ws) > 1:
                continue
            k = (r['plat'], r['ws'], r['nums'])
            if k not in usados:
                usados.add(k)
                hallados.append(r)
            break
    if not hallados:
        return None
    factor = 0.95 if completos else 0.4                    # sin caja o manual, un juego vale bastante menos de la mitad
    venta = sum(r['venta'] for r in hallados) * factor
    c = coste(it) + (3 if len(hallados) > 3 else 0)        # los lotes pesan más
    if venta - c < max(30, c * 0.3):
        return None
    orden = sorted(hallados, key=lambda r: -r['venta'])
    lista = '; '.join(f"{r['titulo'][:32].strip()} {descripcion_ref(r, 1)}" for r in orden[:5]) + (f' y {len(orden) - 5} juegos más' if len(orden) > 5 else '')
    return {'v': {'busco': 'lote', 'max': int((venta / 1.3 - 8) / 1.05), 'venta': round(venta, 2), 'margen_obj': 30, 'vendido': lista,
                  'nota': f"reconozco {len(hallados)} juego(s) con venta real" +
                          ('' if completos else ', valorados al 40 % porque no dice que estén completos')},
            'dice_completo': True, 'esp_confirmado': True, 'margen': venta - c, 'lote': True, 'completos': completos}


def buscar(paginas=1, orden='newest'):
    vistos, out = set(), []
    tareas = [q for _, _, _, qs in PLATAFORMAS for q in qs[:1]]
    tareas += ['lote videojuegos', 'coleccion videojuegos', 'lote juegos retro']
    fallos = 0
    for q in tareas:
        if fallos >= 1:                                    # Wallapop está frenando: se deja para la vuelta siguiente
            print('Aviso: Wallapop no responde, vuelta incompleta')
            break
        p = {'keywords': q, 'latitude': aw.LAT, 'longitude': aw.LON, 'order_by': orden, 'source': 'search_box',
             'category_ids': '24200', 'min_sale_price': 5, 'max_sale_price': 800}
        d = aw.get_json('https://api.wallapop.com/api/v3/search?' + urllib.parse.urlencode(p))
        fallos = 0 if d else fallos + 1
        for i in range(paginas):
            for it in (d or {}).get('data', {}).get('section', {}).get('payload', {}).get('items', []):
                if it['id'] not in vistos:
                    vistos.add(it['id'])
                    out.append(it)
            nxt = ((d or {}).get('meta') or {}).get('next_page')
            if not nxt or i == paginas - 1:
                break
            time.sleep(2)
            d = aw.get_json('https://api.wallapop.com/api/v3/search?' + urllib.parse.urlencode({'next_page': nxt}))
        time.sleep(2)
    return out


def valorar(it, refs):
    if not (it.get('shipping') or {}).get('user_allows_shipping'):
        l = it.get('location') or {}
        if l.get('latitude') is None or math.hypot((l['latitude'] - aw.LAT) * 111, (l['longitude'] - aw.LON) * 85) > KM_EN_MANO:
            return None
    d = lote(it, refs) or suelto(it, refs)
    if not d or d.get('lote'):
        return d
    r, v = d['ref'], d['v']
    time.sleep(1)
    otros = competencia(it, r)
    if otros:
        v['nota'] += f'ahora hay {len(otros)} más completos, desde {aw.eur(otros[0], 0)}'
    if len(otros) >= 2:                                    # vender por encima del segundo más barato es difícil
        v['venta'] = round(min(v['venta'], otros[1] * 0.95), 2)
    d['margen'] = v['venta'] - coste(it)
    return d if d['margen'] >= v['margen_obj'] else None
