"""Mostra in quali colonne del feed Awin compare il genere (uomo/donna/men/women).

Uso, dalla cartella trovAI-main con l'ambiente attivo e AWIN_FEED_DOWNLOAD_URL impostato:
    python pipeline\\diagnostica_genere.py
Non scrive nulla e non stampa l'URL del feed.
"""
import re
from collections import Counter

from trovai_pipeline.awin_sync import download_rows
from trovai_pipeline.config import load_secrets

GENDER = re.compile(r"(?i)(?<![^\W_])(uomo|donna|unisex|men|mens|women|womens|man|woman|ladies|kids|bambin[oaie])(?![^\W_])")
columns, examples = Counter(), {}
with download_rows(load_secrets()["AWIN_FEED_DOWNLOAD_URL"]) as rows:
    for row in rows:
        for key, value in row.items():
            if key and value and GENDER.search(str(value)):
                columns[key] += 1
                examples.setdefault(key, []).append(str(value)[:120])
print("Colonne che contengono parole di genere (colonna: numero di prodotti):")
for key, count in columns.most_common():
    print(f"- {key}: {count}")
    for sample in examples[key][:3]:
        print(f"    es. {sample}")
