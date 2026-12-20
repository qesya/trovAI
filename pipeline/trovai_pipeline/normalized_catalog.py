"""Catalogo normalizzato: prodotto principale, variante e offerta del merchant."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Iterable

from trovai_pipeline.color_similarity import ensure_color_similarity
from trovai_pipeline.color_vocabulary import apply_color_tree
from trovai_pipeline.feed_cleaner import _SUBCATEGORY_RULES, CleanProduct, normalized_text
from trovai_pipeline.schema import ensure_prodotti_table
from trovai_pipeline.database import own_object

# Nome del capo da anteporre quando il titolo e' solo il nome del modello
# ("Kay" -> "Pantaloni Kay", "Gibson" -> "Cappotto Gibson").
_SUBCATEGORY_NOUNS = {
    "sneakers": "Sneakers", "stivali": "Stivali", "sandali": "Sandali", "scarpe": "Scarpe",
    "ciabatte": "Ciabatte", "mocassini": "Mocassini", "ballerine": "Ballerine",
    "scarpe da barca": "Scarpe da barca", "felpe": "Felpa", "magliette": "T-shirt", "top": "Top",
    "polo": "Polo", "pantaloni": "Pantaloni", "jeans": "Jeans", "leggings": "Leggings",
    "giacche": "Giacca", "cappotti": "Cappotto", "camicie": "Camicia", "abiti": "Abito",
    "gonne": "Gonna", "pantaloncini": "Pantaloncini", "tute": "Tuta", "costumi": "Costume",
    "intimo": "Intimo", "calze": "Calze", "pigiami": "Pigiama", "borse": "Borsa", "zaini": "Zaino", "valigie": "Valigia",
    "cappelli": "Cappello", "cinture": "Cintura", "portafogli": "Portafoglio", "occhiali": "Occhiali",
    "gioielli": "Gioiello", "maglioni": "Maglione", "cardigan": "Cardigan", "gilet": "Gilet",
}
# Traduzioni inglesi del nome del capo: accanto al nome italiano sono una
# ripetizione ("Zaino Backpack Moneybear" -> "Zaino Moneybear"). Solo traduzioni
# dirette, non sottotipi: "Beanie", "Bomber", "Mule" o "Desert Boot" restano.
_NOUN_TRANSLATIONS = {
    "zaini": ("backpack", "backpacks"), "borse": ("bag", "bags"), "valigie": ("suitcase", "luggage"),
    "stivali": ("boots", "boot"), "scarpe da barca": ("boat", "boat shoe", "boat shoes", "deck shoes"),
    "portafogli": ("wallet",), "occhiali": ("sunglasses", "glasses", "occhiale"), "giacche": ("jacket",),
    "cappotti": ("coat",), "pantaloni": ("trousers", "pants"), "camicie": ("shirt",), "felpe": ("sweatshirt",),
    "maglioni": ("sweater", "knitwear", "pullover"), "gilet": ("vest",), "cinture": ("belt",),
    "sandali": ("sandals",), "abiti": ("dress",), "calze": ("socks",), "gonne": ("skirt",),
}
_LOWERCASE_WORDS = {"a", "al", "and", "con", "da", "de", "del", "della", "di", "e", "in", "of", "per", "the"}


def _within_one_edit(a: str, b: str) -> bool:
    """True se due parole differiscono al massimo di una lettera (aggiunta, tolta o cambiata)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = j = edits = 0
    while i < len(a) and j < len(b):
        if a[i] != b[j]:
            edits += 1
            if edits > 1:
                return False
            if len(a) == len(b):
                i += 1
            j += 1
            continue
        i += 1
        j += 1
    return edits + (len(b) - j) + (len(a) - i) <= 1


def _same_noun_other_number(word: str, noun: str) -> bool:
    """Stessa parola italiana cambiata solo nella vocale finale (singolare o
    plurale): "Pantalone"/"Pantaloni", "Ciabatta"/"Ciabatte". Un refuso
    ("Giaccia") o un'altra parola ("Stivaletti") non conta."""
    word, noun = normalized_text(word) or "", normalized_text(noun) or ""
    return len(word) == len(noun) and len(word) > 3 and word[:-1] == noun[:-1] and word[-1] in "aeio"


def _is_garment_word(word: str, noun: str, subcategory: str) -> bool:
    """La parola indica il capo: stessa radice del nome italiano ("Ciabatta" per
    "Ciabatte") oppure lo stesso termine scritto con un errore ("Capello")."""
    normalized = normalized_text(word) or ""
    if normalized[:5] == (normalized_text(noun) or "")[:5]:
        return True
    if len(normalized) < 5:
        return False
    # Solo refusi delle forme italiane del nome (stesse prime tre lettere):
    # "Capello" per "Cappello". Termini diversi ma corretti ("Hiker",
    # "Turtleneck") fanno parte del nome del modello e restano.
    italian = normalized_text(noun) or ""
    terms = {italian} | {
        term for rule in _SUBCATEGORY_RULES if rule[0] == subcategory
        for term in rule[1:] if " " not in term and term[:3] == italian[:3]
    }
    return any(term != normalized and _within_one_edit(normalized, term) for term in terms)


# Sigle di genere scritte accanto al nome del modello ("Tazz W II").
_GENDER_INITIALS = {"donna": "W", "uomo": "M"}


def display_title(name: str | None, source_title: str | None, subcategory: str | None,
                  gender: str | None = None) -> str:
    """Titolo per l'utente: maiuscole coerenti, tipo di capo sempre presente, senza marca.

    Le maiuscole particolari del negozio ("NN07", "2PM", "II") vengono recuperate
    dal titolo originale; il resto diventa "Prima lettera maiuscola".
    """
    name = re.sub(r"\s+", " ", str(name or "")).strip(" -|,/")
    if not name:
        return name
    source = str(source_title or "")
    letters = [char for char in source if char.isalpha()]
    upper_ratio = sum(char.isupper() for char in letters) / len(letters) if letters else 0
    # Titoli tutti maiuscoli o tutti minuscoli non danno informazioni utili.
    usable_casing = 0 < upper_ratio <= 0.6
    original = {}
    # Anche i pezzi delle parole composte: "CWU-45/P" -> "CWU", "45", "P".
    for word in re.findall(r"[\w'’.-]+", source) + re.findall(r"[\w'’]+", source):
        if usable_casing or any(char.isdigit() for char in word):
            original.setdefault(word.lower(), word)

    def restore(piece: str, first: bool) -> str:
        merchant_form = original.get(piece.lower())
        if merchant_form:
            return merchant_form
        return piece[:1].upper() + piece[1:] if first else piece

    words = []
    for index, word in enumerate(name.split(" ")):
        if index and word.lower() in _LOWERCASE_WORDS:
            words.append(word.lower())  # "Felpa con Cappuccio", anche se il negozio scrive "Con"
        elif word.lower() in original:
            words.append(original[word.lower()])
        else:
            # Parole composte ("cwu-45/p"): ogni pezzo riprende la forma del negozio.
            pieces = re.split(r"([-/])", word)
            words.append("".join(piece if piece in "-/" else restore(piece, position == 0)
                                 for position, piece in enumerate(pieces)))
    if words:
        words[0] = words[0][:1].upper() + words[0][1:]
    title = " ".join(words)
    # Il negozio scrive "Sneakers" davanti a stivali e mule: se il tipo e' un
    # altro, la parola generica nel titolo e' solo fuorviante.
    if subcategory and subcategory != "sneakers":
        title = re.sub(r"(?i)(?<!\w)sneakers?(?!\w)\s*", "", title).strip() or title
    if subcategory and subcategory not in {"scarpe", "scarpe da barca"}:
        title = re.sub(r"(?i)(?<!\w)scarp[ae](?!\s+da\s+barca)(?!\w)\s*", "", title).strip() or title
    # La sigla di genere e' gia' nel campo genere: nel titolo e' solo rumore.
    initial = _GENDER_INITIALS.get(gender or "")
    if initial:
        title = " ".join(word for word in title.split() if word != initial) or title
    noun = _SUBCATEGORY_NOUNS.get(subcategory or "")
    if not noun:
        return title
    # Il nome italiano del capo va sempre in testa e nella forma standard:
    # "Ciabatta Loma" -> "Ciabatte Loma", "Authentic Scarpa da Barca" ->
    # "Scarpe da barca Authentic", "Desert Boot" -> "Stivali Desert Boot".
    # Si riconosce dalla radice (prime 5 lettere) o dal termine con un refuso.
    noun_words = noun.split()
    words = title.split()
    for index, word in enumerate(words):
        if _is_garment_word(word, noun_words[0], subcategory or ""):
            full = [w.lower() for w in words[index + 1:index + len(noun_words)]] == [w.lower() for w in noun_words[1:]]
            span = len(noun_words) if full else 1
            # Il negozio ha scritto il nome italiano al singolare o al plurale
            # ("Pantalone Sartoriale", "Stivale Stringato"): si tiene la sua
            # forma, cosi' gli aggettivi che seguono restano concordati.
            if (full or len(noun_words) == 1) and _same_noun_other_number(word, noun_words[0]):
                noun = " ".join([word[:1].upper() + word[1:].lower(), *noun_words[1:]])
            words = words[:index] + words[index + span:]
            break
    # Si toglie solo la ripetizione subito dopo il nome italiano: dentro un nome
    # composto ("Desert Boot", "Tall Boots", "Duffle Bag") la parola fa parte
    # del tipo o del modello e resta.
    rest = " ".join(words)
    for term in sorted(_NOUN_TRANSLATIONS.get(subcategory or "", ()), key=len, reverse=True):
        match = re.match(rf"(?i){re.escape(term)}(?!\w)\s*", rest)
        if match and rest[match.end():].strip():
            words = rest[match.end():].split()
            break
    return " ".join([noun, *words]).strip()


# Parole che Gemini puo' aggiungere a un nome di modello senza inventare nulla.
_ALLOWED_MODEL_WORDS = (
    {term for _, *terms in _SUBCATEGORY_RULES for term in terms for term in term.split()}
    | {word for noun in _SUBCATEGORY_NOUNS.values() for word in noun.lower().split()}
    | _LOWERCASE_WORDS
    | {"con", "cappuccio", "zip", "girocollo", "collo", "alto", "bassa", "basse", "basso", "mezza", "manica", "lunga", "corta"}
)


def faithful_model_name(product: CleanProduct) -> str:
    """Nome del modello per il titolo, mai con parole inventate.

    Gemini ha trasformato "Classic Clog Star Wars HyperSpace" in "... Hypersurface":
    ogni parola del suo model_title deve comparire nel titolo originale (oppure
    essere un nome di capo); altrimenti si usa il titolo del feed.
    """
    model_title = product.model_title if product.model_match_confidence == "high" else None
    if not model_title:
        return product.title
    model_words = re.findall(r"[a-z0-9]+", normalized_text(model_title) or "")
    # "scarpa da barca" non e' un nome di modello: si perderebbe "Authentic".
    if all(word in _ALLOWED_MODEL_WORDS for word in model_words):
        return product.title
    source_words = set(re.findall(r"[a-z0-9]+", normalized_text(product.source_title) or ""))
    for word in re.findall(r"[a-z0-9]+", normalized_text(model_title) or ""):
        if word not in source_words and word not in _ALLOWED_MODEL_WORDS:
            return product.title
    return model_title


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _family_title(product: CleanProduct) -> str:
    """Chiave prudente: non unisce merchant diversi senza un EAN verificato."""
    title = product.clean_title
    for word in ("nero", "bianco", "blu", "rosso", "verde", "grigio", "beige", "rosa", "marrone", "giallo", "viola"):
        title = re.sub(rf"\b{word}\b", " ", title)
    title = re.sub(r"\b(?:xxs|xs|s|m|l|xl|xxl|xxxl|[3-5]\d)\b", " ", title)
    return re.sub(r"\s+", " ", title).strip()


def ensure_normalized_schema(conn) -> None:
    # Le migrazioni qui sotto leggono `prodotti`: deve esistere.
    ensure_prodotti_table(conn)
    # Colori simili usati dal sito (marrone e beige, rosso e arancione).
    ensure_color_similarity(conn)
    apply_color_tree(conn)  # albero dei colori: tabella color_vocabulary, usata anche dal feed
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_products (
            id BIGSERIAL PRIMARY KEY,
            product_key TEXT NOT NULL UNIQUE,
            brand TEXT,
            canonical_title TEXT NOT NULL,
            source_title TEXT,
            clean_title TEXT NOT NULL,
            description TEXT,
            product_type TEXT,
            sottocategoria TEXT,
            gender TEXT,
            age_group TEXT,
            model_code TEXT,
            model_title TEXT,
            model_match_confidence TEXT,
            match_method TEXT NOT NULL DEFAULT 'merchant_title',
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("ALTER TABLE catalog_products ADD COLUMN IF NOT EXISTS description TEXT")
    conn.execute("ALTER TABLE catalog_products ADD COLUMN IF NOT EXISTS source_title TEXT")
    conn.execute("ALTER TABLE catalog_products ADD COLUMN IF NOT EXISTS model_code TEXT")
    conn.execute("ALTER TABLE catalog_products ADD COLUMN IF NOT EXISTS model_title TEXT")
    conn.execute("ALTER TABLE catalog_products ADD COLUMN IF NOT EXISTS model_match_confidence TEXT")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS product_color_variants (
            id BIGSERIAL PRIMARY KEY,
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            color_variant_key TEXT NOT NULL UNIQUE,
            color_label TEXT,
            colorway_title TEXT NOT NULL,
            model_code TEXT,
            image_link TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS product_variants (
            id BIGSERIAL PRIMARY KEY,
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            color_variant_id BIGINT REFERENCES product_color_variants(id) ON DELETE SET NULL,
            variant_key TEXT NOT NULL UNIQUE,
            ean TEXT,
            size TEXT,
            color TEXT,
            material TEXT,
            quantity_label TEXT,
            enrichment_quality TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS color_variant_id BIGINT REFERENCES product_color_variants(id) ON DELETE SET NULL")
    # Colori per la ricerca, decisi dall'arricchimento visivo (visual_enrichment.py):
    # - search_colors: i colori che valgono nei filtri (feed, foto se lo corregge,
    #   entrambi se il caso e' ambiguo); valgono solo finche' il colore del feed e'
    #   ancora quello su cui erano stati decisi (search_colors_source);
    # - visual_colors: colore principale e secondari visibili nella foto.
    # - visual_gender_hint: "donna"/"uomo" solo per capi tipicamente di un genere
    #   (abito, gonna...): segnale debole per l'ordinamento, mai un filtro.
    # - visual_shade: "chiaro"/"medio"/"scuro" del colore di ricerca, letto dalla foto
    #   (la confidenza e' in merchant_offers.visual_shade_confidence).
    # - uncertain_colors: colori letti con sicurezza dalla foto ma diversi tra loro
    #   (es. grigio e nero) per un prodotto senza colore dal negozio: il campo colore
    #   resta vuoto e il prodotto esce per quei colori solo in fondo ai risultati.
    # - color_name / color_shade: nome della sfumatura ("bordeaux") e sfumatura
    #   ("scuro") scritti dal negozio. La sfumatura letta dalla foto vale prima di quella
    #   del negozio (colonna "shade" della vista): i negozi quasi mai la scrivono.
    for column in ("search_colors TEXT[]", "search_colors_source TEXT", "visual_colors TEXT[]",
                   "visual_gender_hint TEXT", "visual_shade TEXT", "uncertain_colors TEXT[]",
                   "color_name TEXT", "color_shade TEXT"):
        conn.execute(f"ALTER TABLE product_variants ADD COLUMN IF NOT EXISTS {column}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS product_variants_ean_unique ON product_variants(ean) WHERE ean IS NOT NULL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS merchant_offers (
            id BIGSERIAL PRIMARY KEY,
            variant_id BIGINT NOT NULL REFERENCES product_variants(id) ON DELETE CASCADE,
            advertiser_id INTEGER NOT NULL,
            advertiser_name TEXT NOT NULL,
            source_product_id TEXT NOT NULL,
            merchant_deep_link TEXT,
            aw_deep_link TEXT,
            image_link TEXT,
            price NUMERIC(12,2) NOT NULL,
            sale_price NUMERIC(12,2),
            currency TEXT NOT NULL,
            availability BOOLEAN NOT NULL DEFAULT TRUE,
            semantic_hash TEXT NOT NULL,
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(advertiser_id, source_product_id)
        )
    """)
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS last_seen_run TEXT")
    # Aggiornamento incrementale: EAN dell'offerta, impronta dei campi operativi
    # e storico della disponibilita' (le offerte non si cancellano mai).
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS ean TEXT")
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS operational_hash TEXT")
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS first_seen_at TIMESTAMPTZ")
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS unavailable_since TIMESTAMPTZ")
    # Altre foto del prodotto dal feed (foto grande, retro, dettagli): Gemini le guarda tutte.
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS extra_image_links TEXT[] NOT NULL DEFAULT '{}'")
    conn.execute("CREATE INDEX IF NOT EXISTS merchant_offers_ean_idx ON merchant_offers(advertiser_id, ean) WHERE ean IS NOT NULL")
    canonicalize_stored_eans(conn)
    conn.execute("""
        UPDATE merchant_offers AS offers SET ean = variants.ean
        FROM product_variants AS variants
        WHERE variants.id = offers.variant_id AND offers.ean IS NULL AND variants.ean IS NOT NULL
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS merchant_offers_variant_idx ON merchant_offers(variant_id)")
    # Colore per negozio: ogni offerta tiene le sue prove (colore del suo feed, letture
    # della sua foto, colori di ricerca). Con piu' negozi sulla stessa variante le
    # decisioni di uno non sovrascrivono quelle dell'altro.
    # - offer_color / offer_color_name / offer_color_shade: colore, nome e sfumatura del
    #   feed di questo negozio (o il colore riempito dalla sua foto);
    # - disputed_colors: colori di ricerca non confermati (dal feed ma contraddetti dalla
    #   foto, o da altri negozi per la stessa variante): restano trovabili, ma in fondo.
    for column in ("offer_color TEXT", "offer_color_name TEXT", "offer_color_shade TEXT", "visual_shade_confidence TEXT",
                   "search_colors TEXT[]", "search_colors_source TEXT", "visual_colors TEXT[]",
                   "visual_gender_hint TEXT", "visual_shade TEXT", "uncertain_colors TEXT[]",
                   "disputed_colors TEXT[]"):
        conn.execute(f"ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS {column}")
    # Colori principali e secondari (vedi visual_enrichment.color_roles):
    # - feed_colors: due o piu' colori scritti insieme dal negozio ("Bianco/Nero");
    # - principal_colors: colori principali (uno, o piu' se il negozio li dichiara o la
    #   foto li mostra alla pari); secondary_colors: gli altri colori, da almeno il 15%.
    for column in ("feed_colors TEXT[]", "principal_colors TEXT[]", "secondary_colors TEXT[]"):
        conn.execute(f"ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS {column}")
    # - visual_color_names: nome della sfumatura e sinonimi letti da Gemini nella foto
    #   ("bordeaux", "vinaccia"), coerenti con il colore reale (visual_enrichment.visual_color_names).
    conn.execute("ALTER TABLE merchant_offers ADD COLUMN IF NOT EXISTS visual_color_names TEXT[]")
    # Migrazione: i dati gia' calcolati sulla variante passano alle sue offerte.
    conn.execute("""
        UPDATE merchant_offers AS offers SET
            offer_color = COALESCE(offers.offer_color, variants.color),
            offer_color_name = COALESCE(offers.offer_color_name, variants.color_name),
            offer_color_shade = COALESCE(offers.offer_color_shade, variants.color_shade),
            search_colors = variants.search_colors, search_colors_source = variants.search_colors_source,
            visual_colors = variants.visual_colors, visual_gender_hint = variants.visual_gender_hint,
            visual_shade = variants.visual_shade, uncertain_colors = variants.uncertain_colors
        FROM product_variants AS variants
        WHERE variants.id = offers.variant_id AND offers.search_colors IS NULL AND offers.visual_colors IS NULL
          AND (variants.search_colors IS NOT NULL OR variants.visual_colors IS NOT NULL OR variants.color IS NOT NULL)
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS merchant_offers_active_idx ON merchant_offers(availability, price)")
    conn.execute("CREATE INDEX IF NOT EXISTS product_color_variants_product_idx ON product_color_variants(product_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS product_variants_color_variant_idx ON product_variants(color_variant_id)")
    # Porta in modo non distruttivo i dati già importati al nuovo livello colore.
    conn.execute("""
        INSERT INTO product_color_variants (
            product_id, color_variant_key, color_label, colorway_title, updated_at
        )
        SELECT DISTINCT
            variants.product_id,
            md5(variants.product_id::text || '|' || COALESCE(LOWER(variants.color), 'non_specificato') || '|' || products.canonical_title),
            variants.color,
            products.canonical_title,
            CURRENT_TIMESTAMP
        FROM product_variants AS variants
        JOIN catalog_products AS products ON products.id = variants.product_id
        ON CONFLICT(color_variant_key) DO NOTHING
    """)
    conn.execute("""
        UPDATE product_variants AS variants
        SET color_variant_id = color_variants.id
        FROM product_color_variants AS color_variants
        WHERE color_variants.product_id = variants.product_id
          AND color_variants.color_variant_key = md5(
              variants.product_id::text || '|' || COALESCE(LOWER(variants.color), 'non_specificato') || '|' ||
              (SELECT canonical_title FROM catalog_products WHERE id = variants.product_id)
          )
          AND variants.color_variant_id IS NULL
    """)
    # PostgreSQL non consente a CREATE OR REPLACE di rinominare/riposizionare
    # colonne di una vista esistente. La vista non contiene dati: ricrearla evita
    # il blocco durante gli aggiornamenti della struttura del catalogo.
    # catalog_search_enriched (dati visivi) dipende da questa vista: si ricrea sotto.
    # Caratteristiche e stili dei prodotti (catalog_features.py): la vista li espone.
    from trovai_pipeline.catalog_features import ensure_feature_schema

    ensure_feature_schema(conn)
    conn.execute(f"DROP VIEW IF EXISTS {own_object(conn, 'catalog_search')} CASCADE")
    conn.execute("""
        CREATE VIEW catalog_search WITH (security_invoker = true) AS
        SELECT
            offers.id,
            products.id AS product_id,
            color_variants.id AS color_variant_id,
            color_variants.colorway_title,
            variants.id AS variant_id,
            variants.variant_key AS sku,
            products.canonical_title AS title,
            products.description,
            products.brand,
            products.product_type,
            products.sottocategoria,
            products.gender,
            products.age_group,
            -- Colore di questo negozio; senza, quello della variante (stesso EAN o stesso
            -- modello e colorazione: e' lo stesso articolo).
            COALESCE(offers.offer_color, variants.color) AS color,
            variants.size,
            variants.material,
            CASE
                WHEN offers.search_colors IS NOT NULL
                 AND offers.search_colors_source IS NOT DISTINCT FROM COALESCE(offers.offer_color, variants.color)
                THEN offers.search_colors
                ELSE array_remove(ARRAY[COALESCE(offers.offer_color, variants.color)], NULL)
            END AS search_colors,
            COALESCE(offers.visual_colors, ARRAY[]::text[]) AS visual_colors,
            -- Colori principali (anche due alla pari) e secondari (gli altri, da almeno il 15%). Senza calcolo
            -- recente dalla foto: i colori di ricerca piu' quelli dichiarati insieme dal negozio.
            CASE
                WHEN offers.principal_colors IS NOT NULL
                 AND offers.search_colors_source IS NOT DISTINCT FROM COALESCE(offers.offer_color, variants.color)
                THEN offers.principal_colors
                ELSE ARRAY(SELECT DISTINCT unnest(
                    CASE
                        WHEN offers.search_colors IS NOT NULL
                         AND offers.search_colors_source IS NOT DISTINCT FROM COALESCE(offers.offer_color, variants.color)
                        THEN offers.search_colors
                        ELSE array_remove(ARRAY[COALESCE(offers.offer_color, variants.color)], NULL)
                    END || COALESCE(offers.feed_colors, ARRAY[]::text[])))
            END AS principal_colors,
            CASE
                WHEN offers.secondary_colors IS NOT NULL
                 AND offers.search_colors_source IS NOT DISTINCT FROM COALESCE(offers.offer_color, variants.color)
                THEN offers.secondary_colors
                ELSE ARRAY[]::text[]
            END AS secondary_colors,
            offers.visual_gender_hint,
            offers.visual_shade,
            offers.offer_color_name AS color_name,
            -- Nomi della sfumatura: quello del negozio e quelli letti da Gemini nella foto.
            ARRAY(SELECT DISTINCT name FROM unnest(array_remove(ARRAY[offers.offer_color_name], NULL)
                || COALESCE(offers.visual_color_names, ARRAY[]::text[])) AS name) AS color_names,
            -- Tonalita' (chiaro, medio, scuro) e quanto e' sicura (alta, buona, media):
            -- 1. Gemini sicuro (alta): vale Gemini (i negozi quasi mai la scrivono);
            -- 2. Gemini non sicuro e il negozio la indica con il nome ("bordeaux" -> scuro): vale il
            --    negozio (alta se Gemini e' d'accordo, buona se no o se Gemini non l'ha letta);
            -- 3. solo Gemini poco sicuro: vale Gemini, con la sua confidenza (buona o media);
            -- 4. nessuna lettura: nero e bianco sono scuri e chiari per natura.
            -- Le letture salvate prima della colonna della confidenza erano tutte sicure (alta).
            CASE
                WHEN offers.visual_shade IS NOT NULL AND (COALESCE(offers.visual_shade_confidence, 'alta') = 'alta'
                                                          OR offers.offer_color_shade IS NULL)
                THEN offers.visual_shade
                WHEN offers.offer_color_shade IS NOT NULL THEN offers.offer_color_shade
                WHEN COALESCE(offers.offer_color, variants.color) = 'nero' THEN 'scuro'
                WHEN COALESCE(offers.offer_color, variants.color) = 'bianco' THEN 'chiaro'
            END AS shade,
            CASE
                WHEN offers.visual_shade IS NOT NULL AND COALESCE(offers.visual_shade_confidence, 'alta') = 'alta'
                THEN 'alta'
                WHEN offers.visual_shade IS NOT NULL AND offers.offer_color_shade IS NULL
                THEN offers.visual_shade_confidence
                WHEN offers.offer_color_shade IS NOT NULL
                THEN CASE WHEN offers.visual_shade = offers.offer_color_shade THEN 'alta' ELSE 'buona' END
                WHEN COALESCE(offers.offer_color, variants.color) IN ('nero', 'bianco') THEN 'alta'
            END AS shade_confidence,
            COALESCE(offers.uncertain_colors, ARRAY[]::text[]) AS uncertain_colors,
            COALESCE(offers.disputed_colors, ARRAY[]::text[]) AS disputed_colors,
            -- Caratteristiche (impermeabile, zip...) e stili (elegante, sportivo...) del
            -- prodotto, da testo, Gemini e foto: valgono per tutti i suoi colori e taglie.
            -- Una voce che ne contiene altre (con logo -> logo piccolo, logo grande) vale anche per
            -- i prodotti che hanno una di quelle contenute.
            COALESCE((
                SELECT array_agg(DISTINCT found.feature ORDER BY found.feature)
                FROM (
                    SELECT found.product_id, found.feature, found.confidence
                    FROM catalog_product_features AS found
                    JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature AND vocabulary.enabled
                    WHERE vocabulary.kind = 'caratteristica'
                    UNION ALL
                    SELECT found.product_id, umbrella.key, found.confidence
                    FROM catalog_product_features AS found
                    JOIN feature_vocabulary AS child ON child.key = found.feature AND child.enabled
                    JOIN feature_vocabulary AS umbrella ON umbrella.enabled AND umbrella.kind = 'caratteristica'
                     AND found.feature = ANY(umbrella.contiene)
                    WHERE child.kind = 'caratteristica'
                    -- Articoli in cui la grandezza del logo non conta (logo_size_types): un logo vale sia
                    -- come piccolo sia come grande, cosi' compaiono in ogni caso.
                    UNION ALL
                    SELECT found.product_id, size.key, found.confidence
                    FROM catalog_product_features AS found
                    JOIN catalog_products AS neutral_product ON neutral_product.id = found.product_id
                    JOIN logo_size_types AS size_types ON size_types.sottocategoria = neutral_product.sottocategoria
                     AND NOT size_types.has_size
                    CROSS JOIN (VALUES ('logo piccolo'), ('logo standard'), ('logo grande')) AS size(key)
                    -- Non se Gemini ha guardato la foto e il logo non c'e' (lo scrive solo il negozio).
                    WHERE found.feature = 'con logo' AND NOT EXISTS (
                        SELECT 1 FROM catalog_product_features AS unseen WHERE unseen.product_id = found.product_id
                          AND unseen.feature = 'con logo' AND unseen.confidence = 'dal testo')
                ) AS found
                WHERE found.product_id = products.id
            ), ARRAY[]::text[]) AS features,
            -- Confidenza migliore di ogni caratteristica: "alta" (feed del negozio o cio' che si vede in
            -- foto), "buona" o "media" (prestazione vista solo in foto, come impermeabile). Stampa, ricamo,
            -- toppe e logo: "testo e foto" (negozio e foto), "alta" (solo foto), "non in foto" (solo negozio).
            COALESCE((
                SELECT jsonb_object_agg(best.feature, best.confidence)
                FROM (
                    SELECT found.feature,
                           CASE WHEN found.feature IN ('con stampa', 'ricamato', 'con applicazioni', 'con logo')
                                     AND bool_and(found.source = 'testo' OR found.confidence = 'dal testo')
                                     THEN 'non in foto'
                                -- Detto dal negozio e visto nella foto: la grafica piu' sicura.
                                WHEN found.feature IN ('con stampa', 'ricamato', 'con applicazioni', 'con logo')
                                     AND bool_or(found.source = 'testo' OR found.confidence = 'dal testo')
                                     AND bool_or(found.source <> 'testo' AND found.confidence IS DISTINCT FROM 'dal testo')
                                     THEN 'testo e foto'
                                WHEN bool_or(found.confidence = 'alta') THEN 'alta'
                                WHEN bool_or(found.confidence = 'buona') THEN 'buona'
                                WHEN bool_or(found.confidence = 'neutra') THEN 'neutra' ELSE 'media' END AS confidence
                    FROM (
                        SELECT found.product_id, found.feature, found.confidence, found.source
                        FROM catalog_product_features AS found
                        JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature AND vocabulary.enabled
                        WHERE vocabulary.kind = 'caratteristica'
                        UNION ALL
                        SELECT found.product_id, umbrella.key, found.confidence, found.source
                        FROM catalog_product_features AS found
                        JOIN feature_vocabulary AS child ON child.key = found.feature AND child.enabled
                        JOIN feature_vocabulary AS umbrella ON umbrella.enabled AND umbrella.kind = 'caratteristica'
                         AND found.feature = ANY(umbrella.contiene)
                        WHERE child.kind = 'caratteristica'
                        -- Articoli in cui la grandezza del logo non conta (logo_size_types): un logo vale sia
                        -- come piccolo sia come grande, cosi' compaiono in ogni caso.
                        -- "neutra": la grandezza non conta per l'articolo; chi la chiede lo vede dopo i sicuri.
                        UNION ALL
                        SELECT found.product_id, size.key, 'neutra', 'neutra'
                        FROM catalog_product_features AS found
                        JOIN catalog_products AS neutral_product ON neutral_product.id = found.product_id
                        JOIN logo_size_types AS size_types ON size_types.sottocategoria = neutral_product.sottocategoria
                         AND NOT size_types.has_size
                        CROSS JOIN (VALUES ('logo piccolo'), ('logo standard'), ('logo grande')) AS size(key)
                        WHERE found.feature = 'con logo' AND NOT EXISTS (
                            SELECT 1 FROM catalog_product_features AS unseen WHERE unseen.product_id = found.product_id
                              AND unseen.feature = 'con logo' AND unseen.confidence = 'dal testo')
                    ) AS found
                    WHERE found.product_id = products.id
                    GROUP BY found.feature
                ) AS best
            ), '{}'::jsonb) AS feature_confidence,
            COALESCE((
                SELECT array_agg(DISTINCT found.feature ORDER BY found.feature)
                FROM catalog_product_features AS found
                JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature AND vocabulary.enabled
                WHERE found.product_id = products.id AND vocabulary.kind = 'stile'
            ), ARRAY[]::text[]) AS styles,
            -- Occasioni d'uso (trekking, matrimonio...) lette da Gemini e controllate con i vettori.
            COALESCE((
                SELECT array_agg(DISTINCT found.feature ORDER BY found.feature)
                FROM catalog_product_features AS found
                JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature AND vocabulary.enabled
                WHERE found.product_id = products.id AND vocabulary.kind = 'occasione'
            ), ARRAY[]::text[]) AS occasions,
            -- Facce (catalog_facets.py): formalita', estetica e condizioni, ciascuna con piu'
            -- valori; facets ha la confidenza migliore di ogni valore ("alta", "buona" o "media").
            COALESCE((
                SELECT array_agg(DISTINCT found.value ORDER BY found.value)
                FROM catalog_product_facets AS found
                JOIN facet_vocabulary AS vocabulary
                  ON vocabulary.facet = found.facet AND vocabulary.key = found.value AND vocabulary.enabled
                WHERE found.product_id = products.id AND found.facet = 'formalita'
            ), ARRAY[]::text[]) AS formality,
            COALESCE((
                SELECT array_agg(DISTINCT found.value ORDER BY found.value)
                FROM catalog_product_facets AS found
                JOIN facet_vocabulary AS vocabulary
                  ON vocabulary.facet = found.facet AND vocabulary.key = found.value AND vocabulary.enabled
                WHERE found.product_id = products.id AND found.facet = 'estetica'
            ), ARRAY[]::text[]) AS aesthetics,
            COALESCE((
                SELECT array_agg(DISTINCT found.value ORDER BY found.value)
                FROM catalog_product_facets AS found
                JOIN facet_vocabulary AS vocabulary
                  ON vocabulary.facet = found.facet AND vocabulary.key = found.value AND vocabulary.enabled
                WHERE found.product_id = products.id AND found.facet = 'condizione'
            ), ARRAY[]::text[]) AS conditions,
            -- Nodi dell'albero delle occasioni (occasion_tree.py); sostituira' "occasions" nella fase 3.
            COALESCE((
                SELECT array_agg(DISTINCT found.value ORDER BY found.value)
                FROM catalog_product_facets AS found
                JOIN facet_vocabulary AS vocabulary
                  ON vocabulary.facet = found.facet AND vocabulary.key = found.value AND vocabulary.enabled
                WHERE found.product_id = products.id AND found.facet = 'occasione'
            ), ARRAY[]::text[]) AS occasion_nodes,
            COALESCE((
                SELECT jsonb_object_agg(per_facet.facet, per_facet.found_values)
                FROM (
                    SELECT best.facet, jsonb_object_agg(best.value, best.confidence) AS found_values
                    FROM (
                        SELECT found.facet, found.value,
                               CASE WHEN bool_or(found.confidence = 'alta') THEN 'alta'
                                    WHEN bool_or(found.confidence = 'buona') THEN 'buona' ELSE 'media' END AS confidence
                        FROM catalog_product_facets AS found
                        JOIN facet_vocabulary AS vocabulary
                          ON vocabulary.facet = found.facet AND vocabulary.key = found.value AND vocabulary.enabled
                        WHERE found.product_id = products.id
                        GROUP BY found.facet, found.value
                    ) AS best
                    GROUP BY best.facet
                ) AS per_facet
            ), '{}'::jsonb) AS facets,
            offers.price,
            offers.sale_price,
            CASE WHEN offers.availability THEN 1 ELSE 0 END AS availability,
            'nuovo' AS condizione,
            offers.advertiser_name AS merchant,
            offers.image_link,
            offers.merchant_deep_link,
            offers.advertiser_id,
            offers.source_product_id AS merchant_product_id,
            offers.aw_deep_link,
            offers.currency,
            'awin' AS source,
            offers.last_seen_at AS source_updated_at
        FROM merchant_offers AS offers
        JOIN product_variants AS variants ON variants.id = offers.variant_id
        LEFT JOIN product_color_variants AS color_variants ON color_variants.id = variants.color_variant_id
        JOIN catalog_products AS products ON products.id = variants.product_id
    """)
    if conn.execute("SELECT to_regclass(current_schema() || '.offer_visual_enrichments') IS NOT NULL").fetchone()[0]:
        from trovai_pipeline.visual_enrichment import create_enriched_view

        create_enriched_view(conn)
    # Migrazione innocua dei primi dati gia importati prima dell'aggiunta della descrizione.
    conn.execute("""
        UPDATE catalog_products AS products
        SET description = legacy.description
        FROM product_variants AS variants
        JOIN merchant_offers AS offers ON offers.variant_id = variants.id
        JOIN prodotti AS legacy
          ON legacy.advertiser_id = offers.advertiser_id
         AND legacy.source_product_id = offers.source_product_id
        WHERE products.id = variants.product_id
          AND products.description IS NULL
          AND legacy.description IS NOT NULL
    """)


class CatalogRebuild:
    """Ricostruzione completa del catalogo che conserva gli ID.

    Ogni prodotto viene rielaborato da zero con le regole attuali (valori e
    raggruppamenti non ereditano nulla dalle importazioni precedenti), ma le
    righe gia' esistenti vengono riscritte invece di essere cancellate:
    - un'offerta (negozio + codice prodotto) tiene sempre il suo ID;
    - prodotto, colorazione e variante riprendono l'ID che l'offerta aveva prima,
      anche se le regole nuove ne cambiano titolo o chiave di raggruppamento;
    - i dati collegati (tag visivi, immagini, feedback) restano agganciati.
    Alla fine si cancellano solo le righe non piu' usate.
    """

    def __init__(self, conn) -> None:
        self.claimed: dict[str, set[int]] = {"catalog_products": set(), "product_color_variants": set(), "product_variants": set()}
        self.previous: dict[tuple[int, str], tuple[int, int | None, int]] = {
            (int(row[0]), str(row[1])): (row[2], row[3], row[4])
            for row in conn.execute("""
                SELECT offers.advertiser_id, offers.source_product_id, variants.product_id,
                       variants.color_variant_id, variants.id
                FROM merchant_offers AS offers JOIN product_variants AS variants ON variants.id = offers.variant_id
            """).fetchall()
        }

    def previous_id(self, product: CleanProduct, level: int) -> int | None:
        ids = self.previous.get((int(product.advertiser_id), str(product.source_product_id)))
        return ids[level] if ids else None

    def accepts(self, table: str, row_id: int | None) -> bool:
        """Un raggruppamento trovato vale solo se gia' scritto in questa ricostruzione."""
        return row_id is not None and row_id in self.claimed[table]

    def claim(self, conn, table: str, key_column: str, key: str, previous_id: int | None,
              values: dict) -> int | None:
        """Riscrive per intero una riga non ancora usata in questa ricostruzione.

        Restituisce l'ID riscritto, oppure None se la riga con quella chiave e'
        gia' stata scritta da un'altra offerta (si unisce con l'upsert normale) o
        se non c'e' una riga da riprendere (si inserisce una riga nuova).
        """
        row = conn.execute(f"SELECT id FROM {table} WHERE {key_column} = ?", (key,)).fetchone()
        if row and row[0] in self.claimed[table]:
            return None
        target = row[0] if row else None
        if target is None and previous_id is not None and previous_id not in self.claimed[table]:
            if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (previous_id,)).fetchone():
                target = previous_id
        if target is None:
            return None
        assignments = ", ".join(f"{column} = ?" for column in (key_column, *values))
        conn.execute(f"UPDATE {table} SET {assignments} WHERE id = ?", (key, *values.values(), target))
        self.claimed[table].add(target)
        return target

    def remove_unused(self, conn, run_id: str) -> None:
        conn.execute("DELETE FROM merchant_offers WHERE last_seen_run IS DISTINCT FROM ?", (run_id,))
        conn.execute("""DELETE FROM product_variants AS variants
                        WHERE NOT EXISTS (SELECT 1 FROM merchant_offers AS offers WHERE offers.variant_id = variants.id)""")
        conn.execute("""DELETE FROM product_color_variants AS colors
                        WHERE NOT EXISTS (SELECT 1 FROM product_variants AS variants WHERE variants.color_variant_id = colors.id)""")
        conn.execute("""DELETE FROM catalog_products AS products
                        WHERE NOT EXISTS (SELECT 1 FROM product_variants AS variants WHERE variants.product_id = products.id)""")


def clear_normalized_catalog(conn) -> None:
    """Usare solo per ricreare deliberatamente il catalogo di test."""
    conn.execute("DELETE FROM merchant_offers")
    conn.execute("DELETE FROM product_variants")
    conn.execute("DELETE FROM product_color_variants")
    conn.execute("DELETE FROM catalog_products")


def _upsert_product(conn, product: CleanProduct, rebuild: CatalogRebuild | None = None) -> int:
    # EAN e MPN sono identificatori verificabili: permettono di unire offerte
    # tra merchant senza affidarsi a descrizioni solo "simili".
    if product.ean:
        existing = conn.execute(
            "SELECT product_id FROM product_variants WHERE ean = ?", (product.ean,)
        ).fetchone()
        if existing and (rebuild is None or rebuild.accepts("catalog_products", existing[0])):
            return existing[0]
    # Stesso modello ma genere o tipo di capo diverso (versione "Woman" e
    # versione senza indicazione; gilet e giacca della stessa linea) = prodotti
    # distinti: altrimenti genere e categoria di una variante passavano a tutte.
    if product.extracted_model:
        existing = conn.execute(
            "SELECT id FROM catalog_products WHERE model_code = ? AND COALESCE(brand, '') = COALESCE(?, '')"
            " AND COALESCE(gender, '') = COALESCE(?, '') AND COALESCE(sottocategoria, '') = COALESCE(?, '')",
            (product.extracted_model, product.brand, product.gender, product.sottocategoria),
        ).fetchone()
        if existing and (rebuild is None or rebuild.accepts("catalog_products", existing[0])):
            return existing[0]
    if product.model_title and product.model_match_confidence == "high":
        existing = conn.execute(
            "SELECT id FROM catalog_products WHERE model_title = ? AND COALESCE(brand, '') = COALESCE(?, '')"
            " AND model_match_confidence = 'high' AND COALESCE(gender, '') = COALESCE(?, '')"
            " AND COALESCE(sottocategoria, '') = COALESCE(?, '')",
            (product.model_title, product.brand, product.gender, product.sottocategoria),
        ).fetchone()
        if existing and (rebuild is None or rebuild.accepts("catalog_products", existing[0])):
            return existing[0]

    family = _family_title(product)
    product_key = _digest(
        f"mpn:{product.brand or ''}|{product.extracted_model}|{product.gender or ''}|{product.sottocategoria or ''}"
        if product.extracted_model
        else f"gemini-model:{product.brand or ''}|{product.model_title}|{product.gender or ''}|{product.sottocategoria or ''}"
        if product.model_title and product.model_match_confidence == "high"
        else f"merchant:{product.advertiser_id}|{product.brand or ''}|{family}"
    )
    # Il padre rappresenta soltanto il modello: colori e taglie appartengono
    # ai livelli figli. La marca viene aggiunta qui solo se il feed/Gemini
    # l'ha identificata con evidenza, mai come semplice nome del negozio.
    model_name = faithful_model_name(product)
    # La marca non entra nel titolo: la scheda prodotto la mostra gia' sopra.
    canonical_title = display_title(model_name, product.source_title, product.sottocategoria, product.gender) or model_name
    if rebuild is not None:
        claimed = rebuild.claim(conn, "catalog_products", "product_key", product_key, rebuild.previous_id(product, 0), {
            "brand": product.brand, "canonical_title": canonical_title, "source_title": product.source_title,
            "clean_title": product.clean_title, "description": product.description, "product_type": product.product_type,
            "sottocategoria": product.sottocategoria, "gender": product.gender, "age_group": product.age_group,
            "model_code": product.extracted_model, "model_title": product.model_title,
            "model_match_confidence": product.model_match_confidence, "match_method": "merchant_title",
            "updated_at": datetime.now(timezone.utc),
        })
        if claimed is not None:
            return claimed
    row = conn.execute("""
        INSERT INTO catalog_products (
            product_key, brand, canonical_title, source_title, clean_title, description, product_type,
            sottocategoria, gender, age_group, model_code, model_title,
            model_match_confidence, match_method, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'merchant_title', ?)
        ON CONFLICT(product_key) DO UPDATE SET
            -- Un valore vuoto non cancella mai un arricchimento gia' salvato.
            brand=COALESCE(excluded.brand, catalog_products.brand),
            canonical_title=excluded.canonical_title,
            source_title=excluded.source_title,
            clean_title=excluded.clean_title,
            description=COALESCE(excluded.description, catalog_products.description),
            product_type=COALESCE(excluded.product_type, catalog_products.product_type),
            sottocategoria=COALESCE(excluded.sottocategoria, catalog_products.sottocategoria),
            gender=COALESCE(excluded.gender, catalog_products.gender),
            age_group=COALESCE(excluded.age_group, catalog_products.age_group),
            model_code=COALESCE(excluded.model_code, catalog_products.model_code),
            model_title=COALESCE(excluded.model_title, catalog_products.model_title),
            model_match_confidence=COALESCE(excluded.model_match_confidence, catalog_products.model_match_confidence),
            updated_at=excluded.updated_at
        RETURNING id
    """, (
        product_key, product.brand, canonical_title, product.source_title, product.clean_title, product.description,
        product.product_type, product.sottocategoria, product.gender,
        product.age_group, product.extracted_model, product.model_title,
        product.model_match_confidence, datetime.now(timezone.utc),
    )).fetchone()
    if rebuild is not None:
        rebuild.claimed["catalog_products"].add(row[0])
    return row[0]


def _upsert_color_variant(conn, product_id: int, product: CleanProduct, rebuild: CatalogRebuild | None = None) -> int:
    """Livello 2: una colorazione/modello commerciale sotto il prodotto padre."""
    color_key = (product.color or "non_specificato").strip().lower()
    model_title = faithful_model_name(product)
    colorway_title = f"{model_title} {product.colorway_name}".strip() if product.colorway_name else model_title
    color_variant_key = _digest(
        f"product:{product_id}|color:{color_key}|mpn:{product.extracted_model or ''}|colorway:{product.colorway_name or ''}"
    )
    if rebuild is not None:
        claimed = rebuild.claim(conn, "product_color_variants", "color_variant_key", color_variant_key,
                                rebuild.previous_id(product, 1), {
                                    "product_id": product_id, "color_label": product.color, "colorway_title": colorway_title,
                                    "model_code": product.extracted_model, "image_link": product.image_link,
                                    "updated_at": datetime.now(timezone.utc)})
        if claimed is not None:
            return claimed
    row = conn.execute("""
        INSERT INTO product_color_variants (
            product_id, color_variant_key, color_label, colorway_title,
            model_code, image_link, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(color_variant_key) DO UPDATE SET
            color_label=COALESCE(excluded.color_label, product_color_variants.color_label),
            colorway_title=excluded.colorway_title,
            model_code=excluded.model_code, image_link=excluded.image_link,
            updated_at=excluded.updated_at
        RETURNING id
    """, (
        product_id, color_variant_key, product.color, colorway_title,
        product.extracted_model, product.image_link, datetime.now(timezone.utc),
    )).fetchone()
    if rebuild is not None:
        rebuild.claimed["product_color_variants"].add(row[0])
    return row[0]


def _feed_shade(product: CleanProduct) -> tuple[str | None, str | None]:
    """Nome e sfumatura del negozio, solo se riguardano il colore finale del prodotto
    (Gemini o la colorazione possono averlo cambiato dopo la lettura del feed)."""
    if not product.color or not (product.color_name or product.color_shade):
        return None, None
    from trovai_pipeline.feed_cleaner import _SHADE_NAME_RULES

    if product.color_name and not any(f == product.color_name and base == product.color
                                      for f, base, *_ in _SHADE_NAME_RULES):
        return None, None
    return product.color_name, product.color_shade


def _upsert_variant(conn, product_id: int, color_variant_id: int, product: CleanProduct,
                    rebuild: CatalogRebuild | None = None) -> int:
    variant_key = f"ean:{product.ean}" if product.ean else _digest(
        f"product:{product_id}|color_variant:{color_variant_id}|size:{product.size or ''}|material:{product.material or ''}"
    )
    if rebuild is not None:
        claimed = rebuild.claim(conn, "product_variants", "variant_key", variant_key, rebuild.previous_id(product, 2), {
            "product_id": product_id, "color_variant_id": color_variant_id, "ean": product.ean, "size": product.size,
            "color": product.color, "material": product.material, "enrichment_quality": product.data_quality,
            "color_name": _feed_shade(product)[0], "color_shade": _feed_shade(product)[1],
            "updated_at": datetime.now(timezone.utc)})
        if claimed is not None:
            return claimed
    row = conn.execute("""
        INSERT INTO product_variants (
            product_id, color_variant_id, variant_key, ean, size, color, material,
            enrichment_quality, color_name, color_shade, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(variant_key) DO UPDATE SET
            product_id=excluded.product_id, color_variant_id=excluded.color_variant_id,
            ean=COALESCE(excluded.ean, product_variants.ean),
            size=COALESCE(excluded.size, product_variants.size),
            color=COALESCE(excluded.color, product_variants.color),
            material=COALESCE(excluded.material, product_variants.material),
            enrichment_quality=excluded.enrichment_quality,
            color_name=excluded.color_name, color_shade=excluded.color_shade, updated_at=excluded.updated_at
        RETURNING id
    """, (
        product_id, color_variant_id, variant_key, product.ean, product.size, product.color,
        product.material, product.data_quality, *_feed_shade(product), datetime.now(timezone.utc),
    )).fetchone()
    if rebuild is not None:
        rebuild.claimed["product_variants"].add(row[0])
    return row[0]


# Stessa regola di feed_cleaner.canonical_ean, in SQL: 12 cifre -> zero davanti; 14 cifre
# che iniziano con zero -> senza quello zero.
_CANONICAL_EAN_SQL = """CASE WHEN {col} ~ '^[0-9]{{12}}$' THEN '0' || {col}
    WHEN {col} ~ '^0[0-9]{{13}}$' THEN substr({col}, 2) ELSE {col} END"""
_NOT_CANONICAL_SQL = "({col} ~ '^[0-9]{{12}}$' OR {col} ~ '^0[0-9]{{13}}$')"


def canonicalize_stored_eans(conn) -> None:
    """Porta i codici gia' salvati al formato unico a 13 cifre, senza cambiare gli ID.

    Le righe restano le stesse (stesso id di offerte, varianti e prodotti): cambia solo
    la scritta del codice ("ean:889589132292" -> "ean:0889589132292"). Se esiste gia' una
    variante con il codice nel formato unico (stesso articolo arrivato nei due formati),
    le offerte passano a quella. Non fa nulla se i codici sono gia' nel formato unico.
    """
    variant_ean = _CANONICAL_EAN_SQL.format(col="variants.ean")
    # Stesso articolo gia' presente nei due formati: le offerte vanno sulla variante giusta.
    conn.execute(f"""
        UPDATE merchant_offers AS offers SET variant_id = target.id
        FROM product_variants AS variants
        JOIN product_variants AS target ON target.variant_key = 'ean:' || {variant_ean}
        WHERE offers.variant_id = variants.id AND {_NOT_CANONICAL_SQL.format(col="variants.ean")}
          AND target.id <> variants.id
    """)
    conn.execute(f"""
        UPDATE product_variants AS variants
        SET ean = {variant_ean},
            variant_key = CASE WHEN variants.variant_key = 'ean:' || variants.ean
                               THEN 'ean:' || {variant_ean} ELSE variants.variant_key END,
            updated_at = CURRENT_TIMESTAMP
        WHERE {_NOT_CANONICAL_SQL.format(col="variants.ean")}
          AND NOT EXISTS (SELECT 1 FROM product_variants AS other
                          WHERE other.id <> variants.id
                            AND (other.ean = {variant_ean} OR other.variant_key = 'ean:' || {variant_ean}))
    """)
    conn.execute(f"""
        UPDATE merchant_offers SET ean = {_CANONICAL_EAN_SQL.format(col="ean")}
        WHERE {_NOT_CANONICAL_SQL.format(col="ean")}
    """)
    # Tabella storica dei prodotti puliti: la chiave negozio:EAN segue lo stesso formato.
    prodotti_ean = _CANONICAL_EAN_SQL.format(col="prodotti.ean")
    conn.execute(f"""
        UPDATE prodotti
        SET sku = CASE WHEN prodotti.sku = prodotti.advertiser_id || ':' || prodotti.ean
                       THEN prodotti.advertiser_id || ':' || {prodotti_ean} ELSE prodotti.sku END,
            ean = {prodotti_ean}
        WHERE {_NOT_CANONICAL_SQL.format(col="prodotti.ean")}
          AND NOT EXISTS (SELECT 1 FROM prodotti AS other
                          WHERE other.sku = prodotti.advertiser_id || ':' || {prodotti_ean})
    """)


def attach_ean_to_variant(conn, offer_id: int, ean: str | None) -> None:
    """Un EAN comparso dopo non crea un nuovo prodotto: completa la variante esistente.

    Si aggiorna solo se la variante dell'offerta non ha ancora un EAN e se nessun
    altra variante lo usa gia' (in quel caso ci pensa la normale unione per EAN).
    """
    if not ean:
        return
    conn.execute("""
        UPDATE product_variants AS variants
        SET ean = ?, variant_key = 'ean:' || ?, updated_at = CURRENT_TIMESTAMP
        FROM merchant_offers AS offers
        WHERE offers.id = ? AND variants.id = offers.variant_id AND variants.ean IS NULL
          AND NOT EXISTS (SELECT 1 FROM product_variants AS other WHERE other.ean = ?)
    """, (ean, ean, offer_id, ean))


_OFFER_FIELDS = """
    variant_id, advertiser_id, advertiser_name, source_product_id, ean,
    merchant_deep_link, aw_deep_link, image_link, price, sale_price,
    currency, availability, semantic_hash, operational_hash,
    first_seen_at, last_seen_at, last_seen_run, unavailable_since
"""


def upsert_normalized_catalog(conn, products: Iterable[CleanProduct], run_id: str | None = None,
                              rebuild: CatalogRebuild | None = None) -> None:
    """Scrive prodotto, colorazione, variante e offerta (offerte separate per negozio).

    Se il confronto incrementale ha gia' trovato l'offerta (``product.offer_id``)
    la aggiorna per ID: cosi' un EAN aggiunto dopo, o una riga tecnica duplicata
    con lo stesso EAN, non generano offerte doppie.
    """
    now = datetime.now(timezone.utc)
    for product in products:
        if product.offer_id is not None:
            attach_ean_to_variant(conn, product.offer_id, product.ean)
        product_id = _upsert_product(conn, product, rebuild)
        color_variant_id = _upsert_color_variant(conn, product_id, product, rebuild)
        variant_id = _upsert_variant(conn, product_id, color_variant_id, product, rebuild)
        values = (
            variant_id, product.advertiser_name, product.ean, product.merchant_deep_link,
            product.aw_deep_link, product.image_link, product.price, product.sale_price,
            product.currency, product.content_hash, product.operational_hash, now, run_id,
            product.color, *_feed_shade(product), list(product.feed_colors) or None,
            list(product.extra_image_links),
        )
        if product.offer_id is not None:
            conn.execute("""
                UPDATE merchant_offers SET
                    variant_id = ?, advertiser_name = ?, ean = COALESCE(?, ean),
                    merchant_deep_link = ?, aw_deep_link = ?, image_link = ?,
                    price = ?, sale_price = ?, currency = ?, availability = TRUE,
                    semantic_hash = ?, operational_hash = ?, last_seen_at = ?,
                    last_seen_run = ?, unavailable_since = NULL,
                    offer_color = ?, offer_color_name = ?, offer_color_shade = ?, feed_colors = CAST(? AS TEXT[]),
                    extra_image_links = CAST(? AS TEXT[])
                WHERE id = ?
            """, values + (product.offer_id,))
            continue
        conn.execute(f"""
            INSERT INTO merchant_offers ({_OFFER_FIELDS}, offer_color, offer_color_name, offer_color_shade, feed_colors,
                                         extra_image_links)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, TRUE, ?, ?, ?, ?, ?, NULL, ?, ?, ?, CAST(? AS TEXT[]), CAST(? AS TEXT[]))
            ON CONFLICT(advertiser_id, source_product_id) DO UPDATE SET
                variant_id=excluded.variant_id, advertiser_name=excluded.advertiser_name,
                ean=COALESCE(excluded.ean, merchant_offers.ean),
                merchant_deep_link=excluded.merchant_deep_link, aw_deep_link=excluded.aw_deep_link,
                image_link=excluded.image_link, price=excluded.price,
                sale_price=excluded.sale_price, currency=excluded.currency,
                availability=TRUE, semantic_hash=excluded.semantic_hash,
                operational_hash=excluded.operational_hash,
                last_seen_at=excluded.last_seen_at, last_seen_run=excluded.last_seen_run,
                unavailable_since=NULL,
                offer_color=excluded.offer_color,
                offer_color_name=excluded.offer_color_name, offer_color_shade=excluded.offer_color_shade,
                feed_colors=excluded.feed_colors, extra_image_links=excluded.extra_image_links
        """, (
            variant_id, product.advertiser_id, product.advertiser_name, product.source_product_id,
            product.ean, product.merchant_deep_link, product.aw_deep_link, product.image_link,
            product.price, product.sale_price, product.currency, product.content_hash,
            product.operational_hash, now, now, run_id, product.color, *_feed_shade(product),
            list(product.feed_colors) or None, list(product.extra_image_links),
        ))


def mark_offer_unavailable(conn, advertiser_id: int, source_product_id: str, run_id: str | None = None) -> int:
    """Esaurito nel feed: resta nel database (con dati IA) ma non e' acquistabile.

    Restituisce 1 se l'offerta era attiva ed e' stata disattivata adesso.
    """
    cursor = conn.execute("""
        UPDATE merchant_offers
        SET availability = FALSE, unavailable_since = CURRENT_TIMESTAMP
        WHERE advertiser_id = ? AND source_product_id = ? AND availability
    """, (advertiser_id, source_product_id))
    deactivated = max(cursor.rowcount or 0, 0)
    if run_id:
        # Visto in questa importazione: non va contato tra gli "assenti".
        conn.execute(
            "UPDATE merchant_offers SET last_seen_run = ?, last_seen_at = CURRENT_TIMESTAMP WHERE advertiser_id = ? AND source_product_id = ?",
            (run_id, advertiser_id, source_product_id),
        )
    return deactivated


def count_missing_offers(conn, advertiser_id: int, run_id: str) -> tuple[int, int]:
    """(offerte attive non viste in questa importazione, offerte viste)."""
    row = conn.execute("""
        SELECT
            COUNT(*) FILTER (WHERE availability AND last_seen_run IS DISTINCT FROM ?),
            COUNT(*) FILTER (WHERE last_seen_run = ?)
        FROM merchant_offers WHERE advertiser_id = ?
    """, (run_id, run_id, advertiser_id)).fetchone()
    return int(row[0]), int(row[1])


def mark_missing_offers_unavailable(conn, advertiser_id: int, run_id: str) -> int:
    cursor = conn.execute("""
        UPDATE merchant_offers
        SET availability = FALSE, unavailable_since = COALESCE(unavailable_since, CURRENT_TIMESTAMP)
        WHERE advertiser_id = ? AND availability AND last_seen_run IS DISTINCT FROM ?
    """, (advertiser_id, run_id))
    return max(cursor.rowcount or 0, 0)
