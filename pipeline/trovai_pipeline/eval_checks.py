"""Controllo di cosa ha scritto Gemini nel catalogo di valutazione (sola lettura).

Stampa, per le novita' di dicembre: caratteristiche per gruppo, voci entrate dalle proposte
di Gemini, proposte in attesa, decisioni foto contro negozio, prestazioni viste solo in foto,
stili vicini e prodotti ancora da leggere. Non scrive niente e non stampa chiavi.

Uso:  python -m trovai_pipeline.eval_checks            (schema trovai_eval)
      python -m trovai_pipeline.eval_checks --schema altro_schema
      python -m trovai_pipeline.eval_checks --colori "Boxy Jacquard" --colori "Sarick"
      python -m trovai_pipeline.eval_checks --colori-corretti
      python -m trovai_pipeline.eval_checks --caratteristiche "S-Norm"
      python -m trovai_pipeline.eval_checks --esporta-catalogo catalogo-eval.json
      python -m trovai_pipeline.eval_checks --analisi-profonda
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Callable

DEFAULT_SCHEMA = "trovai_eval"


def _exists(conn, table: str) -> bool:
    return bool(conn.execute("SELECT to_regclass(current_schema() || '.' || ?) IS NOT NULL", (table,)).fetchone()[0])


def _column(conn, table: str, column: str) -> bool:
    return bool(conn.execute("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?
    """, (table, column)).fetchone())


def report(conn, out: Callable[[str], Any] = print) -> None:
    """Scrive il resoconto con ``out`` (una riga alla volta)."""
    def section(title: str) -> None:
        out("")
        out(f"== {title}")

    section("Caratteristiche per gruppo (prodotti con almeno una voce del gruppo)")
    if _column(conn, "feature_vocabulary", "gruppo"):
        for group, products, voices in conn.execute("""
            SELECT COALESCE(vocabulary.gruppo, '-'), COUNT(DISTINCT found.product_id),
                   string_agg(DISTINCT found.feature, ', ' ORDER BY found.feature)
            FROM catalog_product_features AS found
            JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature
            WHERE vocabulary.kind = 'caratteristica'
            GROUP BY 1 ORDER BY 2 DESC
        """).fetchall():
            out(f"  {group}: {products} prodotti ({voices})")
    else:
        out("  (pipeline vecchia: nessun gruppo)")

    section("Voci entrate dalle proposte di Gemini (almeno 3 prodotti)")
    rows = conn.execute("""
        SELECT vocabulary.key, COALESCE(vocabulary.gruppo, '-'), vocabulary.query_terms,
               (SELECT COUNT(*) FROM catalog_product_features AS f WHERE f.feature = vocabulary.key)
        FROM feature_vocabulary AS vocabulary WHERE vocabulary.origin = 'gemini' ORDER BY 1
    """).fetchall()
    for key, group, terms, products in rows:
        out(f"  {key} [{group}] su {products} prodotti; sinonimi: {', '.join(t for t in (terms or []) if t != key) or '-'}")
    if not rows:
        out("  nessuna")

    if _exists(conn, "feature_proposals"):
        from trovai_pipeline.catalog_features import known_terms, known_voice

        index = known_terms(conn)
        rows = conn.execute("""
            SELECT term, gruppo, COUNT(DISTINCT product_id),
                   ARRAY(SELECT DISTINCT unnest(synonyms) FROM feature_proposals AS same
                         WHERE same.term = proposals.term)
            FROM feature_proposals AS proposals GROUP BY term, gruppo ORDER BY 3 DESC, 1
        """).fetchall()
        pending = [(t, g, n) for t, g, n, syn in rows if known_voice(t, syn or [], index) is None]
        repeated = [(t, known_voice(t, syn or [], index), n) for t, g, n, syn in rows
                    if known_voice(t, syn or [], index) is not None]
        section("Proposte in attesa (meno di 3 prodotti), le piu' frequenti")
        for term, group, products in pending[:20]:
            out(f"  {term} [{group}]: {products} prodotti")
        if not pending:
            out("  nessuna")
        if repeated:
            section("Proposte che ripetono una voce gia' nella lista (scartate)")
            for term, key, products in repeated[:15]:
                out(f"  {term} = {key} ({products} prodotti)")

    if _exists(conn, "catalog_feature_overrides"):
        section("Foto contro negozio: voci del negozio tolte (due letture di Gemini uguali)")
        rows = conn.execute("""
            SELECT products.source_title, overrides.feature, overrides.replaced_by
            FROM catalog_feature_overrides AS overrides
            JOIN catalog_products AS products ON products.id = overrides.product_id ORDER BY 1
        """).fetchall()
        for title, removed, kept in rows:
            out(f"  {title}: tolto '{removed}', resta '{kept}'")
        if not rows:
            out("  nessuna (nei contrasti ha vinto il negozio)")

    if _column(conn, "catalog_product_features", "confidence"):
        section("Prestazioni viste solo in foto (confidenza buona o media)")
        rows = conn.execute("""
            SELECT products.source_title, found.feature, found.confidence
            FROM catalog_product_features AS found
            JOIN catalog_products AS products ON products.id = found.product_id
            WHERE found.confidence <> 'alta'
              AND NOT EXISTS (SELECT 1 FROM catalog_product_features AS sure
                              WHERE sure.product_id = found.product_id AND sure.feature = found.feature
                                AND sure.confidence = 'alta')
            ORDER BY 1, 2
        """).fetchall()
        for title, feature, confidence in rows:
            out(f"  {title}: {feature} ({confidence})")
        if not rows:
            out("  nessuna")

    if _column(conn, "facet_vocabulary", "simili"):
        section("Stili vicini (estetica e formalita')")
        for facet, key, near, gemini in conn.execute("""
            SELECT facet, key, simili, simili_gemini FROM facet_vocabulary
            WHERE facet IN ('estetica', 'formalita') AND enabled ORDER BY 1, 2
        """).fetchall():
            fixed = " (corretto a mano)" if gemini is not None and list(near or []) != list(gemini or []) else ""
            out(f"  {facet} {key} -> {', '.join(near or []) or '-'}{fixed}")

    if _column(conn, "catalog_image_ai_assets", "photo_source"):
        section("Foto lette da Gemini: originali, ridotte, miniature")
        for source, count in conn.execute("""
            SELECT COALESCE(photo_source, 'non registrata (letta prima di dicembre)'), COUNT(*)
            FROM catalog_image_ai_assets GROUP BY 1 ORDER BY 2 DESC
        """).fetchall():
            out(f"  {source}: {count}")
        rows = conn.execute("""
            SELECT DISTINCT products.source_title
            FROM catalog_image_ai_assets AS assets
            JOIN offer_visual_enrichments AS links ON links.asset_id = assets.id
            JOIN merchant_offers AS offers ON offers.id = links.offer_id
            JOIN product_variants AS variants ON variants.id = offers.variant_id
            JOIN catalog_products AS products ON products.id = variants.product_id
            WHERE assets.photo_source = 'miniatura' ORDER BY 1
        """).fetchall()
        for (title,) in rows:
            out(f"  in miniatura: {title}")

    section("Caratteristiche di alcuni capi (per un controllo a occhio)")
    for title, features in conn.execute("""
        SELECT products.source_title,
               string_agg(DISTINCT found.feature || ' [' || found.source || ']', ', ' ORDER BY found.feature || ' ['
                          || found.source || ']')
        FROM catalog_products AS products
        JOIN catalog_product_features AS found ON found.product_id = products.id
        JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature AND vocabulary.kind = 'caratteristica'
        WHERE lower(products.source_title) ~ '(felpa|maglion|maglia|t-shirt|camicia|polo|giacca|piumino|cappotto)'
        GROUP BY products.id, products.source_title ORDER BY products.source_title LIMIT 15
    """).fetchall():
        out(f"  {title}: {features}")

    if _exists(conn, "catalog_feature_checks"):
        section("Prodotti non ancora letti da Gemini per le caratteristiche")
        missing = conn.execute("""
            SELECT COUNT(*) FROM catalog_products AS products
            WHERE NOT EXISTS (SELECT 1 FROM catalog_feature_checks AS checks WHERE checks.product_id = products.id)
        """).fetchone()[0]
        out(f"  {missing}" + (" (rilancia: python -m trovai_pipeline.eval_catalog --apply --solo-caratteristiche)"
                              if missing else ""))


COLOR_COLUMNS = ("color", "search_colors", "visual_colors", "principal_colors", "secondary_colors", "color_name",
                 "color_names", "shade", "shade_confidence", "color_resolution", "image_link")


def color_report(conn, words: str, out: Callable[[str], Any] = print) -> None:
    """Colori di ogni offerta il cui titolo contiene ``words``: negozio, foto, decisione finale."""
    available = {r[0] for r in conn.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'catalog_search'
    """).fetchall()}
    columns = [c for c in COLOR_COLUMNS if c in available]
    rows = conn.execute(f"SELECT id, title, {', '.join(columns)} FROM catalog_search WHERE title ILIKE ? ORDER BY title",
                        (f"%{words}%",)).fetchall()
    readings = _exists(conn, "offer_visual_enrichments") and _exists(conn, "catalog_image_ai_assets")
    out("")
    out(f"== Colori dei prodotti con \"{words}\" nel titolo")
    for offer_id, title, *values in rows:
        out(f"  {title}")
        for column, value in zip(columns, values):
            out(f"    {column}: {value}")
        if readings:
            row = conn.execute("""
                SELECT assets.visual_tags_json, links.color_resolution
                FROM offer_visual_enrichments AS links
                JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
                WHERE links.offer_id = ?
            """, (offer_id,)).fetchone()
            for line in photo_reading_lines(*(row or (None, None))):
                out(f"    {line}")
    if not rows:
        out("  nessun prodotto")


def photo_reading_lines(profile: Any, resolution: str | None) -> list[str]:
    """Cosa ha letto Gemini nella foto (quote dei colori, fantasia, dettagli) e la decisione sul colore."""
    if isinstance(profile, str):
        profile = json.loads(profile)
    if not isinstance(profile, dict):
        return ["foto: non letta", f"decisione colore: {resolution or '-'}"]
    secondary = ", ".join(f"{item.get('colore')} {item.get('quota')}%" if isinstance(item, dict) else str(item)
                          for item in profile.get("colori_secondari") or [])
    details = "; ".join(f"{item.get('tipo')} {item.get('colore')} ({item.get('posizione')})"
                        for item in profile.get("dettagli") or [] if isinstance(item, dict))
    return [
        f"foto: principale {profile.get('colore_principale')}, sfumatura {profile.get('sfumatura')} "
        f"(confidenza {profile.get('confidenza_sfumatura')})",
        f"foto, secondari con quota: {secondary or '-'}",
        f"foto, fantasia: {profile.get('fantasia')}; colori della fantasia: "
        f"{', '.join(profile.get('colori_fantasia') or []) or '-'}",
        f"foto, dettagli: {details or '-'}",
        f"decisione colore: {resolution or '-'}",
    ]


def corrected_colors_report(conn, out: Callable[[str], Any] = print) -> None:
    """Offerte in cui la foto ha corretto il colore del negozio (due letture di Gemini uguali)."""
    rows = conn.execute("""
        SELECT search.title, links.color_resolution, links.source_color, search.search_colors, search.image_link
        FROM offer_visual_enrichments AS links
        JOIN catalog_search AS search ON search.id = links.offer_id
        WHERE links.color_resolution LIKE 'foto_corregge_feed%'
        ORDER BY links.color_resolution, search.title
    """).fetchall()
    out("")
    out("== Colori del negozio corretti dalla foto")
    for title, resolution, shop, colors, link in rows:
        kind = "vicini" if resolution.endswith("vicino") else "lontani"
        out(f"  {title}: negozio {shop} -> foto {', '.join(colors or [])} (colori {kind})")
        out(f"    {link}")
    if not rows:
        out("  nessuno")


def features_report(conn, words: str, out: Callable[[str], Any] = print) -> None:
    """Caratteristiche dei prodotti con ``words`` nel titolo: da dove arriva ognuna (testo del
    negozio, tag della foto, Gemini) e la prova: la frase del testo o il tag della foto."""
    from trovai_pipeline.catalog_features import (
        _photo_rows, _product_texts, comparable, load_entries, photo_tag_strings,
    )

    entries = {e.key: e for e in load_entries(conn)}
    products = conn.execute("SELECT id, source_title FROM catalog_products WHERE source_title ILIKE ? ORDER BY 2",
                            (f"%{words}%",)).fetchall()
    out("")
    out(f"== Caratteristiche dei prodotti con \"{words}\" nel titolo")
    if not products:
        out("  nessun prodotto")
        return
    texts = _product_texts(conn)
    photos: dict[int, list[str]] = {}
    for product_id, tags in _photo_rows(conn):
        photos.setdefault(product_id, []).extend(photo_tag_strings(tags))
    has_confidence = _column(conn, "catalog_product_features", "confidence")
    for product_id, title in products:
        out(f"  {title}")
        out(f"    tag della foto: {'; '.join(photos.get(product_id, [])) or '-'}")
        rows = conn.execute(f"""
            SELECT feature, source{", confidence" if has_confidence else ", NULL"}
            FROM catalog_product_features WHERE product_id = ? ORDER BY feature, source
        """, (product_id,)).fetchall()
        for feature, source, confidence in rows:
            entry = entries.get(feature)
            proof = ""
            if entry and source == "testo" and entry.text_pattern:
                padded = f" {comparable(texts.get(product_id, ''))} "
                found = entry.text_pattern.search(padded)
                if found:
                    # La frase intorno alla parola trovata: si capisce se parla davvero di questo capo.
                    around = padded[max(0, found.start() - 70):found.end() + 70].strip()
                    proof = f' - nel testo: "{found.group(0).strip()}" in: "...{around}..."'
            elif entry and source == "foto" and entry.photo_pattern:
                tags = [t for t in photos.get(product_id, []) if entry.photo_pattern.search(f" {comparable(t)} ")]
                proof = f' - tag della foto: "{"; ".join(tags)}"' if tags else ""
            sure = f", confidenza {confidence}" if confidence and confidence != "alta" else ""
            out(f"    {feature} [{source}{sure}]{proof}")
        if not rows:
            out("    nessuna caratteristica")
        if _exists(conn, "catalog_product_prints"):
            for print_id, where, size, kind, scene, written, description in conn.execute("""
                SELECT id, posizione, grandezza, tipo, scena, testo, descrizione
                FROM catalog_product_prints WHERE product_id = ? ORDER BY id
            """, (product_id,)).fetchall():
                subjects = [r[0] for r in conn.execute(
                    "SELECT subject FROM catalog_print_subjects WHERE print_id = ? AND direct ORDER BY subject",
                    (print_id,)).fetchall()]
                details = ", ".join(v for v in (where, size, kind) if v)
                out(f"    stampa ({details or '-'}): {description}")
                out(f"      soggetti: {', '.join(subjects) or '-'}" + (f"; scena: {scene}" if scene else "")
                    + (f'; scritta: "{written}"' if written else ""))


PRINT_AND_LOGO = ("con stampa", "con logo", "logo piccolo", "logo standard", "logo grande", "ricamato")


def _has_column(conn, table: str, column: str) -> bool:
    return conn.execute("""
        SELECT count(*) FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?
    """, (table, column)).fetchone()[0] > 0


def prints_report(conn, out: Callable[[str], Any] = print) -> None:
    """Tutti i prodotti con una stampa o un logo: da dove arriva ogni voce, le stampe salvate
    con i loro soggetti, la foto da aprire per controllare, e i dubbi da guardare per primi."""
    if not _exists(conn, "catalog_product_prints"):
        out("")
        out("== Stampe e loghi: la pipeline non ha ancora le stampe (fai girare eval_catalog --solo-caratteristiche)")
        return
    graphics = conn.execute("""
        SELECT count(*) FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'catalog_product_prints' AND column_name = 'tecnica'
    """).fetchone()[0] > 0
    # Una grafica che e' il logo, o ricamata o applicata, non fa "con stampa".
    only_prints = "WHERE NOT p.del_marchio AND COALESCE(p.tecnica, 'stampata') = 'stampata'" if graphics else ""
    rows = conn.execute(f"""
        SELECT f.product_id, f.feature,
               CASE WHEN f.confidence = 'dal testo' THEN f.source || ' (solo dal testo, non in foto)' ELSE f.source END
        FROM catalog_product_features AS f
        WHERE f.feature IN ({", ".join("?" for _ in PRINT_AND_LOGO)})
        UNION SELECT p.product_id, 'con stampa', 'stampa salvata' FROM catalog_product_prints AS p {only_prints}
        UNION SELECT p.product_id, 'grafica', 'grafica salvata' FROM catalog_product_prints AS p
    """, PRINT_AND_LOGO).fetchall()
    voices: dict[int, dict[str, set[str]]] = {}
    for product_id, feature, source in rows:
        voices.setdefault(int(product_id), {}).setdefault(feature, set()).add(source)
    checked = {(int(r[0]), r[1]) for r in conn.execute(
        "SELECT product_id, feature FROM catalog_feature_checks WHERE feature IN ('con stampa')").fetchall()}
    photo = dict(conn.execute("""
        SELECT product_id, min(image_link) FROM product_color_variants WHERE image_link IS NOT NULL GROUP BY product_id
    """).fetchall())
    titles = dict(conn.execute("SELECT id, source_title FROM catalog_products").fetchall())
    useless = {int(r[0]) for r in conn.execute("SELECT product_id FROM catalog_photo_reviews WHERE NOT utile").fetchall()} \
        if _exists(conn, "catalog_photo_reviews") else set()
    # Articoli in cui la grandezza del logo non conta (scarpe, occhiali...): niente dubbio.
    neutral: set[int] = set()
    if _exists(conn, "logo_size_types"):
        from trovai_pipeline.logo_sizes import neutral_products

        neutral = neutral_products(conn)
    out("")
    out("== Stampe e loghi di tutti i prodotti (prima i dubbi)")
    doubts: dict[int, list[str]] = {}
    unmeasured: list[tuple[int, str, str | None, str]] = []
    for product_id, found in voices.items():
        print_sources = found.get("con stampa", set()) - {"stampa salvata"}
        notes = []
        if print_sources == {"foto"} and (product_id, "con stampa") in checked:
            notes.append("\"con stampa\" solo dai tag della foto: Gemini, guardando la foto, non la vede")
        if "gemini" in print_sources and "stampa salvata" not in found.get("con stampa", set()):
            notes.append("Gemini dice \"con stampa\" ma non ha descritto nessuna stampa")
        if "con logo" in found and not ({"logo piccolo", "logo standard", "logo grande"} & set(found)) \
                and product_id not in neutral:
            notes.append("logo senza grandezza: non si vede in nessuna foto (o Gemini non e' sicuro); "
                         "non esce per \"logo piccolo/standard/grande\"")
        if "con stampa" in found and "ricamato" in found and not (print_sources - {"foto"}):
            notes.append("ricamato e \"con stampa\" insieme: un ricamo non e' una stampa")
        doubts[product_id] = notes
    order = sorted(voices, key=lambda pid: (not doubts[pid], str(titles.get(pid) or "")))
    for product_id in order:
        found = voices[product_id]
        out(f"  {titles.get(product_id) or product_id}")
        if photo.get(product_id):
            # La foto a grandezza piena, la stessa che riceve Gemini (non la miniatura 200x200 del feed).
            from trovai_pipeline.image_embeddings import full_size_image_url

            out(f"    foto: {full_size_image_url(photo[product_id])}"
                + ("  (NON utile per Gemini: non mostra il prodotto, conta solo il testo)" if product_id in useless else ""))
        for feature in PRINT_AND_LOGO:
            sources = sorted(found.get(feature, set()) - {"stampa salvata"})
            if sources:
                out(f"    {feature} [{', '.join(sources)}]")
        colored = _has_column(conn, "catalog_product_prints", "colori")
        extra = "tecnica, del_marchio" if graphics else "NULL, FALSE"
        extra += ", colori, riquadro IS NOT NULL, image_embedding IS NOT NULL" if colored else ", '{}'::text[], FALSE, FALSE"
        extra += ", larghezza_relativa" if _has_column(conn, "catalog_product_prints", "larghezza_relativa") else ", NULL"
        extra += ", misura_mancante" if _has_column(conn, "catalog_product_prints", "misura_mancante") else ", NULL"
        for (print_id, where, size, kind, scene, written, description, technique, of_brand, colors, boxed,
             cropped, width, missing) in conn.execute(f"""
            SELECT id, posizione, grandezza, tipo, scena, testo, descrizione, {extra}
            FROM catalog_product_prints WHERE product_id = ? ORDER BY id
        """, (product_id,)).fetchall():
            sized = _has_column(conn, "catalog_print_subjects", "larghezza_relativa")
            why = "misura_mancante" if _has_column(conn, "catalog_print_subjects", "misura_mancante") else "NULL"
            subject_rows = conn.execute(
                f"SELECT subject, {'larghezza_relativa' if sized else 'NULL'}, {why} FROM catalog_print_subjects "
                "WHERE print_id = ? AND direct ORDER BY subject", (print_id,)).fetchall()
            # Soggetto senza misura dentro una grafica misurata: il suo motivo (senza la grafica vale quello della grafica).
            subjects = [f"{r[0]} ({round(float(r[1]) * 100)}%)" if r[1] is not None
                        else f"{r[0]} (non misurato: {r[2]})" if r[2] and width is not None else r[0]
                        for r in subject_rows]
            details = ", ".join(v for v in (where, size, kind, "del marchio" if of_brand else "") if v)
            name = {"stampata": "stampa", "ricamata": "ricamo", "applicata": "toppa",
                    "tessuta": "lavorata nella maglia", "impressa": "in rilievo"}.get(technique or "", "grafica")
            out(f"    {name} ({details or '-'}): {description}"
                + (f" [largo {round(float(width) * 100)}% del capo]" if width is not None
                   else f" [grandezza decisa da Gemini: {size or 'non detta'}; {missing}]" if missing else ""))
            if width is None and missing and not of_brand:
                unmeasured.append((product_id, f"{name} {where or ''}".strip(), size, missing))
            for subject, _, reason in subject_rows:
                if reason and width is not None:
                    unmeasured.append((product_id, f"soggetto {subject} ({name} {where or ''})".strip(), None, reason))
            out(f"      soggetti: {', '.join(subjects) or '-'}" + (f"; scena: {scene}" if scene else "")
                + (f'; scritta: "{written}"' if written else "") + (f"; colori: {', '.join(colors)}" if colors else "")
                + ("; ritaglio dalla foto: " + ("con vettore" if cropped else "senza vettore") if boxed else ""))
        if _exists(conn, "catalog_product_logos"):
            measured = "larghezza_relativa, grandezza_misurata, colore_controllo, foto, riquadro IS NOT NULL" \
                if _has_column(conn, "catalog_product_logos", "colore_controllo") else "NULL, NULL, NULL, 1, FALSE"
            measured += ", misura_mancante" if _has_column(conn, "catalog_product_logos", "misura_mancante") else ", NULL"
            logos = conn.execute(f"SELECT colori, grandezza, COALESCE(posizione, '') || "
                                 f"COALESCE(', ' || tecnica, ''), {measured} FROM catalog_product_logos "
                                 "WHERE product_id = ? ORDER BY id", (product_id,)).fetchall()
            for colors, size, where, ratio, measured_size, check, number, boxed, missing in logos:
                details = ", ".join(v for v in (where, f"foto {number}" if number and number > 1 else "") if v)
                why = missing or ("manca il riquadro del capo" if boxed else "manca il riquadro del logo")
                if not measured_size:
                    unmeasured.append((product_id, f"logo {where}".strip(), size, why))
                size_text = (f"{measured_size} (largo {round(ratio * 100)}% del capo)" if measured_size
                             else f"grandezza non misurata, {why}{f' (Gemini: {size})' if size else ''}")
                color_text = ", ".join(colors) if colors else "NON letto"
                if check:
                    color_text += f" [controllo sul ritaglio: {check}]"
                out(f"    logo ({details or '-'}): {size_text}; colore {color_text}")
            if "con logo" in found and not any(colors and check != "incerto" for colors, *_, check, _, _, _ in logos):
                doubts[product_id].append("logo senza colore: per \"logo bianco\" esce solo dal pulsante in fondo")
        for note in doubts[product_id]:
            out(f"    DUBBIO: {note}")
    if unmeasured:
        # Grandezza decisa da Gemini e non misurata dal codice: prodotto, grafica, parola di Gemini e motivo.
        # Negli articoli dove la grandezza del logo non conta (scarpe, occhiali...) per il logo va bene cosi'.
        out("")
        out(f"  GRANDEZZA DECISA DA GEMINI (il codice non ha potuto misurarla): {len(unmeasured)}")
        for product_id, what, size, why in unmeasured:
            fine = " -> va bene: per questo articolo la grandezza del logo non conta" \
                if product_id in neutral and what.startswith("logo") else ""
            out(f"    - {titles.get(product_id, product_id)}: {what}, Gemini dice {size or 'niente'}; motivo: {why}{fine}")
    with_prints = sum(1 for f in voices.values() if "grafica" in f)
    out("")
    out(f"  prodotti con stampa o logo: {len(voices)}; con grafiche descritte: {with_prints}; "
        f"foto non utili: {len(useless & set(voices))}; con dubbi: {sum(1 for d in doubts.values() if d)}")
    if _has_column(conn, "catalog_product_logos", "colore_controllo"):
        total, boxed, measured_count, checked = conn.execute("""
            SELECT count(*), count(*) FILTER (WHERE riquadro IS NOT NULL), count(*) FILTER (WHERE grandezza_misurata IS NOT NULL),
                   count(*) FILTER (WHERE colore_controllo IS NOT NULL) FROM catalog_product_logos
        """).fetchone()
        prints_total, prints_boxed = conn.execute(
            "SELECT count(*), count(*) FILTER (WHERE riquadro IS NOT NULL) FROM catalog_product_prints").fetchone()
        out(f"  loghi salvati: {total}; con riquadro: {boxed}; grandezza misurata: {measured_count}; "
            f"colore controllato: {checked}; grafiche con riquadro: {prints_boxed} su {prints_total}")
    if _exists(conn, "logo_size_types"):
        types = conn.execute("SELECT sottocategoria, origin FROM logo_size_types WHERE NOT has_size ORDER BY 1").fetchall()
        out("  tipi senza grandezza del logo (compaiono sia per logo piccolo sia per grande): "
            + ", ".join(f"{t}{' (Gemini)' if o == 'gemini' else ''}" for t, o in types))
    new_nodes = conn.execute("SELECT key, parent FROM print_subject_vocabulary WHERE origin = 'gemini' ORDER BY key").fetchall()
    if new_nodes:
        out("  soggetti nuovi aggiunti da Gemini: " + ", ".join(f"{k} (sotto {p or '-'})" for k, p in new_nodes))
    brand_symbols_report(conn, out)


def brand_symbols_report(conn, out: Callable[[str], Any] = print) -> None:
    """Simbolo del logo di ogni marca (dal web) e i loghi letti in foto che non tornano, da controllare."""
    if not _exists(conn, "brand_logo_symbols"):
        return
    from trovai_pipeline.brand_symbols import brand_key

    rows = conn.execute("SELECT brand_key, brand, stato, simboli, soggetti, origin FROM brand_logo_symbols ORDER BY brand").fetchall()
    out("")
    offline = sum(1 for r in rows if r[5] == "gemini senza ricerca")
    out(f"  SIMBOLI DEI LOGHI (dal web): {len(rows)} marche"
        + (f", {offline} lette senza ricerca (da rifare con la ricerca Google)" if offline else ""))
    table = {key: (brand, state, symbols, set(subjects or [])) for key, brand, state, symbols, subjects, _ in rows}
    origin_of = {r[0]: r[5] for r in rows}
    for key, (brand, state, symbols, _) in table.items():
        what = "; ".join(f"{s.get('descrizione') or '-'} ({', '.join(s.get('soggetti') or [])})" for s in symbols or [])
        out(f"    {brand}: {state}" + (f" -> {what}" if what else "")
            + (" [senza ricerca]" if origin_of[key] == "gemini senza ricerca" else " [a mano]" if origin_of[key] == "manuale"
               else ""))
    # Loghi letti in foto (grafiche del marchio) con soggetti diversi da quelli del web.
    for title, brand, subjects in conn.execute("""
        SELECT c.source_title, c.brand, array_agg(s.subject ORDER BY s.subject)
        FROM catalog_product_prints AS p JOIN catalog_products AS c ON c.id = p.product_id
        JOIN catalog_print_subjects AS s ON s.print_id = p.id AND s.direct
        WHERE p.del_marchio GROUP BY p.id, c.source_title, c.brand ORDER BY c.source_title
    """).fetchall():
        key = brand_key(brand)
        if key not in table:
            continue
        _, state, _, web = table[key]
        if state == "nessuna figura":
            out(f"    DA CONTROLLARE: {title}: logo letto con {', '.join(subjects)}, ma sul web il logo di {table[key][0]} non ha figure")
        elif state == "figura" and not set(subjects) & web:
            out(f"    DA CONTROLLARE: {title}: logo letto con {', '.join(subjects)}, ma sul web il logo di {table[key][0]} "
                f"raffigura {', '.join(sorted(web))}")


# Colonne troppo grandi o inutili per leggere il catalogo a occhio (vettori, JSON grezzi).
_SKIP_COLUMN_WORDS = ("embedding", "vector", "_json", "search_text", "tsv")


def _plain(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if v not in (None, [], {}, "") and not any(w in k for w in _SKIP_COLUMN_WORDS)}


def export_catalog(conn) -> dict[str, Any]:
    """Il catalogo di valutazione in una forma leggibile: un elemento per offerta (riga del catalogo)
    con tutto quello che la pipeline sa del prodotto (caratteristiche, stili, occasioni, grafiche con
    soggetti e scritte, loghi). Serve per scrivere a mano le risposte attese dell'eval."""
    view = "catalog_search_enriched" if _exists(conn, "catalog_search_enriched") else "catalog_search"
    offers = [_plain(json.loads(r[0]) if isinstance(r[0], str) else r[0]) for r in conn.execute(
        f"SELECT to_jsonb(s) FROM {view} AS s ORDER BY s.id").fetchall()]
    tables = [r[0] for r in conn.execute("""
        SELECT table_name FROM information_schema.columns
        WHERE table_schema = current_schema() AND column_name = ? AND table_name LIKE ?
        ORDER BY table_name
    """, ("product_id", "catalog_product%")).fetchall()]
    by_product: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for table in tables:
        for (raw,) in conn.execute(f"SELECT to_jsonb(t) FROM {table} AS t").fetchall():
            row = json.loads(raw) if isinstance(raw, str) else raw
            product = row.pop("product_id", None)
            if product is not None:
                by_product.setdefault(int(product), {}).setdefault(table, []).append(_plain(row))
    # Soggetti e scritte delle grafiche, sotto la loro grafica.
    children: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for table in ("catalog_print_subjects", "catalog_print_texts"):
        if _exists(conn, table):
            for (raw,) in conn.execute(f"SELECT to_jsonb(t) FROM {table} AS t").fetchall():
                row = json.loads(raw) if isinstance(raw, str) else raw
                children.setdefault(int(row.pop("print_id")), {}).setdefault(table, []).append(_plain(row))
    for tables_rows in by_product.values():
        for graphic in tables_rows.get("catalog_product_prints", []):
            graphic.update(children.get(int(graphic.get("id", -1)), {}))
    for offer in offers:
        product = offer.get("product_id")
        if product is not None:
            offer["prodotto"] = by_product.get(int(product), {})
    return {"schema": conn.execute("SELECT current_schema()").fetchone()[0], "offerte": offers}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default=DEFAULT_SCHEMA)
    parser.add_argument("--colori", action="append", default=[], metavar="PAROLE",
                        help="Mostra i colori dei prodotti con queste parole nel titolo (ripetibile).")
    parser.add_argument("--caratteristiche", action="append", default=[], metavar="PAROLE",
                        help="Mostra da dove arriva ogni caratteristica dei prodotti con queste parole nel titolo.")
    parser.add_argument("--colori-corretti", action="store_true",
                        help="Mostra i prodotti in cui la foto ha corretto il colore del negozio.")
    parser.add_argument("--stampe", action="store_true",
                        help="Mostra stampe e loghi di tutti i prodotti, con la foto e i dubbi da controllare.")
    parser.add_argument("--analisi-profonda", action="store_true",
                        help="Quanti prodotti vanno all'analisi profonda delle grafiche, e perche'.")
    parser.add_argument("--esporta-catalogo", metavar="FILE",
                        help="Salva tutto il catalogo (prodotti, stili, occasioni, grafiche) in un file JSON.")
    args = parser.parse_args()

    from trovai_pipeline.config import load_secrets, project_root
    from trovai_pipeline.database import SCHEMA_ENV, connect_database, database_settings, schema_override

    os.environ[SCHEMA_ENV] = args.schema
    schema_override()  # valida il nome (mai "public")
    settings = database_settings(project_root(), load_secrets())
    if settings.backend != "postgres":
        raise SystemExit("Serve PostgreSQL (DATABASE_URL).")
    print(f"CONTROLLO DEL CATALOGO (schema {settings.schema}, sola lettura)")
    with connect_database(settings) as conn:
        if args.analisi_profonda:
            from trovai_pipeline.deep_analysis import deep_analysis_report

            print(deep_analysis_report(conn))
            conn.rollback()
            return
        if args.esporta_catalogo:
            data = export_catalog(conn)
            with open(args.esporta_catalogo, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=1, default=str)
            print(f"Salvate {len(data['offerte'])} offerte in {args.esporta_catalogo}")
            conn.rollback()
            return
        if args.colori or args.colori_corretti or args.caratteristiche or args.stampe:
            for words in args.colori:
                color_report(conn, words)
            if args.colori_corretti:
                corrected_colors_report(conn)
            for words in args.caratteristiche:
                features_report(conn, words)
            if args.stampe:
                prints_report(conn)
        else:
            report(conn)
        conn.rollback()


if __name__ == "__main__":
    main()
