"""Logica comune ai tool di inserimento (server.py, bulk.py).

Cerca la carta su pokemontcg.io, scarica l'immagine HD, aggiunge la miniatura
allo sprite sheet e inserisce la voce in data.json nell'ordine album del set.
"""
import io
import json
import math
import os
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from datetime import date, datetime
from pathlib import Path

from PIL import Image, ImageOps

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
DATA = REPO / 'data.json'
SETS = TOOLS / 'sets.json'
API = 'https://api.pokemontcg.io/v2/'

IMG_W = 600                      # larghezza immagini HD in img/
CELL_W, CELL_H = 104, 144        # cella dello sprite (index.html usa una griglia 10x5)
COLS, ROWS = 10, 5

# sigla nel modulo -> rarità come le chiama l'API
RARITY = {
    'C': ['Common'],
    'U': ['Uncommon'],
    'R': ['Rare'],
    'Holo': ['Rare Holo', 'Rare Holo Star', 'Rare Holo LV.X', 'Rare Prime', 'Rare BREAK'],
    'RR': ['Double Rare', 'Rare Holo ex', 'Rare Holo EX', 'Rare Holo GX', 'Rare Holo V',
           'Rare Holo VMAX', 'Rare Holo VSTAR', 'Holo Rare V', 'Holo Rare VMAX', 'Holo Rare VSTAR'],
    'IR': ['Illustration Rare', 'Trainer Gallery Rare Holo'],
    'SIR': ['Special Illustration Rare'],
    'UR': ['Ultra Rare', 'Rare Ultra', 'Shiny Ultra Rare'],
    'HR': ['Hyper Rare', 'Mega Hyper Rare', 'Rare Rainbow', 'Rare Secret', 'Black White Rare'],
    'ACE': ['ACE SPEC Rare', 'Rare ACE'],
    'Shining': ['Rare Shining', 'Shiny Rare', 'Rare Shiny', 'Rare Shiny GX', 'Radiant Rare', 'Amazing Rare'],
    'Promo': ['Promo'],
}
# nota proposta di default, come nelle voci già presenti
NOTE = {'Holo': 'Holo', 'IR': 'IR', 'SIR': 'SIR', 'UR': 'UR full art', 'HR': 'HR'}

COND = ('MT', 'NM', 'EX', 'GD', 'LP', 'PL', 'PO')

_lock = threading.Lock()


# ---------- rete: solo https, solo questi host ----------

ALLOWED_HOSTS = {'api.pokemontcg.io', 'images.pokemontcg.io', 'images.scrydex.com'}
MAX_JSON = 8 * 1024 * 1024            # una pagina di 250 carte sta sotto i 2 MB
MAX_IMAGE = 20 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 40_000_000   # oltre: errore, invece di esaurire la memoria
warnings.simplefilter('error', Image.DecompressionBombWarning)
API_ID = re.compile(r'^[A-Za-z0-9]{1,20}-[A-Za-z0-9]{1,20}$')   # es. me1-177, swsh10tg-TG01


def check_url(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme != 'https' or u.hostname not in ALLOWED_HOSTS:
        raise ValueError(f'indirizzo non consentito: {url[:120]}')
    return url


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """Anche un redirect deve restare negli host consentiti."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_CheckedRedirect)


def _fetch(url, limit, timeout=60, headers=None):
    req = urllib.request.Request(check_url(url), headers={'User-Agent': 'collection-viewer', **(headers or {})})
    with _opener.open(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError('risposta troppo grande')
    return data


def api_get(path, params=None, tries=8):
    """GET su pokemontcg.io con retry: l'API risponde spesso 500/502."""
    url = check_url(API + path + ('?' + urllib.parse.urlencode(params) if params else ''))
    headers = {}
    if os.environ.get('POKEMONTCG_API_KEY'):   # facoltativa, solo da variabile d'ambiente: mai nel repo
        headers['X-Api-Key'] = os.environ['POKEMONTCG_API_KEY']
    err = None
    for a in range(tries):
        try:
            return json.loads(_fetch(url, MAX_JSON, headers=headers))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as e:
            err = e
            time.sleep(2 + a * 2)
    raise RuntimeError(f'pokemontcg.io non risponde ({err})')


def download(url):
    im = Image.open(io.BytesIO(_fetch(url, MAX_IMAGE, timeout=90)))
    if im.format not in ('PNG', 'JPEG', 'WEBP'):
        raise ValueError(f'formato immagine non atteso: {im.format}')
    return im.convert('RGB')


# ---------- validazione input ----------

def clean_text(v, n):
    return re.sub(r'[\x00-\x1f\x7f]', '', str(v or '')).strip()[:n]


def clean_price(v):
    if v is None or str(v).strip() == '':
        return None
    x = float(str(v).replace(',', '.'))
    if not math.isfinite(x) or not 0 <= x < 1_000_000:
        raise ValueError(f'prezzo non valido: {v}')
    return x


# ---------- dati ----------

def load_sets():
    return json.loads(SETS.read_text(encoding='utf-8'))


def load_data():
    return json.loads(DATA.read_text(encoding='utf-8'))


def save_data(d):
    """Stessa serializzazione dell'originale (compatta, accenti in chiaro), scrittura atomica."""
    tmp = DATA.with_suffix('.tmp')
    tmp.write_text(json.dumps(d, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='')
    os.replace(tmp, DATA)


def num_key(num):
    """'177/132' -> 177, 'SM79' -> 79, '—' -> None: serve per l'ordine album."""
    m = re.search(r'\d+', str(num or ''))
    return int(m.group()) if m else None


def format_num(card):
    tot = card['set'].get('printedTotal')
    return f"{card['number']}/{tot}" if tot and card['number'].isdigit() else card['number']


# ---------- prezzi ----------

MAX_MARKUP = 0.20   # max = min + 20%


def prices_from_min(mn):
    """Regola di valutazione (DC 05/12/2026).

    mn = inserzione più bassa su Cardmarket a parità di condizione e lingua (la legge David)
    mx = mn + mn * 20%
    p  = mediana di mn e mx (con due valori coincide con la media: mn * 1,10)
    """
    if mn is None:
        return {'mn': None, 'mx': None, 'p': None}
    mx = mn + mn * MAX_MARKUP
    return {'mn': round(mn, 2), 'mx': round(mx, 2), 'p': round(statistics.median([mn, mx]), 2)}


# ---------- ricerca ----------

def slim(card):
    """Solo i campi che servono al modulo e al bulk."""
    cm = card.get('cardmarket') or {}
    name = urllib.parse.quote_plus(card['name'])
    return {
        'api': card['id'], 'name': card['name'], 'num': format_num(card), 'rarity': card.get('rarity') or '',
        'set': card['set']['name'], 'small': card['images']['small'], 'large': card['images']['large'],
        # pagina prodotto se pokemontcg.io la conosce (set fino a fine 2025), altrimenti ricerca per nome
        'cm_url': cm.get('url') or f'https://www.cardmarket.com/it/Pokemon/Products/Search?searchString={name}',
    }


CARD_FIELDS = 'id,name,number,rarity,set,images,cardmarket'
_set_cache, _cache_lock = {}, threading.Lock()


def set_api_ids(set_code):
    sets = load_sets()
    if set_code not in sets:
        raise ValueError(f'set sconosciuto: {set_code}')
    if not sets[set_code]['api']:
        raise ValueError(f'{set_code} non è su pokemontcg.io: va inserito a mano')
    return sets[set_code]['api']


CACHE_DIR = TOOLS / 'cache' / 'sets'   # fuori dal repo (.gitignore)


def _cache_file(set_code):
    return CACHE_DIR / (re.sub(r'[^A-Za-z0-9_-]', '_', set_code)[:40] + '.json')


def _cache_days(set_code):
    """Set usciti da più di 4 mesi: non cambiano più, 30 giorni. Set recenti: 2 giorni (possono arrivare carte)."""
    try:
        out = datetime.strptime(load_sets()[set_code]['data'], '%Y/%m/%d')
    except (KeyError, ValueError):
        return 2
    return 30 if (datetime.now() - out).days > 120 else 2


def set_cards(set_code):
    """Tutte le carte di un set, per i suggerimenti mentre scrivi.
    Scaricate una volta, poi in memoria e su disco (tools/cache/sets): il primo caricamento costava 8-40 s (DC 13/12/2026)."""
    ids = set_api_ids(set_code)
    with _cache_lock:
        if set_code in _set_cache:
            return _set_cache[set_code]
    f = _cache_file(set_code)
    try:
        if time.time() - f.stat().st_mtime < _cache_days(set_code) * 86400:
            out = json.loads(f.read_text(encoding='utf-8'))
            with _cache_lock:
                _set_cache[set_code] = out
            return out
    except (OSError, ValueError):
        pass                           # niente cache o file rovinato: si riscarica
    q = '(' + ' OR '.join(f'set.id:{i}' for i in ids) + ')'
    cards = []
    for page in range(1, 11):          # 250 carte a pagina: alcuni set superano le 250
        r = api_get('cards', {'q': q, 'pageSize': 250, 'page': page, 'select': CARD_FIELDS})
        cards += r['data']
        if not r['data'] or len(cards) >= r.get('totalCount', 0):
            break
    cards.sort(key=lambda c: (c['set']['id'] != ids[0], num_key(c['number']) or 0, c['id']))
    out = [slim(c) for c in cards]
    with _cache_lock:
        _set_cache[set_code] = out
    try:                               # scrittura atomica: un file a metà non viene mai letto
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix('.tmp')
        tmp.write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, f)
    except OSError:
        pass                           # la cache è un aiuto: se non si scrive, si va avanti
    return out


def search(name='', set_code='', rarity='', number=''):
    """Restituisce {'cards': [...], 'warn': str}. Basta nome+set, oppure numero+set."""
    ids = set_api_ids(set_code)
    # solo caratteri da nome di carta: niente virgolette, asterischi o sintassi di query
    number = re.sub(r'[^A-Za-z0-9]', '', str(number).split('/')[0])[:12]
    name = re.sub(r"[^\w\s'&.\-]", '', str(name)).strip()[:60]
    q = '(' + ' OR '.join(f'set.id:{i}' for i in ids) + ')'
    if number:
        q += f' number:"{number}"'
    elif name:
        q += f' name:"*{name}*"'
    else:
        raise ValueError('serve il nome o il numero')
    found = api_get('cards', {'q': q, 'pageSize': 250, 'select': CARD_FIELDS})['data']
    warn = ''
    if rarity and rarity in RARITY:
        keep = [c for c in found if c.get('rarity') in RARITY[rarity]]
        if keep:
            found = keep
        elif found:
            warn = f'nessuna carta {rarity}: mostro tutte le rarità'
    found.sort(key=lambda c: (num_key(c['number']) or 0, c['id']))
    return {'cards': [slim(c) for c in found], 'warn': warn}


# ---------- inserimento ----------

def next_slot(d):
    """Prima cella libera dell'ultimo sprite sheet; se è pieno ne apre uno nuovo."""
    used = {tuple(x['t']) for x in d if x.get('t')}
    sheet = max((t[0] for t in used), default=0)
    for r in range(ROWS):
        for c in range(COLS):
            if (sheet, c, r) not in used:
                return [sheet, c, r]
    return [sheet + 1, 0, 0]


def insert_pos(d, code, num):
    """Dopo l'ultima carta dello stesso set con numero <= num; set nuovo -> in fondo."""
    same = [i for i, x in enumerate(d) if x['s'] == code]
    if not same:
        return len(d)
    k = num_key(num)
    before = [i for i in same if k is not None and (num_key(d[i]['num']) or 0) <= k]
    return before[-1] + 1 if before else same[0]


PHOTO_DIR = REPO / 'foto'
MAX_PHOTO = 12 * 1024 * 1024     # byte della foto ricevuta (il modulo la manda già ridotta, ~100 KB)


def save_photo(card_id, side, raw):
    """Foto personale di una carta: side 'f' (fronte) o 'b' (retro). Salva foto/<id>-<side>.jpg e il campo in data.json.

    La foto viene sempre ricodificata: larghezza massima IMG_W come le immagini HD, orientamento corretto,
    nessun dato EXIF (le foto da telefono contengono spesso la posizione GPS e il repo è pubblico).
    """
    if side not in ('f', 'b'):
        raise ValueError('lato non valido: serve f (fronte) o b (retro)')
    if not isinstance(card_id, int) or isinstance(card_id, bool):
        raise ValueError('id carta non valido')
    if not raw or len(raw) > MAX_PHOTO:
        raise ValueError('foto vuota o troppo grande')
    try:
        im = Image.open(io.BytesIO(raw))
    except Image.UnidentifiedImageError:
        raise ValueError('il file non è una foto leggibile') from None
    if im.format not in ('PNG', 'JPEG', 'WEBP'):
        raise ValueError(f'formato non supportato: {im.format}. Serve JPG, PNG o WEBP')
    im = ImageOps.exif_transpose(im).convert('RGB')
    if im.width > IMG_W:
        im = im.resize((IMG_W, round(im.height * IMG_W / im.width)), Image.LANCZOS)
    rel = f'foto/{card_id}-{side}.jpg'
    with _lock:
        d = load_data()
        e = next((x for x in d if x['id'] == card_id), None)
        if e is None:
            raise ValueError(f'carta {card_id} non trovata')
        PHOTO_DIR.mkdir(exist_ok=True)
        tmp = REPO / (rel + '.tmp')
        im.save(tmp, format='JPEG', quality=85, optimize=True, progressive=True)
        os.replace(tmp, REPO / rel)
        e[side] = rel
        save_data(d)
    return e


def prices_of(f):
    """Min, max e prezzo di una carta nuova (modulo e bulk, stessa regola: DC 13/12/2026).
    Dal min si calcolano max (+20%) e prezzo (mediana); un max o prezzo scritto a mano vince.
    Un max scritto da solo trascina il prezzo: mediana tra min e quel max (senza min: il max).
    Rifiuta un prezzo sopra il max o un min sopra il max."""
    given = {k: clean_price(f.get(k)) if str(f.get(k) or '').strip() else None for k in ('mn', 'mx', 'p')}
    auto = prices_from_min(given['mn'])
    mn = auto['mn']
    mx = given['mx'] if given['mx'] is not None else auto['mx']
    if given['p'] is not None:
        p = given['p']
    elif given['mx'] is not None:
        p = round(statistics.median([mn, mx]), 2) if mn is not None else mx
    else:
        p = auto['p']
    if mx is not None and mn is not None and mn > mx:
        raise ValueError(f'il minimo ({mn}) è sopra il massimo ({mx})')
    if mx is not None and p is not None and p > mx:
        raise ValueError(f'il prezzo ({p}) è sopra il massimo ({mx})')
    return {'mn': mn, 'mx': mx, 'p': p}


def add_card(api_id, f):
    """Aggiunge una carta. f: n, num, note, c, l, e, mn, mx, p (tutti facoltativi). Restituisce la voce."""
    if not API_ID.match(str(api_id)):
        raise ValueError(f'id carta non valido: {str(api_id)[:40]}')
    if f.get('c') and f['c'] not in COND:
        raise ValueError(f'condizione non valida: {f["c"]}')
    pr = prices_of(f)                  # prima della rete: un prezzo sbagliato si scopre subito
    card = api_get(f'cards/{api_id}')['data']
    sets = load_sets()
    code = next((c for c, v in sets.items() if card['set']['id'] in v['api']), card['set']['id'])
    meta = sets.get(code, {'sn': card['set']['name'], 'k': 'modern'})
    num = clean_text(f.get('num'), 20) or format_num(card)
    with _lock:
        d = load_data()
        twin = next((x for x in d if x.get('api') == api_id), None)
        if twin:                       # doppione: stessa immagine, stessa cella dello sprite
            img, slot = twin['img'], twin['t']
        else:
            n = max(int(m.group(1)) for x in d if (m := re.match(r'img/(\d+)\.jpg$', x.get('img', '')))) + 1
            img, slot = f'img/{n}.jpg', next_slot(d)
            im = download(card['images']['large'])
            im.resize((IMG_W, round(im.height * IMG_W / im.width)), Image.LANCZOS).save(
                REPO / img, quality=85, optimize=True, progressive=True)
            sp = REPO / 'sp' / f'{slot[0]}.jpg'
            sheet = Image.open(sp).convert('RGB') if sp.exists() else Image.new('RGB', (CELL_W * COLS, CELL_H * ROWS), 'white')
            sheet.paste(ImageOps.fit(im, (CELL_W, CELL_H), Image.LANCZOS), (slot[1] * CELL_W, slot[2] * CELL_H))
            sheet.save(sp, quality=88, optimize=True, progressive=True)
        e = {'id': max(x['id'] for x in d) + 1, 'n': clean_text(f.get('n'), 120) or card['name'],
             's': code, 'sn': meta['sn'], 'num': num, 'l': clean_text(f.get('l'), 20) or 'ITA',
             'e': clean_text(f.get('e'), 30) or 'Unlimited', 'c': f.get('c') or 'NM',
             'd': date.today().strftime('%d/%m/%Y'),
             'mn': pr['mn'], 'mx': pr['mx'], 'p': pr['p'], 'note': clean_text(f.get('note'), 200),
             'img': img, 'k': meta['k'], 'o': -1, 't': slot, 'api': api_id}
        d.insert(insert_pos(d, code, num), e)
        for i, x in enumerate(d):      # o deve restare = indice: index.html apre D[o]
            x['o'] = i
        save_data(d)
    return {**e, 'twin': bool(twin)}
