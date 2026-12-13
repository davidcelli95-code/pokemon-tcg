"""Server locale per l'inserimento di carte singole.

    python tools/server.py

Apre il browser su http://127.0.0.1:8765/tools/entry.html.
Su http://127.0.0.1:8765/tools/foto.html si caricano le foto fronte/retro delle carte già in collezione.
Su http://127.0.0.1:8765/ c'è la webapp con i dati aggiornati. Ctrl+C per fermarlo.
Se server.py o pk_core.py cambiano, il server si riavvia da solo (vedi guardian più sotto).

Sicurezza:
- ascolta solo su 127.0.0.1: dagli altri dispositivi della rete non è raggiungibile;
- risponde solo se l'Host è 127.0.0.1/localhost (blocca il DNS rebinding);
- le API rispondono solo a richieste dalla propria pagina (Origin, Sec-Fetch-Site, Content-Type),
  quindi un altro sito aperto nel browser non può aggiungere carte (CSRF);
- serve solo i file della webapp e il modulo: niente .git, niente script, niente elenchi di cartelle.
"""
import base64
import binascii
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from functools import partial
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import pk_core as core

PORT = 8765
HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}
ORIGINS = {f'http://{h}' for h in HOSTS}
MAX_BODY = 16 * 1024
MAX_PHOTO_BODY = 4 * 1024 * 1024   # /api/photo: foto in base64, il modulo la riduce prima a 600 px
STATIC = re.compile(r'^/(|index\.html|data\.json|manifest\.webmanifest|favicon\.png|icon-\d+\.png|thumb\.jpg'
                    r'|(img|sp|deco)/[A-Za-z0-9_-]+\.(jpg|png)|fonts/[A-Za-z0-9_-]+\.woff2|foto/\d+-[fb]\.jpg|tools/(entry|foto)\.html)$')
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "font-src 'self'; img-src 'self' data: https://images.pokemontcg.io https://images.scrydex.com; "
       "connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class Server(ThreadingHTTPServer):
    # su Windows SO_REUSEADDR permette a DUE server di aprire la stessa porta: lo spengo,
    # così un secondo avvio fallisce con "porta già in uso" invece di partire in silenzio
    allow_reuse_address = os.name != 'nt'


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, '.woff2': 'font/woff2'}   # font locali (fonts/)

    def _host_ok(self):
        if self.headers.get('Host') in HOSTS:
            return True
        self.send_error(403)
        return False

    def _api_ok(self, post=False):
        site = self.headers.get('Sec-Fetch-Site')
        if site and site not in ('same-origin', 'none'):
            return False
        if post:
            ctype = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            return self.headers.get('Origin') in ORIGINS and ctype == 'application/json'
        return True

    def do_HEAD(self):
        if not self._host_ok():
            return
        if not STATIC.match(unquote(urlparse(self.path).path)):
            return self.send_error(404)
        return super().do_HEAD()

    def do_GET(self):
        if not self._host_ok():
            return
        u = urlparse(self.path)
        if u.path.startswith('/api/'):
            if not self._api_ok():
                return self.send_error(403)
            if u.path == '/api/sets':
                return self._json(lambda: {'sets': core.load_sets(), 'rarity': core.RARITY, 'note': core.NOTE,
                                           'cond': core.COND, 'markup': core.MAX_MARKUP})
            if u.path == '/api/setcards':
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                return self._json(lambda: {'cards': core.set_cards(q.get('set', ''))})
            if u.path == '/api/search':
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                return self._json(lambda: core.search(q.get('name', ''), q.get('set', ''),
                                                      q.get('rarity', ''), q.get('number', '')))
            return self.send_error(404)
        if not STATIC.match(unquote(u.path)):
            return self.send_error(404)
        return super().do_GET()

    def do_POST(self):
        if not self._host_ok():
            return
        path = urlparse(self.path).path
        if path not in ('/api/add', '/api/photo'):
            return self.send_error(404)
        if not self._api_ok(post=True):
            return self.send_error(403)
        try:
            size = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            return self.send_error(400)
        if not 0 < size <= (MAX_PHOTO_BODY if path == '/api/photo' else MAX_BODY):
            return self.send_error(413)

        def read():
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('richiesta non valida')
            return body

        def add():
            body = read()
            return core.add_card(body.pop('api', ''), {k: v for k, v in body.items() if isinstance(v, (str, int, float))})

        def photo():
            body = read()
            if not isinstance(body.get('data'), str):
                raise ValueError('foto mancante')
            try:
                raw = base64.b64decode(body['data'], validate=True)
            except binascii.Error:
                raise ValueError('foto non leggibile') from None
            e = core.save_photo(body.get('id'), body.get('side'), raw)
            return {'id': e['id'], 'f': e.get('f'), 'b': e.get('b')}
        return self._json(photo if path == '/api/photo' else add)

    def list_directory(self, path):  # mai elenchi di cartelle
        self.send_error(404)

    def _json(self, fn):
        try:
            code, out = 200, fn()
        except Exception as e:  # noqa: BLE001 - l'errore va mostrato nel modulo, non deve fermare il server
            code, out = 400, {'error': str(e)[:300]}
        b = json.dumps(out, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')  # data.json e sprite cambiano a ogni aggiunta
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        super().end_headers()

    def log_message(self, fmt, *args):
        if '/api/' in self.path or (args and str(args[1])[:1] == '4'):
            sys.stderr.write('%s\n' % (fmt % args))


# ---------- riavvio automatico ----------
# server.py fa da guardiano: lancia il server vero come processo figlio (--child). Il figlio controlla ogni secondo
# server.py e pk_core.py; se cambiano si chiude con RELOAD e il guardiano lo rilancia, nella stessa finestra.
# HTML, data.json e immagini invece non servono riavvii: si rileggono dal disco a ogni richiesta (basta F5).
RELOAD, BUSY = 3, 2
WATCH = [Path(__file__).resolve(), Path(core.__file__).resolve()]


def stamp():
    try:
        return [f.stat().st_mtime for f in WATCH]
    except OSError:      # file a metà salvataggio: riprovo al giro dopo
        return None


def watch(srv):
    first = stamp()
    while True:
        time.sleep(1)
        now = stamp()
        if now and now != first:
            print('\nCodice del server cambiato: riavvio…', flush=True)
            srv.reloading = True
            srv.shutdown()
            return


# pagina da aprire nel browser: --apri=collezione | inserimento | foto (ogni launcher .cmd passa la sua)
PAGES = {'collezione': '/', 'inserimento': '/tools/entry.html', 'foto': '/tools/foto.html'}


def child():
    page = next((a.split('=', 1)[1] for a in sys.argv if a.startswith('--apri=')), 'inserimento')
    url = f'http://127.0.0.1:{PORT}' + PAGES.get(page, PAGES['inserimento'])
    try:
        srv = Server(('127.0.0.1', PORT), partial(Handler, directory=str(core.REPO)))
    except OSError:
        print(f'Il server è già aperto in un\'altra finestra: apro solo la pagina.\n{url}')
        if '--no-browser' not in sys.argv:
            webbrowser.open(url)
        sys.exit(BUSY)
    srv.reloading = False
    print(f'Collezione (versione locale): http://127.0.0.1:{PORT}/\n'
          f'Inserimento carte: http://127.0.0.1:{PORT}/tools/entry.html\n'
          f'Foto delle carte: http://127.0.0.1:{PORT}/tools/foto.html\n'
          f'Se cambia il codice del server si riavvia da solo. Ctrl+C per fermare.', flush=True)
    if '--no-browser' not in sys.argv:
        webbrowser.open(url)
    threading.Thread(target=watch, args=(srv,), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    srv.server_close()
    sys.exit(RELOAD if srv.reloading else 0)


def guardian():
    args = [a for a in sys.argv[1:] if a != '--child']
    while True:
        try:
            code = subprocess.call([sys.executable, str(WATCH[0]), '--child', *args])
        except KeyboardInterrupt:
            return 0
        if code in (0, BUSY):
            return code
        if '--no-browser' not in args:       # dal secondo avvio in poi il browser resta com'è
            args.append('--no-browser')
        if code == RELOAD:
            continue
        # il figlio si è fermato per un errore, di solito codice appena salvato con uno sbaglio
        print('\nIl server si è fermato per un errore (vedi sopra). Correggi e salva: riparto da solo. '
              'Ctrl+C per uscire.', flush=True)
        first = stamp()
        try:
            while stamp() in (None, first):
                time.sleep(1)
        except KeyboardInterrupt:
            return code


if __name__ == '__main__':
    if '--child' in sys.argv:
        child()
    else:
        sys.exit(guardian())
