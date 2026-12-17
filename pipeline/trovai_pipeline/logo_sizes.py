"""Grandezza del logo per tipo di articolo: dove ha senso distinguere logo piccolo e grande.

Su scarpe, occhiali, cinture, portafogli, portachiavi... il logo ha piu' o meno sempre la stessa
grandezza: lì le voci "logo piccolo" e "logo grande" non si chiedono e non si salvano. Un
articolo "neutro" con un logo vale sia per "logo piccolo" sia per "logo grande" (la vista
catalog_search gli da' tutte e due), cosi' compare in ogni caso.

La tabella ``logo_size_types`` (una riga per sottocategoria) non e' una lista fissa: si parte da
quella predefinita, l'abbigliamento ha sempre la grandezza, e ogni tipo nuovo che compare nel
catalogo (un portachiavi tra un mese) lo classifica Gemini una volta sola, con una chiamata per
tutti i tipi nuovi insieme.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping

LOGO = "con logo"
SIZES = ("logo piccolo", "logo standard", "logo grande")
_SIZES_SQL = ", ".join(f"'{size}'" for size in SIZES)

# Sottocategoria -> il logo puo' essere piccolo o grande? (origin 'predefinita')
DEFAULT_LOGO_SIZE_TYPES: dict[str, bool] = {
    **{s: False for s in ("sneakers", "stivali", "sandali", "scarpe", "ciabatte", "mocassini", "ballerine",
                          "scarpe da barca", "occhiali", "cinture", "portafogli", "calze", "gioielli")},
    **{s: True for s in ("borse", "zaini", "cappelli", "valigie")},
    # Intimo: il logo sta quasi sempre sull'elastico, la grandezza non aiuta a cercare.
    "intimo": False,
}
CLOTHING = "abbigliamento"
EXAMPLES_PER_TYPE = 3


def ensure_logo_size_schema(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS logo_size_types (
            sottocategoria TEXT PRIMARY KEY,
            has_size BOOLEAN NOT NULL,
            origin TEXT NOT NULL DEFAULT 'predefinita',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for subcategory, has_size in DEFAULT_LOGO_SIZE_TYPES.items():
        # Le righe scritte a mano (origin 'utente') o da Gemini restano.
        conn.execute("""
            INSERT INTO logo_size_types (sottocategoria, has_size, origin) VALUES (?, ?, 'predefinita')
            ON CONFLICT (sottocategoria) DO UPDATE SET has_size = excluded.has_size, origin = 'predefinita',
                updated_at = CURRENT_TIMESTAMP
            WHERE logo_size_types.origin IN ('predefinita', 'regola')
        """, (subcategory, has_size))


def unknown_types(conn) -> dict[str, dict[str, Any]]:
    """Tipi del catalogo non ancora in tabella. L'abbigliamento si scrive subito (ha sempre la
    grandezza); gli altri tornano con qualche titolo d'esempio, da chiedere a Gemini."""
    rows = conn.execute("""
        SELECT products.sottocategoria, min(products.product_type),
               (array_agg(products.source_title ORDER BY products.id))[1:?]
        FROM catalog_products AS products
        LEFT JOIN logo_size_types AS known ON known.sottocategoria = products.sottocategoria
        WHERE products.sottocategoria IS NOT NULL AND known.sottocategoria IS NULL
        GROUP BY products.sottocategoria ORDER BY 1
    """, (EXAMPLES_PER_TYPE,)).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for subcategory, product_type, titles in rows:
        if (product_type or CLOTHING) == CLOTHING:
            conn.execute("INSERT INTO logo_size_types (sottocategoria, has_size, origin) VALUES (?, TRUE, 'regola') "
                         "ON CONFLICT DO NOTHING", (subcategory,))
        else:
            out[subcategory] = {"tipo": product_type, "esempi": [t for t in titles or [] if t]}
    return out


def logo_size_prompt(types: Mapping[str, Mapping[str, Any]]) -> str:
    items = [{"sottocategoria": key, "tipo": value.get("tipo"), "esempi": value.get("esempi", [])}
             for key, value in types.items()]
    return f"""Sei un esperto di moda e accessori. Per ogni tipo di articolo dimmi se ha senso
distinguere un logo del marchio PICCOLO da un logo GRANDE quando qualcuno cerca un prodotto.
Rispondi false per gli articoli piccoli o dove il logo ha sempre piu' o meno la stessa grandezza
(scarpe, occhiali, cinture, portafogli, calze, gioielli, portachiavi, orologi, cover...).
Rispondi true dove un logo enorme e un logo piccolo si distinguono davvero (borse, zaini, cappelli,
valigie, teli, ombrelli...).
Restituisci SOLO JSON: [{{"sottocategoria": "...", "grandezza_logo": true/false}}]
Tipi:
{json.dumps(items, ensure_ascii=False)}"""


def classify_new_types(conn, generate: Callable[[str], str] | None) -> dict[str, int]:
    """Tipi nuovi: abbigliamento con la grandezza; gli altri li classifica Gemini (una chiamata).
    Senza Gemini (o se non risponde) restano in attesa e si comportano come prima: grandezza."""
    unknown = unknown_types(conn)
    stats = {"tipi_logo_nuovi": len(unknown), "tipi_logo_classificati": 0}
    if not unknown or generate is None:
        conn.commit()
        return stats
    conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
    try:
        reply = json.loads(generate(logo_size_prompt(unknown)))
    except Exception as exc:  # si riprova al prossimo passaggio
        print(f"Grandezza del logo per i tipi nuovi non classificata: {str(exc)[:160]}")
        return stats
    for item in reply if isinstance(reply, list) else []:
        if not isinstance(item, Mapping) or item.get("sottocategoria") not in unknown:
            continue
        if not isinstance(item.get("grandezza_logo"), bool):
            continue
        conn.execute("INSERT INTO logo_size_types (sottocategoria, has_size, origin) VALUES (?, ?, 'gemini') "
                     "ON CONFLICT DO NOTHING", (item["sottocategoria"], item["grandezza_logo"]))
        stats["tipi_logo_classificati"] += 1
    conn.commit()
    return stats


def neutral_products(conn) -> set[int]:
    """Prodotti il cui tipo non distingue la grandezza del logo."""
    return {int(r[0]) for r in conn.execute("""
        SELECT products.id FROM catalog_products AS products
        JOIN logo_size_types AS types ON types.sottocategoria = products.sottocategoria AND NOT types.has_size
    """).fetchall()}


def drop_sizes_on_neutral(conn) -> int:
    """Sugli articoli neutri la grandezza diventa "con logo" (stessa fonte), poi si toglie."""
    conn.execute(f"""
        INSERT INTO catalog_product_features (product_id, feature, source)
        SELECT DISTINCT features.product_id, '{LOGO}', features.source
        FROM catalog_product_features AS features
        JOIN catalog_products AS products ON products.id = features.product_id
        JOIN logo_size_types AS types ON types.sottocategoria = products.sottocategoria AND NOT types.has_size
        WHERE features.feature IN ({_SIZES_SQL})
        ON CONFLICT DO NOTHING
    """)
    removed = conn.execute(f"""
        DELETE FROM catalog_product_features AS features
        USING catalog_products AS products, logo_size_types AS types
        WHERE products.id = features.product_id AND types.sottocategoria = products.sottocategoria
          AND NOT types.has_size AND features.feature IN ({_SIZES_SQL})
    """).rowcount
    return int(removed or 0)


def gemini_generate_logo_sizes(api_key: str, model: str) -> Callable[[str], str]:
    from google.genai import types

    from trovai_pipeline.catalog_features import _json_generator
    from trovai_pipeline.gemini import RateLimiter, gemini_client

    schema = types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["sottocategoria", "grandezza_logo"], properties={
            "sottocategoria": types.Schema(type=types.Type.STRING),
            "grandezza_logo": types.Schema(type=types.Type.BOOLEAN),
        }))
    return _json_generator(gemini_client(api_key), model, schema, RateLimiter())
