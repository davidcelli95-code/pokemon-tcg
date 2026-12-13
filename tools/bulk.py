"""Caricamento in blocco da CSV o Excel.

    python tools/bulk.py carte.csv            # aggiunge
    python tools/bulk.py carte.xlsx --prova   # simula: cerca e basta, non scrive niente

Colonne (intestazione in prima riga, maiuscole e accenti indifferenti):
    nome, set, rarita            -> obbligatorie (oppure numero al posto del nome)
    condizione, lingua           -> facoltative (default NM, ITA): sono i filtri con cui leggi il min
    min                          -> inserzione più bassa su Cardmarket a parità di condizione e lingua;
                                    max (+20%) e prezzo (mediana) li calcola il tool;
                                    un max scritto da solo trascina il prezzo (mediana tra min e max)
    numero, edizione, note       -> facoltative
    max, prezzo                  -> facoltative: solo per forzare un valore diverso dalla regola
Il CSV può usare ; o , come separatore (Excel in italiano salva con ;).

Le righe con una sola carta trovata vengono aggiunte. Le altre (nessuna o più carte)
finiscono in <file>_da_risolvere.csv con i candidati: compila la colonna numero e
rilancia il bulk su quel file.
"""
import csv
import sys
import unicodedata
from pathlib import Path

import pk_core as core

COLS = {'nome': 'n', 'set': 'set', 'rarita': 'rarity', 'numero': 'num', 'condizione': 'c', 'lingua': 'l',
        'edizione': 'e', 'prezzo': 'p', 'min': 'mn', 'max': 'mx', 'note': 'note'}


def safe_cell(v):
    """Excel esegue come formula una cella che inizia con = + - @: la neutralizzo."""
    v = str(v or '')
    return "'" + v if v[:1] in ('=', '+', '-', '@', '\t', '\r') else v


def norm(h):
    h = unicodedata.normalize('NFKD', str(h or '')).encode('ascii', 'ignore').decode().strip().lower()
    return COLS.get(h, h)


def read_rows(path):
    if path.suffix.lower() in ('.xlsx', '.xlsm'):
        import openpyxl
        rows = list(openpyxl.load_workbook(path, data_only=True).worksheets[0].iter_rows(values_only=True))
    else:
        text = path.read_text(encoding='utf-8-sig')
        rows = list(csv.reader(text.splitlines(), delimiter=';' if text.split('\n')[0].count(';') else ','))
    head = [norm(h) for h in rows[0]]
    out = []
    for i, r in enumerate(rows[1:], start=2):
        row = {h: ('' if v is None else str(v).strip()) for h, v in zip(head, r)}
        if row.get('n') or row.get('num'):
            out.append((i, row))
    return head, out


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')  # la console Windows è cp1252
    args =[a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        sys.exit(__doc__)
    path, dry = Path(args[0]), '--prova' in sys.argv
    head, rows = read_rows(path)
    added, todo = [], []
    for line, r in rows:
        tag = f"riga {line}: {r.get('n') or '#' + r.get('num', '')} ({r.get('set')})"
        try:
            res = core.search(r.get('n', ''), r.get('set', ''), r.get('rarity', ''), r.get('num', ''))
        except Exception as e:  # noqa: BLE001 - una riga sbagliata non deve fermare le altre
            print(f'  ✗ {tag}: {e}')
            todo.append({**r, 'esito': str(e)})
            continue
        cards = res['cards']
        if len(cards) != 1:
            why = 'nessuna carta trovata' if not cards else f'{len(cards)} carte possibili'
            print(f'  ? {tag}: {why}')
            todo.append({**r, 'esito': why, 'candidati': ' | '.join(f"{c['num']} {c['rarity']} [{c['api']}]" for c in cards[:12])})
            continue
        c = cards[0]
        if dry:
            try:                       # stessa regola dell'inserimento vero (core.prices_of): max a mano, controlli
                pr = core.prices_of(r)
            except ValueError as err:
                print(f'  ! {tag}: {err}')
                todo.append({**r, 'esito': str(err), 'candidati': ''})
                continue
            print(f"  ✓ {tag} -> {c['name']} {c['num']} {c['rarity']} {r.get('c') or 'NM'} "
                  f"(min {pr['mn'] if pr['mn'] is not None else '—'} · max {pr['mx'] or '—'} · prezzo {pr['p'] or '—'})")
            continue
        # il numero della riga serviva solo a cercare: in collezione va quello formattato dall'API
        e = core.add_card(c['api'], {**r, 'num': '', 'note': r.get('note') or core.NOTE.get(r.get('rarity', ''), '')})
        added.append(e)
        print(f"  ✓ {tag} -> id {e['id']} {e['n']} {e['num']}{' (doppione)' if e['twin'] else ''}")
    if todo:
        out = path.with_name(path.stem.replace('_da_risolvere', '') + '_da_risolvere.csv')
        keys = ['nome', 'set', 'rarita', 'numero', 'condizione', 'lingua', 'edizione', 'prezzo', 'min', 'max', 'note', 'esito', 'candidati']
        inv = {v: k for k, v in COLS.items()}
        with out.open('w', encoding='utf-8-sig', newline='') as fh:
            w = csv.writer(fh, delimiter=';')
            w.writerow(keys)
            for r in todo:
                w.writerow([safe_cell(r.get(COLS.get(k, k), r.get(k, ''))) for k in keys])
        print(f'\nDa risolvere: {len(todo)} righe -> {out}')
    print(f"\n{'Simulazione: niente scritto. ' if dry else ''}Aggiunte {len(added)}, da risolvere {len(todo)}.")


if __name__ == '__main__':
    main()
