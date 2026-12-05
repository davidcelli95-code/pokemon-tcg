"""Server locale per l'inserimento di carte singole.

    python tools/server.py

Apre il browser su http://127.0.0.1:8765/tools/entry.html.
Su http://127.0.0.1:8765/ c'è la webapp con i dati aggiornati. Ctrl+C per fermarlo.

Sicurezza:
- ascolta solo su 127.0.0.1: dagli altri dispositivi della rete non è raggiungibile;
- risponde solo se l'Host è 127.0.0.1/localhost (blocca il DNS rebinding);
- le API rispondono solo a richieste dalla propria pagina (Origin, Sec-Fetch-Site, Content-Type),
  quindi un altro sito aperto nel browser non può aggiungere carte (CSRF);
- serve solo i file della webapp e il modulo: niente .git, niente script, niente elenchi di cartelle.
"""
import json
import os
import re
import sys
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import pk_core as core

PORT = 8765
HOSTS = {f'127.0.0.1:{PORT}', f'localhost:{PORT}'}
ORIGINS = {f'http://{h}' for h in HOSTS}
MAX_BODY = 16 * 1024
STATIC = re.compile(r'^/(|index\.html|data\.json|manifest\.webmanifest|favicon\.png|icon-\d+\.png|thumb\.jpg'
                    r'|(img|sp|deco)/[A-Za-z0-9_-]+\.(jpg|png)|tools/entry\.html)$')
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data: https://images.pokemontcg.io https://images.scrydex.com; "
       "connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class Server(ThreadingHTTPServer):
    # su Windows SO_REUSEADDR permette a DUE server di aprire la stessa porta: lo spengo,
    # così un secondo avvio fallisce con "porta già in uso" invece di partire in silenzio
    allow_reuse_address = os.name != 'nt'


class Handler(SimpleHTTPRequestHandler):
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
        if urlparse(self.path).path != '/api/add':
            return self.send_error(404)
        if not self._api_ok(post=True):
            return self.send_error(403)
        size = int(self.headers.get('Content-Length') or 0)
        if not 0 < size <= MAX_BODY:
            return self.send_error(413)

        def add():
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError('richiesta non valida')
            return core.add_card(body.pop('api', ''), {k: v for k, v in body.items() if isinstance(v, (str, int, float))})
        return self._json(add)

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


if __name__ == '__main__':
    url = f'http://127.0.0.1:{PORT}/tools/entry.html'
    try:
        srv = Server(('127.0.0.1', PORT), partial(Handler, directory=str(core.REPO)))
    except OSError:
        print(f'La porta {PORT} è già in uso: probabilmente il server è già aperto in un\'altra finestra.\n'
              f'Il modulo è qui: {url}')
        if '--no-browser' not in sys.argv:
            webbrowser.open(url)
        sys.exit(1)
    print(f'Inserimento carte: {url}\nWebapp aggiornata: http://127.0.0.1:{PORT}/\nCtrl+C per fermare.')
    if '--no-browser' not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
