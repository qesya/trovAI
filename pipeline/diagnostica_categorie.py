"""Elenca tutte le categorie del feed Awin (category_name e merchant_category) con il numero di prodotti.

Uso, dalla cartella trovAI-main con l'ambiente attivo e AWIN_FEED_DOWNLOAD_URL impostato:
    python pipeline\\diagnostica_categorie.py
Non scrive nulla e non stampa l'URL del feed.
"""
from collections import Counter

from trovai_pipeline.awin_sync import download_rows
from trovai_pipeline.config import load_secrets

COLUMNS = ("category_name", "merchant_category", "merchant_product_category_path", "product_type")
counts = {column: Counter() for column in COLUMNS}
total = 0
with download_rows(load_secrets()["AWIN_FEED_DOWNLOAD_URL"]) as rows:
    for row in rows:
        total += 1
        for column in COLUMNS:
            value = (row.get(column) or "").strip()
            if column in row:
                counts[column][value or "(vuoto)"] += 1
print(f"Prodotti nel feed: {total}")
for column in COLUMNS:
    if counts[column]:
        print(f"\n{column}:")
        for value, count in counts[column].most_common():
            print(f"- {value}: {count}")
