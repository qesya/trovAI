"""Arricchimento visivo del catalogo: vettori delle immagini e tag visivi.

Per ogni offerta disponibile con immagine:
1. l'immagine viene scaricata e identificata dalla sua impronta (SHA-256): la
   stessa foto usata da piu' negozi o da piu' taglie si analizza una volta sola;
2. Gemini Embedding 2 crea il vettore dell'immagine, salvato in una colonna
   ``vector`` di pgvector (ricerca per somiglianza e futura ricerca con foto);
3. Gemini osserva la foto ed estrae i tag visivi strutturati: colori, fantasia,
   materiale apparente, finiture, dettagli (tipo, colore, posizione), forma,
   scritte visibili, stile e una breve descrizione;
4. i campi del catalogo rimasti vuoti dopo la lettura del feed vengono completati
   con i tag visivi, solo quando la foto da' un'indicazione sicura. I valori
   dichiarati dal negozio non vengono mai sostituiti.

Le chiamate a Gemini avvengono solo per immagini nuove o analizzate con una
versione precedente delle regole: rilanciare il comando non costa nulla.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from trovai_pipeline.feed_cleaner import (
    _COLOR_RULES,
    _MATERIAL_RULES,
    _SUBCATEGORY_PRODUCT_TYPES,
    _SUBCATEGORY_RULES,
    _known_canonical_value,
    current_color_tree,
)
from trovai_pipeline.color_vocabulary import prompt_tree_text
from trovai_pipeline.ai_client import ai_client, ai_settings
from trovai_pipeline.database import own_object, prepare_schema
from trovai_pipeline.text_embeddings import ensure_text_schema
from trovai_pipeline.image_embeddings import (
    DIMENSIONS,
    MODEL_NAME as EMBEDDING_MODEL,
    PHOTO_RESIZED,
    PHOTO_THUMBNAIL,
    create_embedding,
    download_for_gemini,
    download_image,
)

# Modelli dalla configurazione (IA_MODELLO_FOTO, IA_MODELLO_FOTO_COLORE, IA_MODELLO): salvati con i tag.
VISION_MODEL = ai_settings().model_for("foto")
# Cambia quando cambiano schema o regole dei tag: le immagini analizzate con una
# versione precedente vengono rianalizzate (il vettore resta valido).
VISUAL_TAGS_VERSION = "2026-12-02a"
# Soglie oggettive per completare un campo vuoto con la foto.
# Colore scritto SOLO dalla foto (feed vuoto): serve una lettura molto sicura e
# confermata da una seconda lettura indipendente della stessa foto, altrimenti
# il campo resta vuoto. Due analisi della stessa foto ambigua possono dare colori
# diversi ("rosa antico" una volta, "marrone" la volta dopo).
MIN_COLOR_CONFIDENCE = 90
MIN_SUBCATEGORY_CONFIDENCE = 85
# Un colore e' "secondario" solo se copre una parte ben visibile dell'articolo:
# una fibbia dorata o un piccolo logo non rendono giallo un sandalo marrone.
MIN_SECONDARY_SHARE = 15
# Contrasto netto feed/foto: si chiede una seconda opinione solo con foto chiare.
MIN_CONFLICT_CONFIDENCE = 85
# La seconda opinione corregge il feed solo se e' sicura almeno a questo livello.
MIN_REVIEW_CONFIDENCE = 80
# Colori opposti (negozio nero, foto bianca): la foto vince solo se ENTRAMBE le letture
# di Gemini (prima analisi e seconda opinione) danno lo stesso colore con confidenza
# almeno questa, e quel colore e' quello presente in quantita' maggiore.
MIN_FAR_REVIEW_CONFIDENCE = 85


def color_shares(profile: dict[str, Any]) -> dict[str, int]:
    """Quote dei colori della foto; quella del principale e' il resto degli altri."""
    main = _palette_color(profile.get("colore_principale"))
    shares: dict[str, int] = {}
    for item in profile.get("colori_secondari") or []:
        if isinstance(item, dict):
            color = _palette_color(item.get("colore"))
            if color and color != main:
                shares[color] = shares.get(color, 0) + int(item.get("quota") or 0)
    if main:
        shares[main] = max(0, 100 - sum(shares.values()))
    return shares


def is_largest_color(profile: dict[str, Any]) -> bool:
    """Il colore principale della foto e' davvero quello in quantita' maggiore."""
    main = _palette_color(profile.get("colore_principale"))
    shares = color_shares(profile)
    return bool(main) and all(share < shares[main] for color, share in shares.items() if color != main)


def is_far_secondary_conflict(feed_color: str | None, profile: dict[str, Any], feed_shade: str | None = None) -> bool:
    """Il colore del negozio nella foto c'e' solo come secondario ed e' lontano dal
    principale (negozio nero, foto 80% bianca con suola nera): va verificato come un
    conflitto di colori lontani."""
    main = _palette_color(profile.get("colore_principale"))
    if not feed_color or not main or "multicolore" in (feed_color, main) or feed_color == main:
        return False
    if int(profile.get("confidenza_generale") or 0) < MIN_CONFLICT_CONFIDENCE:
        return False
    return feed_color in visible_colors(profile) and not colors_compatible(
        feed_color, main, feed_shade, photo_shade(profile))
REVIEW_MODEL = ai_settings().model_for("foto_colore")
# Cambia quando cambiano le istruzioni della seconda opinione: le seconde opinioni salvate con
# istruzioni vecchie si rifanno (poche chiamate: solo i colori in contrasto).
REVIEW_VERSION = "2026-12-05a"

PALETTE = ("bianco", "nero", "grigio", "blu", "rosso", "verde", "giallo", "rosa", "viola",
           "arancione", "marrone", "beige", "oro", "argento", "multicolore", "sconosciuto")
# I colori madre sono fissi: Gemini sceglie sempre uno di questi (oro e argento diventano giallo e
# grigio). Una sfumatura nuova si mette sotto uno di loro, mai un colore madre nuovo.
PaletteColor = Literal[PALETTE]  # type: ignore[valid-type]
PATTERNS = ("tinta unita", "righe", "quadri", "pois", "floreale", "mimetica", "animalier",
            "stampa grafica", "logo grande", "colour block", "fantasia geometrica", "altro", "sconosciuto")
SUBCATEGORIES = tuple(sorted({rule[0] for rule in _SUBCATEGORY_RULES}))
# Materiali riconoscibili con certezza dall'aspetto. Cotone, lana, sintetico,
# poliestere, seta, cashmere... non si distinguono in foto, e nemmeno la pelle
# vera dalla similpelle o il camoscio dal microcamoscio: per questi la foto resta
# un tag (visual_material) ma non scrive mai il campo materiale del catalogo.
PHOTO_RELIABLE_MATERIALS = frozenset({"denim", "velluto", "gomma", "pile"})
MATERIALS = tuple(rule[0] for rule in _MATERIAL_RULES)


class SecondaryColor(BaseModel):
    colore: PaletteColor = Field(description="Colore della palette.")
    quota: int = Field(ge=0, le=100, description="Percentuale stimata della superficie visibile dell'articolo coperta da questo colore.")


class VisualDetail(BaseModel):
    tipo: str = Field(description="Tipo di dettaglio in italiano: logo, stella, stampa, ricamo, zip, bottoni, tasca, cappuccio, borchie, lacci, fibbia...")
    colore: PaletteColor = Field(description="Colore del dettaglio, uno della palette, oppure 'sconosciuto'.")
    posizione: str = Field(description="Dove si trova: petto, manica, fianco, retro, punta, tallone, suola... oppure 'sconosciuta'.")


# Foto utilizzabili per la ricerca: il prodotto si vede intero (da solo o indossato).
USABLE_FRAMINGS = ("prodotto_intero", "indossato")
# Una foto tagliata ai bordi resta utilizzabile se si vede la maggior parte del
# prodotto (una ciabatta senza il tallone); una ruota o una suola da vicino no.
MIN_VISIBLE_SHARE = 60
# Tante foto di fila non scaricabili: e' la connessione, non le foto. Ci si ferma.
MAX_FAILED_DOWNLOADS_IN_A_ROW = 5
FRAMINGS = (*USABLE_FRAMINGS, "dettaglio", "confezione", "non_pertinente")


class VisualProfile(BaseModel):
    """Solo osservazioni visibili nella foto, in italiano."""

    inquadratura: Literal["prodotto_intero", "indossato", "dettaglio", "confezione", "non_pertinente"] = Field(
        default="prodotto_intero",
        description="Cosa mostra la foto rispetto al prodotto indicato dal negozio: 'prodotto_intero' (si vede "
                    "tutto il prodotto), 'indossato' (tutto il prodotto, addosso a una persona), 'dettaglio' "
                    "(solo una parte: una ruota, una suola, un'etichetta, un tessuto da vicino), 'confezione' "
                    "(scatola o packaging), 'non_pertinente' (un altro prodotto o un'immagine che non c'entra).")
    parte_visibile: int = Field(
        default=100, ge=0, le=100,
        description="Percentuale stimata del prodotto che si vede nella foto (100 = tutto; una scarpa tagliata "
                    "al tallone circa 80; solo la suola o una ruota circa 10).")
    tipo_articolo: str = Field(description="Nome comune dell'articolo, es. 'maglione a collo alto', 'sneakers basse'.")
    sottocategoria: str = Field(description="Una delle sottocategorie ammesse, oppure 'sconosciuto'.")
    confidenza_sottocategoria: int = Field(ge=0, le=100)
    colore_principale: PaletteColor = Field(description="Colore dominante dell'articolo, uno della palette.")
    colori_secondari: list[SecondaryColor] = Field(
        description="Altri colori che coprono una parte ben visibile dell'articolo (massimo 4), con la quota stimata.")
    fantasia: str = Field(description="Una delle fantasie ammesse.")
    colori_fantasia: list[PaletteColor] = Field(description="Colori delle righe, dei quadri o della stampa (vuota se tinta unita).")
    materiale_visivo: str = Field(description="Materiale apparente, uno di quelli ammessi, oppure 'sconosciuto'. Non e' la composizione ufficiale.")
    confidenza_materiale: Literal["alta", "media", "bassa", "sconosciuta"]
    finiture: list[str] = Field(description="Es. lucido, opaco, scamosciato, trapuntato, a coste, a maglia, effetto vissuto, imbottito.")
    dettagli: list[VisualDetail] = Field(description="Fino a 8 dettagli chiaramente visibili, ciascuno con colore e posizione.")
    testo_visibile: list[str] = Field(description="Scritte o loghi leggibili nella foto, esattamente come appaiono (vuota se nessuno).")
    forma: list[str] = Field(description=(
        "Caratteristiche di forma, una voce per parte, con i nomi comuni italiani: collo (girocollo, "
        "scollo a V, collo alto, colletto, cappuccio), maniche (maniche corte, maniche lunghe, senza "
        "maniche, maniche a tre quarti), vestibilita' (slim, regular, oversize), lunghezza (crop, midi, "
        "maxi), vita (vita alta, vita bassa), chiusura (zip, bottoni, lacci, strappo, slip on), "
        "gambale, suola, punta..."))
    stile: list[str] = Field(description="Fino a 4 tag di stile, es. sportivo, elegante, casual, streetwear, outdoor.")
    stagione: list[str] = Field(description="Stagioni adatte se evidenti dall'aspetto (es. inverno per un piumino), altrimenti vuota.")
    destinazione_tipica: Literal["donna", "uomo", "neutro"] = Field(
        default="neutro",
        description="Solo in base al TIPO di capo, mai alla persona che lo indossa: 'donna' per capi quasi sempre "
                    "femminili (abito, gonna, tacchi alti, reggiseno), 'uomo' per capi quasi sempre maschili "
                    "(cravatta, boxer), altrimenti 'neutro'.")
    # Obbligatoria: ogni colore ha sempre la sua tonalita' (anche i multicolore: quella d'insieme).
    sfumatura: Literal["chiaro", "medio", "scuro"] = Field(
        description="Quanto e' chiaro o scuro il colore principale dell'articolo (es. azzurro -> chiaro, "
                    "blu navy -> scuro, rosso bordeaux -> scuro, grigio antracite -> scuro, grigio perla -> chiaro).")
    confidenza_sfumatura: int = Field(default=0, ge=0, le=100)
    nome_sfumatura: str = Field(
        default="",
        description="Nome preciso della sfumatura del colore principale come la chiamerebbe un negozio "
                    "(es. 'bordeaux', 'rosso fuoco', 'cammello', 'testa di moro', 'blu navy', 'azzurro'), "
                    "oppure '' se il colore e' quello base senza una sfumatura riconoscibile o non sei sicuro.")
    sinonimi_colore: list[str] = Field(
        default_factory=list,
        description="Altri nomi con cui le persone chiamano proprio QUESTA sfumatura (massimo 5), coerenti con "
                    "il colore reale dell'articolo: per un rosso scuro violaceo 'vinaccia, borgogna'; per un rosso "
                    "acceso 'rosso ciliegia, rosso fuoco' (mai 'bordeaux'). Vuota se non sei sicuro.")
    confidenza_nome_sfumatura: int = Field(default=0, ge=0, le=100)
    descrizione_visiva: str = Field(description="Una o due frasi che descrivono l'articolo come appare nella foto, senza genere.")
    confidenza_generale: int = Field(ge=0, le=100, description="Sicurezza complessiva della lettura della foto.")


PROMPT = f"""
Analizza la foto di un singolo prodotto moda ed estrai TUTTI i tag visivi utili per
trovarlo con una ricerca, rispettando lo schema JSON. Valori in italiano.

Regole rigorose:
- Prima di tutto l'inquadratura: confronta la foto con il prodotto indicato dal negozio.
  Se si vede solo una piccola parte (una ruota, una suola, una cerniera, il tessuto da vicino),
  la confezione, oppure un altro prodotto, NON e' il prodotto intero: indicalo, perche' in quel
  caso la foto non verra' usata per la ricerca. Una foto solo tagliata ai bordi, in cui il
  prodotto si riconosce e se ne vede la maggior parte (es. una scarpa senza il tallone), e'
  'prodotto_intero'. Stima sempre in parte_visibile quanta parte del prodotto si vede.
- Descrivi solo cio' che si vede chiaramente nella foto. Niente informazioni inventate.
- Non indicare taglia, prezzo, genere, eta', marca non leggibile o nome del modello,
  nemmeno nella descrizione (niente "da uomo", "da donna", "per bambini").
- destinazione_tipica: guarda solo il tipo di capo, mai la persona che lo indossa; in
  dubbio 'neutro'. Felpe, jeans, sneakers, ciabatte, zaini e giacche sono 'neutro'.
- Colori (principale, secondari, della fantasia e dei dettagli): usa solo {", ".join(PALETTE)}.
- Sottocategoria: usa solo {", ".join(SUBCATEGORIES)} oppure 'sconosciuto'.
- Fantasia: usa solo {", ".join(PATTERNS)}.
- Materiale apparente: usa solo {", ".join(MATERIALS)} oppure 'sconosciuto'; confidenza 'alta'
  solo se l'aspetto non lascia dubbi (es. denim, camoscio, pelle liscia, maglia di lana).
- Il colore principale e' quello che copre la parte maggiore dell'articolo, non dello sfondo.
- Colori secondari: solo colori che coprono una parte ben visibile dell'articolo, almeno
  il {MIN_SECONDARY_SHARE}% circa della superficie visibile (es. suola, maniche, colletto, righe, inserti
  grandi, una stampa estesa), ciascuno con la quota stimata. NON sono colori secondari:
  minuterie metalliche (fibbie, zip, bottoni, borchie, rivetti, occhielli), loghi piccoli,
  cuciture, etichette, lacci sottili, singoli elementi piccoli di una stampa. Questi vanno solo
  nei dettagli, con il loro colore.
- sfumatura: quanto e' chiaro o scuro il colore principale dell'articolo (non lo sfondo, non la
  luce della foto). Scegli SEMPRE 'chiaro', 'medio' o 'scuro' ('medio' per tonalita' intermedie),
  anche se hai qualche dubbio: in quel caso abbassa confidenza_sfumatura. Anche per gli articoli
  multicolore: la tonalita' d'insieme. Confidenza alta solo se non ci sono dubbi.
- Colore ad albero: colore_principale e' il colore fondamentale della palette (rosso, marrone...),
  sfumatura e' la tonalita' (chiaro, medio, scuro), nome_sfumatura e sinonimi_colore sono i nomi
  precisi di QUELLA colorazione (bordeaux, cammello, blu navy...). I nomi devono descrivere davvero
  il colore che si vede: un rosso acceso non e' mai 'bordeaux', un marrone chiaro non e' mai
  'testa di moro', un blu medio non e' 'navy'. Solo nomi di colore (niente materiali, niente
  'scuro'/'chiaro' da soli, niente il solo nome del colore base). In dubbio lascia vuoto e
  confidenza bassa. Niente nomi per articoli multicolore.
- Colore secondo il negozio (se indicato tra parentesi quadre sotto): e' un indizio da verificare
  con la foto, solo per il nome e la tonalita'. colore_principale e i colori secondari li decidi SOLO
  guardando la foto, come se il negozio non avesse scritto niente: i negozi a volte sbagliano colore.
  Se la foto conferma il colore del negozio, usa il suo nome e la sua tonalita' (negozio "bordeaux" e
  foto rosso scuro: nome_sfumatura 'bordeaux', sfumatura 'scuro'). Se la foto mostra chiaramente un
  altro colore o un'altra tonalita', vale la foto: non copiare il negozio.
- I dettagli devono avere tipo, colore e posizione (es. stella nera sul petto, logo bianco sulla manica).
- Se la foto non e' chiara usa 'sconosciuto', liste vuote e confidenze basse.
""".strip()


class ColorReview(BaseModel):
    """Seconda opinione sul colore quando feed e foto sono in netto contrasto."""

    decisione: Literal["usa_foto", "entrambi", "mantieni_feed", "non_conclusivo"]
    colore_foto: PaletteColor = Field(description="Colore principale dell'articolo nella foto, uno della palette.")
    confidenza: int = Field(ge=0, le=100)
    motivazione_breve: str = Field(description="Una frase, basata solo sulla foto e sui colori confrontati.")


REVIEW_PROMPT = f"""
Sei un revisore indipendente dei dati di un negozio di moda. Il negozio dichiara un
colore per l'articolo, ma una prima analisi della foto ha visto un colore diverso.
Guarda la foto e decidi, senza inventare nulla:
- "usa_foto": il colore del negozio non c'e' sull'articolo, nemmeno come sfumatura vicina, e
  la foto mostra chiaramente un altro colore principale (il negozio ha sbagliato);
- "entrambi": il caso e' ambiguo oppure entrambi i colori sono ben presenti. E' ambiguo ogni
  colore a meta' tra i due: bordeaux, borgogna, mogano o cuoio rossiccio (tra rosso e marrone),
  navy (tra blu e nero), tortora o taupe (tra grigio e marrone), cammello (tra beige e marrone),
  khaki o oliva (tra verde e beige), antracite (tra grigio e nero), colori "tonal", tessuti
  cangianti, articoli bicolori. Se il nome del colore scritto dal negozio (tra parentesi) e'
  una di queste sfumature e la foto la mostra, la risposta e' "entrambi";
- "mantieni_feed": guardando meglio, il colore del negozio e' corretto;
- "non_conclusivo": la foto non e' affidabile (sfondo o luce che falsano i colori, foto
  di un'altra variante, articolo poco visibile).
Valuta solo il colore dell'articolo, non dello sfondo, della modella o degli accessori.
colore_foto: usa solo {", ".join(PALETTE)}.
""".strip()


class ColorCheck(BaseModel):
    """Seconda lettura indipendente del colore principale (per i campi vuoti)."""

    colore_principale: PaletteColor = Field(description="Colore che copre la parte maggiore dell'articolo, uno della palette.")
    confidenza: int = Field(ge=0, le=100)
    sfumatura: Literal["chiaro", "medio", "scuro"] = Field(description="Quanto e' chiaro o scuro quel colore.")
    confidenza_sfumatura: int = Field(default=0, ge=0, le=100)


COLOR_CHECK_PROMPT = f"""
Guarda la foto di un singolo prodotto moda e indica solo il colore che copre la parte
maggiore dell'articolo (non dello sfondo, della modella o degli accessori).
Usa solo: {", ".join(PALETTE)}. Se la luce, lo sfondo o il colore stesso rendono il
giudizio incerto, abbassa la confidenza.
Indica anche la sfumatura di quel colore: 'chiaro', 'medio' (tonalita' intermedia) o 'scuro'
(non lo sfondo, non la luce della foto), sempre, anche se hai dubbi (allora abbassa la confidenza)
e anche per gli articoli multicolore (la tonalita' d'insieme). Confidenza della sfumatura alta solo
se non ci sono dubbi.
""".strip()


def check_main_color(client: genai.Client, image_bytes: bytes, mime_type: str) -> ColorCheck:
    response = client.models.generate_content(
        model=VISION_MODEL,
        contents=[COLOR_CHECK_PROMPT, types.Part.from_bytes(data=image_bytes, mime_type=mime_type)],
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=ColorCheck,
                                           temperature=0),
    )
    if response.parsed is None:
        raise RuntimeError("Gemini non ha restituito la seconda lettura del colore.")
    return ColorCheck.model_validate(response.parsed)


def review_color(client: genai.Client, image_bytes: bytes, mime_type: str, feed_color: str,
                 profile: dict[str, Any]) -> ColorReview:
    context = {"colore_negozio": feed_color, "colore_prima_analisi": profile.get("colore_principale"),
               "colori_secondari_prima_analisi": profile.get("colori_secondari", [])}
    response = client.models.generate_content(
        model=REVIEW_MODEL,
        contents=[REVIEW_PROMPT + "\n\nDati da confrontare:\n" + json.dumps(context, ensure_ascii=False),
                  types.Part.from_bytes(data=image_bytes, mime_type=mime_type)],
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=ColorReview,
                                           temperature=0),
    )
    if response.parsed is None:
        raise RuntimeError("Gemini non ha restituito la revisione del colore.")
    return ColorReview.model_validate(response.parsed)


def photo_prompt(context: str = "", tree: list[dict[str, Any]] | None = None) -> str:
    """Istruzioni per la foto con l'albero dei colori del database: Gemini dice se il colore e' una
    sfumatura dell'albero, una sfumatura nuova (sotto il suo colore madre) o il colore base."""
    tree_text = prompt_tree_text(tree if tree is not None else current_color_tree())
    colors = f"""

Albero dei colori del database (colore madre: sfumature, con la tonalita' tipica e i sinonimi):
{tree_text}
- colore_principale e' sempre il colore madre. Se la colorazione corrisponde bene a una sfumatura
  dell'albero di quel colore, nome_sfumatura e' il suo nome esatto; se e' una sfumatura precisa che
  l'albero non ha, scrivi il nome che le darebbe un negozio (va sotto colore_principale); se e' il
  colore madre senza una sfumatura riconoscibile, nome_sfumatura resta ''. Mai una sfumatura che
  nell'albero appartiene a un altro colore madre. La tonalita' (sfumatura) la decide la foto."""
    return PROMPT + colors + (f"\n\nProdotto secondo il negozio: {context}" if context else "")


def analyze_product_image(client: genai.Client, image_bytes: bytes, mime_type: str, context: str = "") -> VisualProfile:
    prompt = photo_prompt(context)
    response = client.models.generate_content(
        model=VISION_MODEL,
        contents=[prompt, types.Part.from_bytes(data=image_bytes, mime_type=mime_type)],
        config=types.GenerateContentConfig(
            response_mime_type="application/json", response_schema=VisualProfile, temperature=0,
        ),
    )
    if response.parsed is None:
        raise RuntimeError("Gemini non ha restituito tag visivi strutturati.")
    return VisualProfile.model_validate(response.parsed)


# --- Schema -----------------------------------------------------------------------

def ensure_visual_schema(conn) -> None:
    """Tabelle delle immagini (una riga per foto) e collegamento con le offerte."""
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_image_ai_assets (
            id BIGSERIAL PRIMARY KEY,
            image_sha256 TEXT NOT NULL UNIQUE,
            image_link TEXT NOT NULL,
            embedding_model TEXT,
            embedding_dimensions INTEGER,
            embedding_json JSONB,
            vision_model TEXT,
            visual_primary_color TEXT,
            visual_material TEXT,
            visual_material_confidence TEXT,
            visual_confidence INTEGER,
            visual_tags_json JSONB,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for column, kind in (
        ("embedding", f"vector({DIMENSIONS})"),
        ("visual_tags_version", "TEXT"),
        ("visual_subcategory", "TEXT"),
        ("visual_pattern", "TEXT"),
        ("visual_description", "TEXT"),
        # Da dove viene la foto letta: originale, ridotta (originale troppo pesante) o miniatura.
        ("photo_source", "TEXT"),
    ):
        conn.execute(f"ALTER TABLE catalog_image_ai_assets ADD COLUMN IF NOT EXISTS {column} {kind}")
    # Vettori salvati dalle versioni precedenti come testo JSON: si spostano nella colonna vettoriale.
    conn.execute(f"""
        UPDATE catalog_image_ai_assets
        SET embedding = CAST(embedding_json::text AS vector({DIMENSIONS})), embedding_json = NULL
        WHERE embedding IS NULL AND embedding_json IS NOT NULL
          AND jsonb_array_length(embedding_json) = {DIMENSIONS}
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS catalog_image_ai_assets_embedding_idx
        ON catalog_image_ai_assets USING hnsw (embedding vector_cosine_ops)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS offer_visual_enrichments (
            offer_id BIGINT PRIMARY KEY REFERENCES merchant_offers(id) ON DELETE CASCADE,
            asset_id BIGINT NOT NULL REFERENCES catalog_image_ai_assets(id) ON DELETE CASCADE,
            source_color TEXT,
            effective_color TEXT,
            color_conflict BOOLEAN NOT NULL DEFAULT FALSE,
            color_resolution TEXT NOT NULL,
            color_review_model TEXT,
            color_review_json JSONB,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Campi del catalogo completati dalla foto, con il valore usato.
    conn.execute("ALTER TABLE offer_visual_enrichments ADD COLUMN IF NOT EXISTS filled_fields JSONB")
    conn.execute("CREATE INDEX IF NOT EXISTS offer_visual_enrichments_asset_idx ON offer_visual_enrichments(asset_id)")
    # Come il resto del catalogo: niente accesso dalle API pubbliche di Supabase.
    api_roles = [row[0] for row in conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall()]
    ensure_text_schema(conn)
    for table in ("catalog_image_ai_assets", "offer_visual_enrichments", "catalog_text_ai_assets", "offer_text_embeddings"):
        conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        for role in ["PUBLIC", *api_roles]:
            conn.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")
    create_enriched_view(conn)


def create_enriched_view(conn) -> None:
    """Vista di catalog_search con i dati visivi (ricreata quando cambia catalog_search)."""
    # La vista unisce anche i vettori del testo: le loro tabelle devono esistere anche
    # nei database creati prima che ci fossero (la vista si ricrea da ensure_normalized_schema).
    ensure_text_schema(conn)
    api_roles = [row[0] for row in conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall()]
    conn.execute(f"DROP VIEW IF EXISTS {own_object(conn, 'catalog_search_enriched')}")
    conn.execute("""
        CREATE VIEW catalog_search_enriched WITH (security_invoker = true) AS
        SELECT
            search.*,
            enrichments.effective_color,
            enrichments.color_conflict,
            enrichments.color_resolution,
            enrichments.filled_fields,
            assets.embedding_model,
            assets.embedding_dimensions,
            assets.embedding,
            assets.vision_model,
            assets.visual_primary_color,
            assets.visual_material,
            assets.visual_material_confidence,
            assets.visual_confidence,
            assets.visual_subcategory,
            assets.visual_pattern,
            assets.visual_description,
            assets.visual_tags_json,
            texts.embedding_model AS text_embedding_model,
            texts.embedding_dimensions AS text_embedding_dimensions,
            texts.embedding AS text_embedding
        FROM catalog_search AS search
        LEFT JOIN offer_visual_enrichments AS enrichments ON enrichments.offer_id = search.id
        LEFT JOIN catalog_image_ai_assets AS assets ON assets.id = enrichments.asset_id
        LEFT JOIN offer_text_embeddings AS text_links ON text_links.offer_id = search.id
        LEFT JOIN catalog_text_ai_assets AS texts ON texts.id = text_links.asset_id
    """)
    for role in ["PUBLIC", *api_roles]:
        conn.execute(f"REVOKE ALL ON TABLE catalog_search_enriched FROM {role}")


# --- Completamento dei campi vuoti ----------------------------------------------------

def _palette_color(value: Any) -> str | None:
    """Colore della foto nel vocabolario del catalogo (oro -> giallo, argento -> grigio)."""
    text = str(value or "").strip().lower()
    if not text or text == "sconosciuto":
        return None
    return _known_canonical_value(text, _COLOR_RULES)


# Fantasie senza colori propri: con queste i colori della fantasia non contano.
SOLID_PATTERNS = ("tinta unita", "sconosciuto")


def pattern_colors(profile: dict[str, Any]) -> list[str]:
    """Colori della fantasia (stampa, logo grande, righe, quadri...) diversi dal principale.

    Una stampa o un logo grande si vedono anche quando coprono meno del 15% del capo (un
    logo nero sul petto di una maglietta panna): i loro colori contano come secondari.
    Gli elementi piccoli (fibbie, zip, loghi piccoli, cuciture) stanno nei dettagli e non
    sono mai colori della fantasia."""
    if str(profile.get("fantasia") or "").strip().lower() in SOLID_PATTERNS:
        return []
    main = _palette_color(profile.get("colore_principale"))
    colors = [_palette_color(c) for c in profile.get("colori_fantasia") or []]
    return [c for c in dict.fromkeys(colors) if c and c != main and c not in ("multicolore", "sconosciuto")]


def visible_colors(profile: dict[str, Any]) -> list[str]:
    """Colore principale e secondari della foto (con i colori della fantasia), nel vocabolario del catalogo."""
    colors = [_palette_color(profile.get("colore_principale"))]
    for secondary in profile.get("colori_secondari") or []:
        # Tag di versioni precedenti (solo il nome del colore) non hanno la quota: non contano.
        if isinstance(secondary, dict) and int(secondary.get("quota") or 0) >= MIN_SECONDARY_SHARE:
            colors.append(_palette_color(secondary.get("colore")))
    colors.extend(pattern_colors(profile))
    return [color for color in dict.fromkeys(colors) if color]


# Due colori della foto sono "alla pari" (entrambi principali) se le loro quote
# differiscono al massimo di questi punti: Gemini stima a occhio, 50/50 e 48/45 sono pari.
CO_PRINCIPAL_GAP = 5


def color_roles(search_colors: list[str], feed_colors: list[str] | None, profile: dict[str, Any] | None,
                photo_reliable: bool = True) -> tuple[list[str], list[str]]:
    """Colori principali e secondari di un'offerta.

    - Principali: i colori di ricerca gia' decisi (il negozio prima, la foto conferma o
      corregge), piu' quelli che il negozio dichiara insieme ("Bianco/Nero"), piu' un
      colore della foto che copre quanto il principale (quote entro CO_PRINCIPAL_GAP).
      La quota del principale e' il resto dei secondari: un secondario al 30% lascia il 70%.
    - Secondari: gli altri colori della foto da almeno il 15% (MIN_SECONDARY_SHARE) e i colori di
      una stampa o di una fantasia (pattern_colors, anche sotto il 15%), mai uguali a un
      principale. Zip, loghi piccoli e cuciture non sono colori: stanno nei dettagli.
    Le aggiunte dalla foto valgono solo se la foto conferma il colore principale.
    """
    principal = list(dict.fromkeys([*(search_colors or []), *(feed_colors or [])]))
    if not profile or not photo_reliable:
        return principal, []
    main = _palette_color(profile.get("colore_principale"))
    shares: dict[str, int] = {}
    others = 0  # quote di tutti gli altri colori, anche sotto il 15%: il principale e' il resto
    for item in profile.get("colori_secondari") or []:
        if not isinstance(item, dict):
            continue  # tag di versioni precedenti, senza quota
        color, share = _palette_color(item.get("colore")), int(item.get("quota") or 0)
        if color and color != main:
            others += share
            if share >= MIN_SECONDARY_SHARE:
                shares[color] = max(shares.get(color, 0), share)
    # I colori della fantasia sono secondari, mai principali alla pari (la quota non c'e').
    secondary = list(dict.fromkeys([*shares, *pattern_colors(profile)]))
    if not main or main not in principal or "multicolore" in principal:
        # La foto non conferma il colore principale (o e' multicolore): niente aggiunte.
        return principal, [c for c in secondary if c not in principal] if main in principal else []
    main_share = max(0, 100 - others)
    for color, share in shares.items():
        if share >= main_share - CO_PRINCIPAL_GAP and color not in principal:
            principal.append(color)
    return principal, [c for c in secondary if c not in principal]


def is_strong_conflict(feed_color: str | None, profile: dict[str, Any]) -> bool:
    """Contrasto netto: il colore del negozio non compare per niente nella foto,
    la foto e' chiara e nessuno dei due e' multicolore."""
    main = _palette_color(profile.get("colore_principale"))
    if not feed_color or not main or "multicolore" in (feed_color, main):
        return False
    if int(profile.get("confidenza_generale") or 0) < MIN_CONFLICT_CONFIDENCE:
        return False
    return feed_color not in visible_colors(profile)


SHADES = ("chiaro", "medio", "scuro")


# Colori vicini o lontani, secondo la sfumatura. Ogni colore del catalogo ha un valore
# indicativo (sRGB) per chiaro, medio e scuro; la distanza percepita tra due colori e' la
# differenza nello spazio Lab (Delta E 1976: ~0 uguali, >70 opposti). Cosi' rosa antico e
# marrone chiaro sono vicini, fucsia e marrone scuro no; nero e grigio scuro vicini, nero
# e grigio chiaro no. Due fonti in disaccordo su colori vicini restano entrambe trovabili
# (una in fondo); su colori lontani no: tenerli entrambi darebbe risultati che non c'entrano.
_SHADE_RGB: dict[str, dict[str, tuple[int, int, int]]] = {
    "nero": {"chiaro": (35, 35, 35), "medio": (22, 22, 22), "scuro": (12, 12, 12)},
    "bianco": {"chiaro": (250, 250, 250), "medio": (240, 240, 235), "scuro": (225, 225, 215)},
    "grigio": {"chiaro": (200, 200, 200), "medio": (128, 128, 128), "scuro": (65, 65, 65)},
    "blu": {"chiaro": (150, 190, 230), "medio": (40, 80, 180), "scuro": (25, 35, 75)},
    "rosso": {"chiaro": (235, 110, 110), "medio": (200, 30, 40), "scuro": (110, 20, 35)},
    "verde": {"chiaro": (165, 195, 150), "medio": (60, 140, 70), "scuro": (40, 70, 40)},
    "giallo": {"chiaro": (250, 240, 150), "medio": (240, 200, 40), "scuro": (190, 150, 30)},
    "rosa": {"chiaro": (245, 200, 210), "medio": (210, 150, 160), "scuro": (200, 60, 120)},
    "viola": {"chiaro": (200, 170, 220), "medio": (130, 70, 170), "scuro": (70, 30, 90)},
    "arancione": {"chiaro": (250, 190, 130), "medio": (240, 130, 40), "scuro": (190, 90, 20)},
    "marrone": {"chiaro": (180, 140, 110), "medio": (130, 85, 55), "scuro": (75, 45, 30)},
    "beige": {"chiaro": (240, 230, 210), "medio": (215, 195, 160), "scuro": (175, 150, 115)},
}
# Oltre questa distanza i colori sono "lontani" (tarata sugli esempi qui sopra:
# rosa medio/marrone chiaro 23, nero/blu scuro 26, rosa medio/marrone scuro 49).
MAX_CLOSE_COLOR_DISTANCE = 32.0


def _lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    def linear(channel: int) -> float:
        value = channel / 255
        return ((value + 0.055) / 1.055) ** 2.4 if value > 0.04045 else value / 12.92

    r, g, b = (linear(channel) for channel in rgb)
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = r * 0.2126 + g * 0.7152 + b * 0.0722
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


_SHADE_LAB = {color: {shade: _lab(rgb) for shade, rgb in shades.items()} for color, shades in _SHADE_RGB.items()}


# Tolleranza: "medio" e' la sfumatura vaga, a meta' strada; puo' essere un chiaro o uno
# scuro letto male. "Chiaro" e "scuro" sono letture nette (un fucsia non diventa un rosa
# medio, un grigio chiaro non diventa un grigio scuro) e restano come sono.
_NEAR_SHADES = {"chiaro": ["chiaro"], "medio": list(SHADES), "scuro": ["scuro"]}


def _shade_options(shade: str | None, tolerant: bool) -> list[str]:
    if shade not in SHADES:
        return list(SHADES)
    return _NEAR_SHADES[shade] if tolerant else [shade]


def color_distance(first: str, second: str, first_shade: str | None = None,
                   second_shade: str | None = None, shade_tolerance: bool = False) -> float | None:
    """Distanza percepita tra due colori del catalogo (None se uno non ha un valore, es.
    multicolore). Una sfumatura non nota vale come "qualsiasi": conta la piu' vicina.
    Con ``shade_tolerance`` una sfumatura "medio" puo' essere anche chiara o scura."""
    if first not in _SHADE_LAB or second not in _SHADE_LAB:
        return None
    first_options = _shade_options(first_shade, shade_tolerance)
    second_options = _shade_options(second_shade, shade_tolerance)
    return min(math.dist(_SHADE_LAB[first][a], _SHADE_LAB[second][b])
               for a in first_options for b in second_options)


# Colori chiari o scuri qualunque sfumatura abbiano (luminosita' Lab di tutte le
# sfumature sopra o sotto questi valori): il bianco e' sempre chiaro, il nero sempre scuro.
_ALWAYS_LIGHT_L = 85.0
_ALWAYS_DARK_L = 25.0


def color_tone(color: str | None, shade: str | None) -> str | None:
    """Chiaro o scuro: la sfumatura letta (dal negozio o dalla foto) se c'e'; altrimenti
    il tono che il colore ha sempre (bianco chiaro, nero scuro). None se non si sa o e'
    medio."""
    if shade in ("chiaro", "scuro"):
        return shade
    if shade is None and color in _SHADE_LAB:
        lightness = [lab[0] for lab in _SHADE_LAB[color].values()]
        if min(lightness) >= _ALWAYS_LIGHT_L:
            return "chiaro"
        if max(lightness) <= _ALWAYS_DARK_L:
            return "scuro"
    return None


def colors_compatible(first: str | None, second: str | None, first_shade: str | None = None,
                      second_shade: str | None = None, shade_tolerance: bool = False) -> bool:
    """Due colori del catalogo possono descrivere lo stesso articolo? (uguali o vicini,
    tenendo conto della sfumatura quando e' nota). Un colore chiaro e uno scuro sono
    sempre lontani (negozio bianco, foto beige scuro), anche se le tinte si somigliano."""
    if not first or not second or first == second:
        return True
    if first in _SHADE_LAB and second in _SHADE_LAB and \
            {color_tone(first, first_shade), color_tone(second, second_shade)} == {"chiaro", "scuro"}:
        return False
    distance = color_distance(first, second, first_shade, second_shade, shade_tolerance)
    return distance is None or distance <= MAX_CLOSE_COLOR_DISTANCE


def all_compatible(colors: list[str], shades: dict[str, str | None] | None = None,
                   shade_tolerance: bool = False) -> bool:
    shades = shades or {}
    return all(colors_compatible(a, b, shades.get(a), shades.get(b), shade_tolerance)
               for i, a in enumerate(colors) for b in colors[i + 1:])


# Due letture indipendenti che danno la stessa sfumatura valgono piu' di una sola:
# basta che ciascuna sia sicura almeno a questo livello.
MIN_AGREED_SHADE_CONFIDENCE = 85


def photo_shade(profile: dict[str, Any], min_confidence: int = MIN_COLOR_CONFIDENCE) -> str | None:
    """Sfumatura del colore principale della foto, solo se letta con sicurezza."""
    shade = profile.get("sfumatura")
    if shade in SHADES and int(profile.get("confidenza_sfumatura") or 0) >= min_confidence:
        return shade
    return None


def agreed_shade(profile: dict[str, Any]) -> str | None:
    """Sfumatura su cui le due letture della foto concordano, entrambe sicure (>= 85).

    Quanto e' chiaro o scuro un articolo non dipende da quale colore sia: due letture
    possono non essere d'accordo sul colore (marrone o viola) ma sulla sfumatura si'
    (medio). In quel caso il prodotto resta trovabile con le ricerche per tonalita'.
    """
    first = photo_shade(profile, MIN_AGREED_SHADE_CONFIDENCE)
    second = photo_shade(profile.get("verifica_colore") or {}, MIN_AGREED_SHADE_CONFIDENCE)
    return first if first and first == second else None


def decide_search_colors(feed_color: str | None, filled_color: str | None, profile: dict[str, Any],
                         review: dict[str, Any] | None, feed_shade: str | None = None) -> tuple[list[str], str]:
    """Colori che valgono nei filtri SQL e motivo della scelta.

    Il colore del negozio resta sempre salvato nella sua colonna: qui si decide
    solo quale colore (o quali) usare per la ricerca. ``feed_shade`` e' la sfumatura
    scritta dal negozio ("navy" -> scuro): serve a capire se i colori sono vicini.
    """
    visible = visible_colors(profile)
    if filled_color:
        return [filled_color], "visione_per_campo_feed_vuoto"
    if not feed_color:
        return [], "non_specificato"
    if feed_color == "multicolore" or _palette_color(profile.get("colore_principale")) == "multicolore":
        # Multicolore: nessuna correzione, valgono tutti i colori visibili.
        return list(dict.fromkeys([feed_color, *visible])), "multicolore"
    if not is_strong_conflict(feed_color, profile) and not is_far_secondary_conflict(feed_color, profile, feed_shade):
        return [feed_color], "feed_conservato"
    main = _palette_color(profile.get("colore_principale"))
    if not colors_compatible(feed_color, main, feed_shade, photo_shade(profile)):
        # Colori lontani: non possono valere entrambi come principali. Il negozio vince,
        # salvo che le due letture di Gemini concordino sul colore della foto con
        # confidenza alta e quel colore sia il piu' presente: con colori opposti ha
        # sbagliato il negozio. Il suo colore non e' piu' principale: resta tra i
        # secondari se la foto lo mostra (color_roles), altrimenti non vale piu'.
        if review_confirms_photo(review, profile):
            return [main], "foto_corregge_feed_lontano"
        return [feed_color], "conflitto_colori_lontani"
    # Colori vicini (negozio grigio, foto marrone chiaro): anche qui due letture di Gemini
    # uguali e sicure valgono piu' del negozio (la seconda dice "usa_foto": il colore del
    # negozio non c'e'). Se la seconda lettura dice "entrambi" o non e' sicura vince il
    # negozio, e il colore della foto resta trovabile ma in fondo ai risultati (tra i
    # "contestati"): chi cerca marrone vede prima i marroni dichiarati dai negozi.
    if review_confirms_photo(review, profile):
        return [main], "foto_corregge_feed_vicino"
    if main and main != feed_color:
        return [feed_color, main], "feed_con_colore_vicino"
    return [feed_color], "feed_conservato"


def review_confirms_photo(review: dict[str, Any] | None, profile: dict[str, Any]) -> bool:
    """La seconda lettura conferma il colore della foto: "usa_foto", stesso colore della prima
    lettura, entrambe sicure (MIN_FAR_REVIEW_CONFIDENCE) e quel colore e' il piu' presente."""
    main = _palette_color(profile.get("colore_principale"))
    return bool(review and review.get("decisione") == "usa_foto" and main and main != "multicolore"
                and _palette_color(review.get("colore_foto")) == main
                and int(review.get("confidenza") or 0) >= MIN_FAR_REVIEW_CONFIDENCE
                and int(profile.get("confidenza_generale") or 0) >= MIN_FAR_REVIEW_CONFIDENCE
                and is_largest_color(profile))



def photo_is_usable(profile: dict[str, Any]) -> bool:
    """La foto mostra il prodotto intero? Altrimenti (un dettaglio, la confezione, un altro
    prodotto) non si usa per la ricerca: niente vettore, niente tag, valgono solo i dati
    del negozio."""
    framing = profile.get("inquadratura", "prodotto_intero")
    if framing in ("confezione", "non_pertinente"):
        return False
    # Anche se Gemini la chiama "dettaglio", una foto con la maggior parte del prodotto
    # visibile (tagliata ai bordi) si usa; una piccola parte no.
    return int(profile.get("parte_visibile", 100) or 0) >= MIN_VISIBLE_SHARE


MAX_COLOR_NAMES = 6


def visual_color_names(profile: dict[str, Any], search_colors: list[str]) -> list[str]:
    """Nome della sfumatura e sinonimi letti da Gemini nella foto ("bordeaux", "vinaccia").

    Si salvano solo se la lettura e' molto sicura e riguarda il colore con cui il prodotto si
    cerca (come la sfumatura): il nome "bordeaux" di un prodotto che si cerca come nero non
    serve. Minuscoli, senza doppioni, senza il solo nome del colore base, al massimo
    MAX_COLOR_NAMES. Mai per i multicolore.
    """
    color = _palette_color(profile.get("colore_principale"))
    if not color or color == "multicolore":
        return []
    if int(profile.get("confidenza_nome_sfumatura") or 0) < MIN_COLOR_CONFIDENCE:
        return []
    if int(profile.get("confidenza_generale") or 0) < MIN_COLOR_CONFIDENCE:
        return []
    if search_colors and color not in search_colors:
        return []
    # Un nome che nell'albero appartiene a un altro colore madre ("navy" per un verde) non vale.
    other_parent = {
        term: row["parent"] for row in current_color_tree() if row.get("parent") and row["parent"] != color
        for term in [row["key"], *row.get("terms", [])]
    }
    names: list[str] = []
    for raw in [profile.get("nome_sfumatura") or "", *(profile.get("sinonimi_colore") or [])]:
        name = " ".join(str(raw).strip().lower().split())
        if not name or name in names or name == color or name in SHADES or len(name) > 40:
            continue
        if name in other_parent:
            continue
        names.append(name)
    return names[:MAX_COLOR_NAMES]


# Confidenza della tonalita' letta da Gemini: alta (>= 90, anche la lettura generale), buona
# (>= 75), media (sotto). Si salva sempre, con la sua confidenza: il sito mostra prima le sicure.
MIN_GOOD_SHADE_CONFIDENCE = 75


def shade_level(profile: dict[str, Any]) -> str:
    """Quanto e' sicura la tonalita' letta: 'alta', 'buona' o 'media'."""
    shade_conf = int(profile.get("confidenza_sfumatura") or 0)
    general = int(profile.get("confidenza_generale") or 0)
    if shade_conf >= MIN_COLOR_CONFIDENCE and general >= MIN_COLOR_CONFIDENCE:
        return "alta"
    if shade_conf >= MIN_GOOD_SHADE_CONFIDENCE and general >= MIN_GOOD_SHADE_CONFIDENCE:
        return "buona"
    return "media"


def visual_shade(profile: dict[str, Any], search_colors: list[str]) -> tuple[str | None, str | None]:
    """Tonalita' (chiaro, medio, scuro) del colore con cui il prodotto si cerca, e la sua confidenza.

    Si salva sempre, anche poco sicura (con confidenza 'media'), ma solo se riguarda davvero quel
    colore: il colore principale della foto deve essere tra i colori di ricerca (o, se il prodotto non
    ha un colore confermato, e' quello probabile). Se il negozio ha vinto su un colore lontano della
    foto, la tonalita' della foto non vale. Per i multicolore e' la tonalita' d'insieme.
    """
    shade = profile.get("sfumatura")
    color = _palette_color(profile.get("colore_principale"))
    if shade not in SHADES or not color:
        return None, None
    if search_colors and color not in search_colors:
        return None, None
    return shade, shade_level(profile)


def uncertain_photo_shade(profile: dict[str, Any]) -> tuple[str | None, str | None]:
    """Colore della foto non affidabile (letture discordanti): la tonalita' su cui le due letture
    concordano e' sicura; altrimenti quella della prima lettura, solo probabile."""
    agreed = agreed_shade(profile)
    if agreed:
        return agreed, "alta"
    shade = profile.get("sfumatura")
    if shade in SHADES:
        return shade, "media"
    return None, None


def visual_values(profile: dict[str, Any]) -> dict[str, str]:
    """Valori che la foto puo' fornire con sicurezza, secondo regole uguali per tutti.

    - colore: colore principale con confidenza generale >= 90 E confermato da una
      seconda lettura indipendente della foto (verifica_colore), anch'essa >= 90;
    - materiale: solo materiali riconoscibili dall'aspetto (PHOTO_RELIABLE_MATERIALS)
      e con confidenza 'alta';
    - sottocategoria: con confidenza >= 85.
    Genere, eta', taglia, marca e prezzo non si deducono mai da una foto.
    """
    values: dict[str, str] = {}
    confidence = int(profile.get("confidenza_generale") or 0)
    color = _palette_color(profile.get("colore_principale"))
    check = profile.get("verifica_colore") or {}
    confirmed = (_palette_color(check.get("colore_principale")) == color
                 and int(check.get("confidenza") or 0) >= MIN_COLOR_CONFIDENCE)
    # Letture sicure ma diverse tra loro (es. grigio e poi nero): il colore non e' sicuro.
    uncertain = len(profile.get("colori_incerti") or []) > 1
    if color and confidence >= MIN_COLOR_CONFIDENCE and confirmed and not uncertain:
        values["color"] = color
    material = _known_canonical_value(str(profile.get("materiale_visivo") or ""), _MATERIAL_RULES)
    if material in PHOTO_RELIABLE_MATERIALS and profile.get("confidenza_materiale") == "alta":
        values["material"] = material
    subcategory = str(profile.get("sottocategoria") or "").strip().lower()
    if subcategory in SUBCATEGORIES and int(profile.get("confidenza_sottocategoria") or 0) >= MIN_SUBCATEGORY_CONFIDENCE:
        values["sottocategoria"] = subcategory
    return values


def normalize_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Riporta ogni valore nel vocabolario ammesso (es. un colore inventato -> 'sconosciuto')."""
    def color(value: Any) -> str:
        text = str(value or "").strip().lower()
        return text if text in PALETTE else (_palette_color(text) or "sconosciuto")

    result = dict(profile)
    result["colore_principale"] = color(profile.get("colore_principale"))
    result["colori_fantasia"] = [c for c in dict.fromkeys(color(v) for v in profile.get("colori_fantasia") or [])
                                 if c != "sconosciuto"]
    secondary: dict[str, int] = {}
    for item in profile.get("colori_secondari") or []:
        name, share = (item.get("colore"), int(item.get("quota") or 0)) if isinstance(item, dict) else (item, 0)
        name = color(name)
        if name != "sconosciuto":
            secondary[name] = max(share, secondary.get(name, 0))
    result["colori_secondari"] = [{"colore": name, "quota": share} for name, share in secondary.items()]
    result["dettagli"] = [{**detail, "colore": color(detail.get("colore"))}
                          for detail in profile.get("dettagli") or [] if isinstance(detail, dict)]
    if str(profile.get("fantasia") or "").strip().lower() not in PATTERNS:
        result["fantasia"] = "altro" if profile.get("fantasia") else "sconosciuto"
    if str(profile.get("sottocategoria") or "").strip().lower() not in SUBCATEGORIES:
        result["sottocategoria"] = "sconosciuto"
    if profile.get("destinazione_tipica") not in ("donna", "uomo"):
        result["destinazione_tipica"] = "neutro"
    if profile.get("inquadratura") not in FRAMINGS:
        result["inquadratura"] = "prodotto_intero"
    if profile.get("sfumatura") not in SHADES:
        result["sfumatura"] = "non_determinabile"
    result["descrizione_visiva"] = without_gender_words(profile.get("descrizione_visiva"))
    return result


# Dalla foto il genere non si deduce: frasi come "da uomo o donna" nella
# descrizione visiva sarebbero informazioni inventate (e un domani, usate nella
# ricerca, farebbero uscire il capo per un genere che il negozio non indica).
_GENDER_PHRASE = re.compile(
    r"\s*,?\s*\b(?:(?:da|per)\s+)?(?:(?:uomo|donna|bambin[oaie]|ragazz[oaie])(?:\s*(?:o|e|/)\s*(?:uomo|donna|bambin[oaie]|ragazz[oaie]))?"
    r"|unisex|maschile|femminile|maschili|femminili)\b",
    re.IGNORECASE,
)


def without_gender_words(text: Any) -> str:
    cleaned = _GENDER_PHRASE.sub("", str(text or ""))
    return re.sub(r"\s{2,}", " ", cleaned).replace(" ,", ",").replace(" .", ".").strip()


def clear_stale_fills(conn, offer_id: int, previous: dict[str, str], profile: dict[str, Any]) -> None:
    """Toglie i valori messi dalla foto che le regole attuali non permettono piu'.

    Vale solo per i campi che hanno ancora il valore messo dalla foto: un valore
    arrivato nel frattempo dal feed non viene mai toccato.
    """
    allowed = visual_values(profile)
    stale = {name: value for name, value in previous.items() if allowed.get(name) != value}
    if not stale:
        return
    row = conn.execute("""
        SELECT variants.id, variants.product_id, offers.advertiser_id, offers.source_product_id
        FROM merchant_offers AS offers JOIN product_variants AS variants ON variants.id = offers.variant_id
        WHERE offers.id = ?
    """, (offer_id,)).fetchone()
    if row is None:
        return
    variant_id, product_id, advertiser_id, source_product_id = row
    for name, value in stale.items():
        if name == "color":
            # Anche l'etichetta del colore del gruppo di varianti, se l'aveva messa la foto.
            conn.execute("""
                UPDATE product_color_variants SET color_label = NULL
                WHERE id = (SELECT color_variant_id FROM product_variants WHERE id = ?) AND color_label = ?
            """, (variant_id, value))
        if name == "color":
            # Il colore dell'offerta; quello della variante solo se nessun altro negozio lo indica.
            conn.execute("UPDATE merchant_offers SET offer_color = NULL WHERE id = ? AND offer_color = ?", (offer_id, value))
            conn.execute("""
                UPDATE product_variants SET color = NULL WHERE id = ? AND color = ?
                  AND NOT EXISTS (SELECT 1 FROM merchant_offers WHERE variant_id = ? AND offer_color = ?)
            """, (variant_id, value, variant_id, value))
            conn.execute("UPDATE prodotti SET color = NULL WHERE advertiser_id = ? AND source_product_id = ? AND color = ?",
                         (advertiser_id, source_product_id, value))
        elif name == "material":
            conn.execute(f"UPDATE product_variants SET {name} = NULL WHERE id = ? AND {name} = ?", (variant_id, value))
            conn.execute(f"UPDATE prodotti SET {name} = NULL WHERE advertiser_id = ? AND source_product_id = ? AND {name} = ?",
                         (advertiser_id, source_product_id, value))
        elif name == "sottocategoria":
            conn.execute("UPDATE catalog_products SET sottocategoria = NULL WHERE id = ? AND sottocategoria = ?",
                         (product_id, value))
            conn.execute("UPDATE prodotti SET sottocategoria = NULL WHERE advertiser_id = ? AND source_product_id = ? "
                         "AND sottocategoria = ?", (advertiser_id, source_product_id, value))


def photo_color_readings(profile: dict[str, Any], *earlier: Any) -> list[str]:
    """Colori letti con sicurezza (>= 90) dalla foto, adesso e nelle analisi precedenti.

    Se sono piu' di uno, la foto non da' un colore sicuro: il prodotto e' a colore
    incerto (campo colore vuoto, i colori letti valgono solo in fondo ai risultati).
    """
    readings: list[Any] = []
    for value in earlier:
        readings.extend(value if isinstance(value, (list, tuple)) else [value])
    if int(profile.get("confidenza_generale") or 0) >= MIN_COLOR_CONFIDENCE:
        readings.append(profile.get("colore_principale"))
    check = profile.get("verifica_colore") or {}
    if int(check.get("confidenza") or 0) >= MIN_COLOR_CONFIDENCE:
        readings.append(check.get("colore_principale"))
    colors = [_palette_color(value) for value in readings if value]
    return [color for color in dict.fromkeys(colors) if color and color != "multicolore"]


def sync_color_label(conn, variant_id: int) -> None:
    """L'etichetta del colore di un gruppo di varianti non deve contraddire le varianti.

    Se e' vuota, o se nessuna variante del gruppo ha quel colore (resto di una lettura
    precedente della foto), prende il colore della variante. Un'etichetta che
    corrisponde ad almeno una variante resta com'e'.
    """
    conn.execute("""
        UPDATE product_color_variants AS groups SET color_label = variants.color
        FROM product_variants AS variants
        WHERE variants.id = ? AND groups.id = variants.color_variant_id
          AND groups.color_label IS DISTINCT FROM variants.color
          AND (groups.color_label IS NULL OR NOT EXISTS (
              SELECT 1 FROM product_variants AS others
              WHERE others.color_variant_id = groups.id AND others.color = groups.color_label))
    """, (variant_id,))


def fill_empty_fields(conn, offer_id: int, profile: dict[str, Any]) -> dict[str, str]:
    """Scrive i valori della foto SOLO nei campi vuoti del catalogo."""
    row = conn.execute("""
        SELECT variants.id, COALESCE(offers.offer_color, variants.color), variants.material, variants.product_id,
               variants.color_variant_id, products.sottocategoria, products.product_type, offers.advertiser_id,
               offers.source_product_id
        FROM merchant_offers AS offers
        JOIN product_variants AS variants ON variants.id = offers.variant_id
        JOIN catalog_products AS products ON products.id = variants.product_id
        WHERE offers.id = ?
    """, (offer_id,)).fetchone()
    if row is None:
        return {}
    (variant_id, color, material, product_id, color_variant_id, subcategory, product_type,
     advertiser_id, source_product_id) = row
    candidates = visual_values(profile)
    filled: dict[str, str] = {}
    legacy_key = (advertiser_id, source_product_id)
    if not color and "color" in candidates:
        filled["color"] = candidates["color"]
        conn.execute("UPDATE merchant_offers SET offer_color = ? WHERE id = ? AND offer_color IS NULL", (filled["color"], offer_id))
        conn.execute("UPDATE product_variants SET color = ? WHERE id = ? AND color IS NULL", (filled["color"], variant_id))
        # L'etichetta del gruppo segue il colore se e' vuota, oppure se contraddice tutte
        # le varianti del gruppo (resto di una lettura precedente della foto).
        conn.execute("""
            UPDATE product_color_variants SET color_label = ?
            WHERE id = ? AND (color_label IS NULL OR NOT EXISTS (
                SELECT 1 FROM product_variants WHERE color_variant_id = ? AND color = product_color_variants.color_label))
        """, (filled["color"], color_variant_id, color_variant_id))
        conn.execute("UPDATE prodotti SET color = ? WHERE advertiser_id = ? AND source_product_id = ? AND color IS NULL",
                     (filled["color"], *legacy_key))
    if not material and "material" in candidates:
        filled["material"] = candidates["material"]
        conn.execute("UPDATE product_variants SET material = ? WHERE id = ? AND material IS NULL", (filled["material"], variant_id))
        conn.execute("UPDATE prodotti SET material = ? WHERE advertiser_id = ? AND source_product_id = ? AND material IS NULL",
                     (filled["material"], *legacy_key))
    if not subcategory and "sottocategoria" in candidates:
        filled["sottocategoria"] = candidates["sottocategoria"]
        new_type = product_type or _SUBCATEGORY_PRODUCT_TYPES.get(filled["sottocategoria"], "abbigliamento")
        conn.execute("UPDATE catalog_products SET sottocategoria = ?, product_type = ? WHERE id = ? AND sottocategoria IS NULL",
                     (filled["sottocategoria"], new_type, product_id))
        conn.execute("""UPDATE prodotti SET sottocategoria = ?, product_type = COALESCE(product_type, ?)
                        WHERE advertiser_id = ? AND source_product_id = ? AND sottocategoria IS NULL""",
                     (filled["sottocategoria"], new_type, *legacy_key))
    return filled


# --- Esecuzione -----------------------------------------------------------------------

@dataclass
class VisualClients:
    embed: Callable[[bytes, str], list[float]]
    analyze: Callable[[bytes, str], VisualProfile]
    download: Callable[[str], tuple[bytes, str]] = download_image
    # Seconda opinione sul colore (immagine, tipo, colore del feed, tag della foto).
    review: Callable[[bytes, str, str, dict[str, Any]], ColorReview] | None = None
    # Seconda lettura indipendente del colore principale (immagine, tipo).
    check_color: Callable[[bytes, str], ColorCheck] | None = None


def gemini_clients(embedding_key: str, vision_key: str) -> VisualClients:
    # Client unico: ritmo, tempo massimo e nuovi tentativi sugli errori temporanei sono li'.
    embedding_client = ai_client("vettori", embedding_key)
    vision_client = ai_client("foto", vision_key)
    color_client = ai_client("foto_colore", vision_key)
    return VisualClients(
        embed=lambda data, mime: create_embedding(embedding_client, data, mime),
        analyze=lambda data, mime, context="": analyze_product_image(vision_client, data, mime, context),
        review=lambda data, mime, feed_color, profile: review_color(color_client, data, mime, feed_color, profile),
        check_color=lambda data, mime: check_main_color(color_client, data, mime),
    )


@dataclass
class VisualStats:
    offers: int = 0
    images_unique: int = 0
    embeddings_new: int = 0
    tags_new: int = 0
    color_reviews: int = 0
    color_checks: int = 0
    reused: int = 0
    unusable_photos: int = 0
    disputed_offers: int = 0
    orphans_removed: int = 0
    photos_resized: int = 0
    photos_thumbnail: int = 0
    filled: dict[str, int] = field(default_factory=dict)
    resolutions: dict[str, int] = field(default_factory=dict)
    failed: int = 0

    def as_dict(self) -> dict[str, int]:
        result = {"offers": self.offers, "images_unique": self.images_unique, "embeddings_new": self.embeddings_new,
                  "tags_new": self.tags_new, "color_reviews_new": self.color_reviews,
                  "color_checks_new": self.color_checks,
                  "reused_without_ai": self.reused, "unusable_photos": self.unusable_photos,
                  "offers_with_disputed_colors": self.disputed_offers,
                  "orphan_images_removed": self.orphans_removed,
                  "foto_ridotte": self.photos_resized, "foto_in_miniatura": self.photos_thumbnail,
                  "failed": self.failed}
        result.update({f"colori_{name}": count for name, count in sorted(self.resolutions.items())})
        result.update({f"filled_{name}": count for name, count in sorted(self.filled.items())})
        return result


def shop_context(title: str | None, subcategory: str | None, colors: list[str] | None = None,
                 color_name: str | None = None, shade: str | None = None) -> str:
    """Cosa dice il negozio del prodotto, per Gemini: titolo, categoria e colore scritto nel feed
    (con il nome e la tonalita' se il negozio li indica). Solo dati del feed, mai letture di Gemini."""
    color = ", ".join(c for c in (colors or []) if c)
    detail = ", ".join(x for x in (color_name, shade) if x)
    color_text = f"colore secondo il negozio: {color}" + (f" ({detail})" if detail else "") if color else ""
    return " ".join(filter(None, (title, f"(sottocategoria: {subcategory})" if subcategory else None,
                                  f"[{color_text}]" if color_text else None)))


def shop_color_text(color: str | None, color_name: str | None = None, shade: str | None = None) -> str:
    """Colore del negozio per la seconda opinione, con il nome e la tonalita' se li scrive."""
    detail = ", ".join(x for x in (color_name, shade) if x and x != color)
    return f"{color}" + (f" ({detail})" if detail else "")


def _offers(conn, limit: int) -> list[tuple[Any, ...]]:
    sql = """
        SELECT offers.id, offers.image_link, variants.color,
               COALESCE(products.source_title, products.canonical_title), products.sottocategoria,
               -- Colore scritto dal negozio: mai quello riempito prima dalla foto (filled_fields).
               COALESCE(offers.feed_colors, CASE WHEN offers.offer_color IS NOT NULL
                   AND NOT COALESCE(jsonb_exists(enrich.filled_fields, 'color'), FALSE) THEN ARRAY[offers.offer_color] END),
               offers.offer_color_name, offers.offer_color_shade
        FROM merchant_offers AS offers
        JOIN product_variants AS variants ON variants.id = offers.variant_id
        JOIN catalog_products AS products ON products.id = variants.product_id
        LEFT JOIN offer_visual_enrichments AS enrich ON enrich.offer_id = offers.id
        WHERE offers.availability AND offers.image_link IS NOT NULL AND BTRIM(offers.image_link) <> ''
        ORDER BY offers.id
    """
    return list(conn.execute(sql + (" LIMIT ?" if limit > 0 else ""), (limit,) if limit > 0 else None).fetchall())


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


def enrich_catalog_images(conn, clients: VisualClients, *, limit: int = 0, embeddings: bool = True) -> VisualStats:
    """Vettori + tag visivi per le offerte disponibili; completa i campi vuoti.

    Con ``embeddings=False`` solo i tag visivi (nessuna chiamata per i vettori): i vettori
    mancanti si calcolano in un'esecuzione successiva, senza rifare l'analisi delle foto."""
    # Anche su un catalogo creato da una versione precedente: aggiunge le colonne
    # dei colori di ricerca e ricrea le viste prima di scriverci.
    from trovai_pipeline.normalized_catalog import ensure_normalized_schema

    prepare_schema(conn, ensure_normalized_schema, ensure_visual_schema)
    # Ogni foto si salva appena analizzata: se la connessione cade a meta', il lavoro
    # gia' fatto (e pagato) resta e il comando successivo riprende da li'.
    from trovai_pipeline.pipeline_state import step_state

    # Stato per offerta (fatto / fallito / da rivedere): i "da rivedere" si saltano, con
    # --solo-falliti si trattano solo i falliti.
    state = step_state(conn, "foto", model=VISION_MODEL, prompt_version=VISUAL_TAGS_VERSION)
    conn.commit()
    stats = VisualStats()
    seen: set[str] = set()
    failed_downloads = 0
    for (offer_id, image_link, _catalog_color, shop_title, shop_subcategory, shop_colors, shop_color_name,
         shop_shade) in _offers(conn, limit):
        if not state.selects(offer_id):
            continue
        stats.offers += 1
        downloaded = False
        try:
            # Per l'analisi serve l'immagine grande (rimpicciolita se troppo pesante); se non si
            # scarica, la miniatura. L'impronta e' quella della foto scaricata, non rimpicciolita.
            image_bytes, mime_type, photo_source, original_bytes = download_for_gemini(str(image_link), clients.download)
            if photo_source == PHOTO_RESIZED:
                stats.photos_resized += 1
            elif photo_source == PHOTO_THUMBNAIL:
                stats.photos_thumbnail += 1
                print(f"Foto grande non scaricata per l'offerta {offer_id}: letta la miniatura (meno precisa).")
            downloaded = True
            failed_downloads = 0
            image_hash = hashlib.sha256(original_bytes).hexdigest()
            if image_hash not in seen:
                seen.add(image_hash)
                stats.images_unique += 1
            # Un vettore vale solo se creato con lo stesso modello e le stesse
            # dimensioni della ricerca: altrimenti si ricalcola.
            asset = conn.execute("""
                SELECT id, embedding IS NOT NULL AND embedding_model = ? AND embedding_dimensions = ?,
                       visual_tags_json, visual_tags_version
                FROM catalog_image_ai_assets WHERE image_sha256 = ?
            """, (EMBEDDING_MODEL, DIMENSIONS, image_hash)).fetchone()
            has_vector = bool(asset and asset[1])
            profile: dict[str, Any] | None = None
            if asset and asset[2] and asset[3] == VISUAL_TAGS_VERSION:
                profile = asset[2] if isinstance(asset[2], dict) else json.loads(asset[2])
            # Nessuna transazione aperta durante le chiamate a Gemini (anche minuti, con le pause
            # quando Google e' occupato): il server potrebbe chiuderla.
            conn.commit()
            # Prima l'analisi: dice anche se la foto mostra il prodotto intero.
            context = shop_context(shop_title, shop_subcategory, shop_colors, shop_color_name, shop_shade)
            new_profile = None if profile is not None else clients.analyze(image_bytes, mime_type, context)
            if new_profile is not None:
                stats.tags_new += 1
                profile = new_profile.model_dump()
            assert profile is not None
            profile = normalize_profile(profile)
            usable = photo_is_usable(profile)
            if not usable:
                # Un dettaglio, la confezione o un altro prodotto: niente vettore e niente
                # tag per la ricerca (potrebbero farla sbagliare). Si ricorda solo il verdetto.
                stats.unusable_photos += 1
                profile = {"inquadratura": profile.get("inquadratura"), "parte_visibile": profile.get("parte_visibile"),
                           "foto_utilizzabile": False}
            vector = None if has_vector or not usable or not embeddings else clients.embed(image_bytes, mime_type)
            if vector is not None:
                stats.embeddings_new += 1
            if vector is None and new_profile is None:
                stats.reused += 1
            now = datetime.now(timezone.utc)
            asset_id = conn.execute(f"""
                INSERT INTO catalog_image_ai_assets (
                    image_sha256, image_link, embedding_model, embedding_dimensions, embedding,
                    vision_model, visual_tags_version, visual_primary_color, visual_material,
                    visual_material_confidence, visual_confidence, visual_subcategory, visual_pattern,
                    visual_description, visual_tags_json, updated_at, photo_source
                ) VALUES (?, ?, ?, ?, CAST(? AS vector({DIMENSIONS})), ?, ?, ?, ?, ?, ?, ?, ?, ?, CAST(? AS JSONB), ?, ?)
                ON CONFLICT(image_sha256) DO UPDATE SET
                    image_link = excluded.image_link,
                    embedding_model = COALESCE(excluded.embedding_model, catalog_image_ai_assets.embedding_model),
                    embedding_dimensions = COALESCE(excluded.embedding_dimensions, catalog_image_ai_assets.embedding_dimensions),
                    embedding = COALESCE(excluded.embedding, catalog_image_ai_assets.embedding),
                    vision_model = excluded.vision_model, visual_tags_version = excluded.visual_tags_version,
                    visual_primary_color = excluded.visual_primary_color, visual_material = excluded.visual_material,
                    visual_material_confidence = excluded.visual_material_confidence,
                    visual_confidence = excluded.visual_confidence, visual_subcategory = excluded.visual_subcategory,
                    visual_pattern = excluded.visual_pattern, visual_description = excluded.visual_description,
                    visual_tags_json = excluded.visual_tags_json, updated_at = excluded.updated_at,
                    photo_source = excluded.photo_source
                RETURNING id
            """, (
                image_hash, str(image_link),
                EMBEDDING_MODEL if vector is not None else None, DIMENSIONS if vector is not None else None,
                _vector_literal(vector) if vector is not None else None,
                VISION_MODEL, VISUAL_TAGS_VERSION, profile.get("colore_principale"), profile.get("materiale_visivo"),
                profile.get("confidenza_materiale"), profile.get("confidenza_generale"), profile.get("sottocategoria"),
                profile.get("fantasia"), profile.get("descrizione_visiva"),
                json.dumps(profile, ensure_ascii=False), now, photo_source,
            )).fetchone()[0]
            if not usable:
                conn.execute("""UPDATE catalog_image_ai_assets
                                SET embedding = NULL, embedding_model = NULL, embedding_dimensions = NULL
                                WHERE id = ?""", (asset_id,))
            # Campi gia' completati dalla foto in un'esecuzione precedente: restano
            # "dalla foto" finche' il valore nel catalogo e' ancora quello.
            previous_row = conn.execute("""
                SELECT filled_fields, asset_id, source_color, color_review_json
                FROM offer_visual_enrichments WHERE offer_id = ?
            """, (offer_id,)).fetchone()
            previous = previous_row[0] if previous_row and previous_row[0] else {}
            previous = previous if isinstance(previous, dict) else json.loads(previous)
            # Seconda lettura del colore: solo se il colore lo darebbe la foto (campo
            # vuoto nel feed) e la prima lettura e' abbastanza sicura. Si fa una volta
            # per foto e resta salvata nei tag.
            catalog_color = conn.execute("""
                SELECT COALESCE(offers.offer_color, variants.color) FROM merchant_offers AS offers
                JOIN product_variants AS variants ON variants.id = offers.variant_id WHERE offers.id = ?
            """, (offer_id,)).fetchone()[0]
            color_from_photo = catalog_color is None or previous.get("color") == catalog_color
            # (rifatta una volta anche per le verifiche salvate prima che chiedesse la sfumatura)
            if (color_from_photo and "sfumatura" not in (profile.get("verifica_colore") or {})
                    and clients.check_color is not None
                    and _palette_color(profile.get("colore_principale"))
                    and int(profile.get("confidenza_generale") or 0) >= MIN_COLOR_CONFIDENCE):
                conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
                check = clients.check_color(image_bytes, mime_type)
                stats.color_checks += 1
                profile["verifica_colore"] = {"colore_principale": check.colore_principale.strip().lower(),
                                              "confidenza": check.confidenza, "sfumatura": check.sfumatura,
                                              "confidenza_sfumatura": check.confidenza_sfumatura}
                conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_json = CAST(? AS JSONB) WHERE id = ?",
                             (json.dumps(profile, ensure_ascii=False), asset_id))
            # Colore incerto: letture sicure della foto che non concordano tra loro, anche
            # tra un'analisi e l'altra (compresa l'etichetta lasciata da una lettura precedente).
            variant_row = conn.execute("""
                SELECT offers.uncertain_colors, groups.color_label,
                       EXISTS (SELECT 1 FROM product_variants AS others
                               WHERE others.color_variant_id = groups.id AND others.color = groups.color_label)
                FROM merchant_offers AS offers
                JOIN product_variants AS variants ON variants.id = offers.variant_id
                LEFT JOIN product_color_variants AS groups ON groups.id = variants.color_variant_id
                WHERE offers.id = ?
            """, (offer_id,)).fetchone()
            uncertain: list[str] = []
            photo_colors_unreliable = False
            if color_from_photo and usable:
                earlier_uncertain, label, label_matches = variant_row
                stale_label = label if label and not label_matches else None
                readings = photo_color_readings(profile, earlier_uncertain or [], previous.get("color"), stale_label)
                if len(readings) > 1:
                    # Letture della foto discordanti: il colore non si riempie. Se i colori
                    # sono vicini (nero/grigio) valgono entrambi in fondo ai risultati; se
                    # sono lontani (nero/bianco) nessuno dei due: la foto non e' affidabile.
                    profile["colori_incerti"] = readings
                    # La sfumatura e' nota solo per il colore principale di questa lettura. Le
                    # letture discordano: la foto e' ambigua e anche la sfumatura puo' essere
                    # un chiaro o uno scuro letto come medio (solo qui: feed e negozi restano severi).
                    shades = {_palette_color(profile.get("colore_principale")) or "": photo_shade(profile)}
                    uncertain = readings if all_compatible(readings, shades, shade_tolerance=True) else []
                    photo_colors_unreliable = not uncertain
            clear_stale_fills(conn, offer_id, previous, profile)
            filled = fill_empty_fields(conn, offer_id, profile)
            for name in filled:
                stats.filled[name] = stats.filled.get(name, 0) + 1
            variant_id, feed_shade, feed_colors, *values = conn.execute("""
                SELECT variants.id, offers.offer_color_shade, offers.feed_colors,
                       COALESCE(offers.offer_color, variants.color), variants.material, products.sottocategoria
                FROM merchant_offers AS offers
                JOIN product_variants AS variants ON variants.id = offers.variant_id
                JOIN catalog_products AS products ON products.id = variants.product_id
                WHERE offers.id = ?
            """, (offer_id,)).fetchone()
            current = dict(zip(("color", "material", "sottocategoria"), values))
            sync_color_label(conn, variant_id)
            filled = {**{k: v for k, v in previous.items() if current.get(k) == v}, **filled}
            feed_color = None if filled.get("color") else current.get("color")

            # Seconda opinione solo per i contrasti netti (il colore del negozio non c'e' nella
            # foto, colori lontani o vicini), una volta per foto e colore.
            review: dict[str, Any] | None = None
            feed_shade = feed_shade if feed_color else None
            if is_strong_conflict(feed_color, profile) or is_far_secondary_conflict(feed_color, profile, feed_shade):
                # Se conferma la foto con sicurezza, vince la foto.
                old_review = previous_row[3] if previous_row else None
                old_review = old_review if isinstance(old_review, dict) or old_review is None else json.loads(old_review)
                if (previous_row and previous_row[1] == asset_id and previous_row[2] == feed_color and old_review
                        and old_review.get("versione") == REVIEW_VERSION):
                    review = old_review
                elif clients.review is not None:
                    conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
                    # Gemini vede anche il nome del colore scritto dal negozio ("rosso (bordeaux,
                    # scuro)"): una sfumatura a meta' tra due colori non e' un errore del negozio.
                    review = {**clients.review(image_bytes, mime_type, shop_color_text(feed_color, shop_color_name,
                                                                                   feed_shade), profile).model_dump(),
                              "versione": REVIEW_VERSION}
                    stats.color_reviews += 1
            search_colors, resolution = decide_search_colors(feed_color, filled.get("color"), profile, review, feed_shade)
            if uncertain and not search_colors:
                resolution = "colore_incerto"
            if photo_colors_unreliable and not search_colors:
                resolution = "letture_foto_lontane"
            # La foto corregge il negozio: il colore del negozio resta trovabile, ma in fondo.
            disputed: list[str] = []
            # Colori vicini: il colore della foto e' trovabile, ma in fondo (contestato).
            # Colori lontani confermati: il colore del negozio non e' piu' principale.
            if resolution == "feed_con_colore_vicino":
                disputed = [c for c in search_colors if c != feed_color]
            stats.resolutions[resolution] = stats.resolutions.get(resolution, 0) + 1
            # Decisioni sul colore per offerta (negozio): non sovrascrivono quelle di altri negozi.
            conn.execute("""
                UPDATE merchant_offers AS offers
                SET search_colors = CAST(? AS TEXT[]),
                    search_colors_source = COALESCE(offers.offer_color, variants.color),
                    visual_colors = CAST(? AS TEXT[]), visual_gender_hint = ?, visual_shade = ?,
                    visual_shade_confidence = ?,
                    uncertain_colors = CAST(? AS TEXT[]), disputed_colors = CAST(? AS TEXT[]),
                    principal_colors = CAST(? AS TEXT[]), secondary_colors = CAST(? AS TEXT[]),
                    visual_color_names = CAST(? AS TEXT[])
                FROM product_variants AS variants
                WHERE offers.id = ? AND variants.id = offers.variant_id
            """, (search_colors or None, [] if photo_colors_unreliable else visible_colors(profile),
                  profile.get("destinazione_tipica") if profile.get("destinazione_tipica") in ("donna", "uomo") else None,
                  # Colore incerto o letture lontane: sicura solo la tonalita' su cui le due letture concordano.
                  *(uncertain_photo_shade(profile) if photo_colors_unreliable or (uncertain and not search_colors)
                    else visual_shade(profile, [c for c in search_colors if c not in disputed])),
                  uncertain if uncertain and not search_colors else None, disputed or None,
                  *color_roles(search_colors, feed_colors, profile, photo_reliable=not photo_colors_unreliable),
                  # Nomi della sfumatura: solo con colori affidabili e per il colore di ricerca.
                  None if photo_colors_unreliable or (uncertain and not search_colors)
                  else (visual_color_names(profile, [c for c in search_colors if c not in disputed]) or None),
                  offer_id))
            conflict = is_strong_conflict(feed_color, profile) or is_far_secondary_conflict(feed_color, profile, feed_shade)
            effective_color = ", ".join(search_colors) or None
            conn.execute("""
                INSERT INTO offer_visual_enrichments (
                    offer_id, asset_id, source_color, effective_color, color_conflict, color_resolution,
                    color_review_model, color_review_json, filled_fields, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, CAST(? AS JSONB), CAST(? AS JSONB), ?)
                ON CONFLICT(offer_id) DO UPDATE SET
                    asset_id = excluded.asset_id, source_color = excluded.source_color,
                    effective_color = excluded.effective_color, color_conflict = excluded.color_conflict,
                    color_resolution = excluded.color_resolution, color_review_model = excluded.color_review_model,
                    color_review_json = excluded.color_review_json, filled_fields = excluded.filled_fields,
                    updated_at = excluded.updated_at
            """, (offer_id, asset_id, feed_color, effective_color, conflict, resolution,
                  REVIEW_MODEL if review else None, json.dumps(review, ensure_ascii=False) if review else None,
                  json.dumps(filled, ensure_ascii=False), now))
            state.done([offer_id])
            conn.commit()
        except Exception as exc:  # una foto difettosa non ferma le altre
            conn.rollback()
            state.failed([offer_id], exc)
            conn.commit()
            stats.failed += 1
            print(f"ERRORE immagine offerta {offer_id}: {str(exc)[:200]}")
            failed_downloads = 0 if downloaded else failed_downloads + 1
            if failed_downloads >= MAX_FAILED_DOWNLOADS_IN_A_ROW:
                raise RuntimeError(
                    f"{MAX_FAILED_DOWNLOADS_IN_A_ROW} foto di fila non scaricate: probabilmente manca la connessione "
                    "a internet. Le foto gia' analizzate sono salvate: rilancia lo stesso comando.") from exc
    stats.disputed_offers = apply_cross_shop_consensus(conn)
    if limit == 0 and stats.failed == 0:
        stats.orphans_removed = remove_orphan_images(conn)
    return stats


def resolve_shop_disagreement(shop_colors: dict[int, str | None], photo_colors: dict[int, str | None],
                              final_colors: dict[int, list[str]],
                              shades: dict[int, str | None] | None = None) -> tuple[str, list[str]] | None:
    """Negozi in disaccordo sul colore dello stesso articolo (stesso EAN).

    ``shop_colors``: colore dichiarato da ogni negozio; ``photo_colors``: colore principale
    letto con sicurezza (confidenza almeno 85) nella foto di ogni offerta; ``final_colors``:
    colori di ricerca gia' decisi per ogni offerta (dopo il confronto con la sua foto).
    - Colori vicini (rosso/rosa): se le foto danno uno solo dei colori dichiarati, vince
      quello ("vince", [colore]); se non ne danno nessuno, o li danno entrambi, i colori
      dei negozi diventano incerti ("incerti", colori): trovabili, ma in fondo.
    - Colori lontani (bianco/nero): vince la foto solo se ogni negozio con l'altro colore
      e' gia' stato corretto dalla sua foto con la regola dei colori lontani (due letture
      di Gemini almeno a 85, colore piu' presente). Altrimenti incerti.
    Nessun disaccordo (o multicolore): None.
    """
    shades = shades or {}
    colors = list(dict.fromkeys(c for c in shop_colors.values() if c))
    if len(colors) < 2 or "multicolore" in colors:
        return None
    shade_of = {shop_colors[o]: shades.get(o) for o in shop_colors if shop_colors[o]}
    far = any(not colors_compatible(a, b, shade_of.get(a), shade_of.get(b))
              for i, a in enumerate(colors) for b in colors[i + 1:])
    seen = {c for c in photo_colors.values() if c}
    matches = [c for c in colors if c in seen]
    if len(matches) == 1:
        winner = matches[0]
        if not far:
            return "vince", [winner]
        others = [o for o, c in shop_colors.items() if c and c != winner]
        if others and all(final_colors.get(o) == [winner] for o in others):
            return "vince", [winner]
    return "incerti", colors


def apply_cross_shop_consensus(conn) -> int:
    """Confronta i colori dei negozi che vendono lo stesso articolo (stesso EAN: solo cosi'
    si e' certi che sia lo stesso prodotto) e applica resolve_shop_disagreement a tutte
    le sue offerte. Restituisce quante offerte sono cambiate."""
    rows = conn.execute("""
        SELECT offers.id, COALESCE(offers.ean, variants.ean), search.color, search.shade, search.search_colors,
               CASE WHEN COALESCE((assets.visual_tags_json->>'confidenza_generale')::int, 0) >= ?
                    THEN assets.visual_tags_json->>'colore_principale' END
        FROM merchant_offers AS offers
        JOIN product_variants AS variants ON variants.id = offers.variant_id
        JOIN catalog_search AS search ON search.id = offers.id
        LEFT JOIN offer_visual_enrichments AS links ON links.offer_id = offers.id
        LEFT JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
        WHERE offers.availability AND COALESCE(offers.ean, variants.ean) IS NOT NULL
    """, (MIN_CONFLICT_CONFIDENCE,)).fetchall()
    groups: dict[str, dict[int, tuple]] = {}
    for offer_id, ean, shop_color, shade, colors, photo in rows:
        groups.setdefault(str(ean), {})[offer_id] = (shop_color, shade, list(colors or []), _palette_color(photo))
    changed = 0
    for offers in groups.values():
        if len(offers) < 2:
            continue
        decision = resolve_shop_disagreement(
            {o: v[0] for o, v in offers.items()}, {o: v[3] for o, v in offers.items()},
            {o: v[2] for o, v in offers.items()}, {o: v[1] for o, v in offers.items()})
        if not decision:
            continue
        kind, colors = decision
        for offer_id in offers:
            if kind == "vince":
                # Vince un colore: vale per tutti i negozi, l'altro esce dai filtri (resta
                # tra i secondari solo se la foto lo mostra).
                conn.execute("""
                    UPDATE merchant_offers SET search_colors = CAST(? AS TEXT[]), principal_colors = CAST(? AS TEXT[]),
                        secondary_colors = ARRAY(SELECT c FROM unnest(COALESCE(secondary_colors, '{}'::text[])) AS c
                                                 WHERE c <> ?),
                        disputed_colors = NULL, uncertain_colors = NULL
                    WHERE id = ?
                """, (colors, colors, colors[0], offer_id))
                resolution = "negozi_in_disaccordo_vince_foto"
            else:
                # Colori incerti: il prodotto esce per ognuno, ma in fondo ai risultati.
                conn.execute("""
                    UPDATE merchant_offers SET search_colors = '{}'::text[], principal_colors = '{}'::text[],
                        uncertain_colors = CAST(? AS TEXT[]), disputed_colors = NULL
                    WHERE id = ?
                """, (sorted(colors), offer_id))
                resolution = "negozi_in_disaccordo_incerti"
            conn.execute("UPDATE offer_visual_enrichments SET color_resolution = ? WHERE offer_id = ?",
                         (resolution, offer_id))
            changed += 1
    return changed


def remove_orphan_images(conn) -> int:
    """Cancella le immagini non piu' collegate a nessuna offerta.

    Restano quando un prodotto esce dal catalogo o quando cambia la foto (per
    esempio la miniatura sostituita dall'immagine grande). Senza pulizia, una
    ricerca per somiglianza fatta direttamente sui vettori (ricerca con foto)
    restituirebbe immagini senza prodotto. Le offerte esaurite restano collegate
    alla loro immagine, quindi non vengono toccate.
    """
    cursor = conn.execute("""
        DELETE FROM catalog_image_ai_assets AS assets
        WHERE NOT EXISTS (SELECT 1 FROM offer_visual_enrichments AS links WHERE links.asset_id = assets.id)
    """)
    return max(cursor.rowcount or 0, 0)
