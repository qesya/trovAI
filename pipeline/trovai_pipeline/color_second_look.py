"""Secondo sguardo di Gemini sui colori incerti (decisione del 25/12: il colore, da solo, non manda ad Astra).

Colore o tonalita' sotto la soglia (85), o pixel non d'accordo: Gemini riguarda la foto senza sapere cosa aveva
detto la prima volta. Per grafiche e loghi vede il ritaglio ingrandito, per il capo la foto intera. Se la
seconda lettura e' uguale a quello che c'e' nel database, ed e' sicura, il colore e' "sicuro"; altrimenti resta
"incerto". Non cambia mai i colori salvati: scrive solo catalog_color_second_looks. Chi va gia' ad Astra perche'
e' complesso non si riguarda (lo rileggera' lei)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import Any, Callable, Iterable, Mapping

LOOKS_PER_CALL = 8
ROUNDS = (LOOKS_PER_CALL, 4, 1)
MIN_CROP_SIDE = 384  # un logo di pochi pixel si ingrandisce: cosi' Gemini lo guarda davvero
SURE, UNSURE = "sicuro", "incerto"


def ensure_second_look_schema(conn) -> None:
    from trovai_pipeline.database import private_tables

    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS catalog_color_second_looks (
            chiave TEXT PRIMARY KEY,
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            stato TEXT NOT NULL CHECK (stato IN ('{SURE}', '{UNSURE}')),
            colori TEXT[] NOT NULL DEFAULT '{{}}',
            tonalita TEXT,
            confidenza INTEGER,
            firma TEXT NOT NULL,
            aggiornato_il TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    private_tables(conn, "catalog_color_second_looks")


def _signature(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def graphic_key(graphic: Mapping[str, Any]) -> str:
    return f"{'l' if graphic['solo_logo'] else 'g'}{graphic['id']}"


def graphic_signature(graphic: Mapping[str, Any]) -> str:
    """Cosa si e' riguardato: se la prima lettura cambia, il secondo sguardo vecchio non vale piu'."""
    return _signature([graphic.get(k) for k in ("colori", "colori_dubbi", "confidenza_colori", "colore_controllo")])


def garment_key(doubt: Mapping[str, Any]) -> str:
    return f"p{doubt['product_id']}-{_signature(doubt['foto'])}"


def garment_signature(doubt: Mapping[str, Any]) -> str:
    return _signature([doubt["perche"], doubt["colori"], doubt["tonalita"]])


def saved_looks(conn) -> dict[str, tuple[str, str]]:
    """chiave -> (stato, firma)."""
    if not conn.execute("SELECT to_regclass('catalog_color_second_looks')").fetchone()[0]:
        return {}
    return {str(r[0]): (str(r[1]), str(r[2])) for r in conn.execute(
        "SELECT chiave, stato, firma FROM catalog_color_second_looks").fetchall()}


def look_state(looks: Mapping[str, tuple[str, str]], key: str, signature: str) -> str | None:
    state, signed = looks.get(key, (None, None))
    return state if signed == signature else None


def same_colors(first: Iterable[str], second: Iterable[str]) -> bool:
    """Le due letture dicono gli stessi colori, nei due sensi (quelli simili valgono come uguali)."""
    from trovai_pipeline.catalog_prints import pixels_agree

    first, second = list(first), list(second)
    return bool(first and second) and all(pixels_agree(c, second) for c in first) and all(pixels_agree(c, first) for c in second)


def verdict(item: Mapping[str, Any], colors: list[str], tone: str | None, confidence: int | None, minimum: int) -> str:
    if confidence is None or confidence < minimum or not colors:
        return UNSURE
    if item["tipo"] == "grafica":
        return SURE if same_colors(item["colori"], colors) else UNSURE
    # Capo: il colore piu' presente deve essere uno dei principali del database, con la stessa tonalita'.
    return SURE if colors[0] in item["colori"] and item["tonalita"] in (None, tone) else UNSURE


def looks_to_do(conn, rule) -> list[dict[str, Any]]:
    from trovai_pipeline.deep_analysis import garment_doubts, saved_graphics, unread_graphics, unsure_color

    looks = saved_looks(conn)
    graphics = saved_graphics(conn, replace(rule, colors=False))
    complex_products = {pid for pid, items in graphics.items() if any(g["motivi"] for g in items)} | unread_graphics(conn, graphics)
    out: list[dict[str, Any]] = []
    for pid, items in graphics.items():
        for g in items:
            signature = graphic_signature(g)
            # Senza riquadro non c'e' niente da ingrandire: resta incerto.
            if pid not in complex_products and g.get("riquadro") and g.get("colori") \
                    and unsure_color({**g, "secondo_sguardo": None}, rule.min_confidence) \
                    and not look_state(looks, graphic_key(g), signature):
                out.append({"tipo": "grafica", "chiave": graphic_key(g), "firma": signature, "product_id": pid,
                            "colori": g["colori"], "tonalita": None, "riquadro": g["riquadro"], "foto": int(g["foto"] or 1)})
    for doubt in garment_doubts(conn, rule.min_confidence):
        # Senza un colore nel database non c'e' niente da confermare.
        if doubt["product_id"] not in complex_products and doubt["colori"] and doubt["foto"] \
                and not look_state(looks, garment_key(doubt), garment_signature(doubt)):
            out.append({**doubt, "tipo": "capo", "chiave": garment_key(doubt), "firma": garment_signature(doubt)})
    return list({item["chiave"]: item for item in out}.values())


def second_look_prompt(batch: list[dict[str, Any]]) -> str:
    from trovai_pipeline.visual_enrichment import PALETTE

    data = [{"id": n, "guarda": item["tipo"]} for n, item in enumerate(batch, 1)]
    return f"""Ogni foto ha un id. Di' solo i colori di quello che c'e' da guardare:
- "grafica": la foto e' il ritaglio di un logo, un disegno o una scritta su un capo. colori = tutti i colori della
  GRAFICA, dal piu' presente, non quello del tessuto o del materiale attorno. Se e' impressa o in rilievo nello
  stesso materiale, il colore e' quello del materiale. Ombre, pieghe e riflessi non sono colori;
- "capo": colori = SOLO il colore che copre la parte maggiore del prodotto, non lo sfondo, la persona o le ombre.
Colori ammessi: {", ".join(PALETTE)}.
tonalita: quanto e' chiaro o scuro il primo colore (chiaro, medio, scuro).
confidenza: da 0 a 100, per colori e tonalita' insieme: vale la cosa di cui sei MENO sicuro. Se non si vede bene
abbassala, non indovinare.
Rispondi con un elenco: [{{"id": 1, "colori": ["..."], "tonalita": "...", "confidenza": 0-100}}].
{json.dumps(data, ensure_ascii=False)}"""


def gemini_second_look(api_key: str, model: str) -> Callable[..., str]:
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client
    from trovai_pipeline.catalog_features import _json_generator
    from trovai_pipeline.visual_enrichment import PALETTE, SHADES

    schema = types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["id", "colori", "tonalita", "confidenza"], properties={
            "id": types.Schema(type=types.Type.INTEGER),
            "colori": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING, enum=list(PALETTE))),
            "tonalita": types.Schema(type=types.Type.STRING, enum=list(SHADES)),
            "confidenza": types.Schema(type=types.Type.INTEGER),
        }))
    return _json_generator(ai_client("colore_logo", api_key), model, schema)


def _enlarged_crop(data: bytes, box: list[int]) -> tuple[bytes, str]:
    import io

    from PIL import Image

    from trovai_pipeline.catalog_prints import crop_box

    crop, mime = crop_box(data, box, margin=0.15)
    with Image.open(io.BytesIO(crop)) as image:
        scale = MIN_CROP_SIDE / max(image.size)
        if scale <= 1:
            return crop, mime
        out = io.BytesIO()
        image.convert("RGB").resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                                    Image.Resampling.LANCZOS).save(out, format="PNG")
        return out.getvalue(), "image/png"


def second_look(conn, generate: Callable[..., str], download: Callable[[str], tuple[bytes, str]], rule) -> dict[str, int]:
    from trovai_pipeline.catalog_facets import download_photo
    from trovai_pipeline.catalog_prints import _PhotoCache, graphic_colors, percent
    from trovai_pipeline.database import write_with_reconnect
    from trovai_pipeline.visual_enrichment import SHADES

    ensure_second_look_schema(conn)
    stats = {"colori_riguardati": 0, "colori_ora_sicuri": 0, "chiamate_secondo_sguardo": 0, "errori_secondo_sguardo": 0}
    photos = _PhotoCache(conn, download)
    for most in ROUNDS:  # chi resta senza risposta si richiede subito, alla fine da solo
        todo = looks_to_do(conn, rule)
        for start in range(0, len(todo), most):
            batch, images = [], []
            for item in todo[start:start + most]:
                conn.commit()  # nessuna transazione aperta durante l'attesa
                try:
                    if item["tipo"] == "grafica":
                        photo = photos.get(item["product_id"], item["foto"])
                        if photo is None:
                            continue
                        data, mime = _enlarged_crop(photo[0], list(item["riquadro"]))
                    else:
                        data, mime, _ = download_photo(item["foto"], download)
                except Exception as exc:  # foto non disponibile: resta incerto, si riprova la volta dopo
                    print(f"Secondo sguardo {item['chiave']}: foto non disponibile ({str(exc)[:100]})")
                    continue
                batch.append(item)
                images.append((len(batch), data, mime))
            if not batch:
                continue
            conn.commit()
            stats["chiamate_secondo_sguardo"] += 1
            try:
                reply = json.loads(generate(second_look_prompt(batch), images))
            except Exception as exc:
                stats["errori_secondo_sguardo"] += 1
                print(f"Secondo sguardo non riuscito: {str(exc)[:160]}")
                continue
            rows = []
            for answer in reply if isinstance(reply, list) else []:
                number = answer.get("id") if isinstance(answer, Mapping) else None
                if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= len(batch):
                    continue
                item, colors = batch[number - 1], graphic_colors(answer.get("colori"))
                tone = answer.get("tonalita") if answer.get("tonalita") in SHADES else None
                confidence = percent(answer.get("confidenza"))
                state = verdict(item, colors, tone, confidence, rule.min_confidence)
                rows.append((item["chiave"], item["product_id"], state, colors, tone, confidence, item["firma"]))

            def write(rows=rows) -> None:
                for row in rows:
                    conn.execute("""
                        INSERT INTO catalog_color_second_looks (chiave, product_id, stato, colori, tonalita, confidenza, firma)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (chiave) DO UPDATE SET product_id = excluded.product_id, stato = excluded.stato,
                            colori = excluded.colori, tonalita = excluded.tonalita, confidenza = excluded.confidenza,
                            firma = excluded.firma, aggiornato_il = CURRENT_TIMESTAMP
                    """, row)

            write_with_reconnect(conn, write)
            stats["colori_riguardati"] += len(rows)
            stats["colori_ora_sicuri"] += sum(row[2] == SURE for row in rows)
    return stats
