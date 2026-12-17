"""Pulizia incrementale e arricchimento mirato dei feed Awin."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Iterable, Mapping, Optional

from google import genai  # noqa: F401  (i test sostituiscono genai.Client)
from google.genai import types

from trovai_pipeline.gemini import gemini_client


# Incrementare questa versione fa riesaminare la semantica del prodotto quando
# il feed viene risincronizzato: una correzione delle regole non deve restare
# nascosta nella cache di arricchimento Gemini.
NORMALIZATION_VERSION = "2026-10-23f"
PRODUCT_TYPES = {"abbigliamento", "scarpe", "accessori", "altro"}
MARKETING_PHRASES = (
    "spedizione gratuita", "spedizione gratis", "best seller", "best-seller",
    "garanzia italia", "in offerta", "promo", "promozione", "offerta",
    "sconto", "gratis", "novita",
)

_CATEGORY_RULES = (
    ("scarpe", "air jordan", "jordan", "sneakers", "sneaker", "stivali", "sandali", "mocassini", "loafer", "ciabatte", "scarpa", "footwear"),
    ("accessori", "borsa", "zaino", "cappello", "berretto", "cintura", "portafoglio", "occhiali", "sciarpa", "guanti", "gioiello", "orecchini", "collana", "bracciale", "accessory", "accessories"),
    ("abbigliamento", "apparel", "clothing", "felpa", "t-shirt", "t shirt", "maglietta", "pantaloni", "jeans", "giacca", "cappotto", "camicia", "abito", "gonna", "shorts", "pantaloncini", "maglione", "cardigan", "polo", "body", "leggings", "top", "tuta", "costume", "intimo", "calze", "pigiama"),
)
_SUBCATEGORY_RULES = (
    ("sneakers", "air jordan", "jordan"),
    ("felpe", "felpa", "hoodie", "sweatshirt"), ("magliette", "t-shirt", "t shirt", "maglietta", "tee"),
    ("top", "top", "canotta", "tank top", "crop top"), ("polo", "polo"),
    ("pantaloni", "pantaloni", "pantalone", "trousers", "jogger", "chino"), ("jeans", "jeans"), ("leggings", "leggings", "legging"),
    ("giacche", "giacca", "jacket", "bomber", "blazer"), ("cappotti", "cappotto", "coat", "piumino", "parka"),
    ("camicie", "camicia", "shirt", "blusa"), ("abiti", "abito", "dress", "vestito"), ("gonne", "gonna", "skirt"),
    ("pantaloncini", "shorts", "pantaloncini"), ("tute", "tuta", "tracksuit", "jumpsuit"), ("costumi", "costume", "swimwear", "bikini"),
    ("intimo", "intimo", "lingerie", "bra", "slip", "brief"), ("calze", "calze", "socks"), ("pigiami", "pigiama", "pyjama"),
    ("maglioni", "maglione", "maglioni", "sweater", "knit", "knitwear", "pullover", "dolcevita", "turtleneck"),
    ("cardigan", "cardigan"), ("gilet", "gilet", "smanicato", "vest"),
    ("sneakers", "sneaker", "sneakers"),
    ("stivali", "stivali", "stivale", "stivaletti", "stivaletto", "boots", "boot", "chukka", "anfibi", "polacchine", "hiker", "trekker"),
    ("sandali", "sandali", "sandalo", "sandals"),
    # Zoccoli, sabot e mule non sono sneakers anche se hanno la suola in gomma.
    ("ciabatte", "ciabatte", "ciabatta", "clog", "clogs", "zoccoli", "zoccolo", "sabot", "mule", "mules", "slide", "slides",
     "pantofole", "pantofola", "slipper", "slippers", "infradito"),
    ("mocassini", "mocassini", "mocassino", "loafer", "loafers", "moccasin", "moc"),
    ("ballerine", "ballerine", "ballerina", "ballet", "ballet flat", "ballet flats"),
    ("scarpe da barca", "scarpe da barca", "scarpa da barca", "boat shoe", "boat shoes", "deck shoes"),
    ("scarpe", "scarpe", "scarpa"),
    ("valigie", "valigia", "valigie", "trolley", "suitcase", "luggage", "carry on", "bagaglio a mano"),
    ("borse", "borsa", "bag"), ("zaini", "zaino", "backpack"), ("cappelli", "cappello", "berretto", "cap", "beanie"),
    ("cinture", "cintura", "belt"), ("portafogli", "portafoglio", "wallet"), ("occhiali", "occhiali", "occhiale", "occhiali da sole", "occhiale da sole", "eyewear", "glasses", "sunglasses"),
    ("gioielli", "gioiello", "jewellery", "jewelry", "orecchini", "collana", "bracciale", "anello"),
)
_ALLOWED_SUBCATEGORIES = frozenset(rule[0] for rule in _SUBCATEGORY_RULES)
# Alcuni negozi antepongono "Sneakers" o "Scarpe" a ogni calzatura ("Sneakers
# Euro Hiker Mid Lace Up Boot"): se piu' avanti il titolo indica un tipo
# preciso, vince quello.
_GENERIC_FOOTWEAR = frozenset({"sneakers", "scarpe"})
_SPECIFIC_FOOTWEAR_RULES = tuple(
    rule for rule in _SUBCATEGORY_RULES
    if rule[0] in {"stivali", "ciabatte", "mocassini", "ballerine", "sandali", "scarpe da barca"}
)
_SUBCATEGORY_PRODUCT_TYPES = {
    "sneakers": "scarpe", "stivali": "scarpe", "sandali": "scarpe", "scarpe": "scarpe",
    "ciabatte": "scarpe", "mocassini": "scarpe", "ballerine": "scarpe", "scarpe da barca": "scarpe",
    "borse": "accessori", "zaini": "accessori", "cappelli": "accessori", "valigie": "accessori",
    "cinture": "accessori", "portafogli": "accessori", "occhiali": "accessori", "gioielli": "accessori",
}
# Anche forme femminili e plurali ("borsa nera", "sneakers bianche"): prima
# restavano nel titolo visibile e non venivano riconosciute come colore.
_COLOR_RULES = (("nero", "nero", "nera", "neri", "nere", "black", "blacked out", "all black", "triple black", "total black"), ("bianco", "bianco", "bianca", "bianchi", "bianche", "white", "all white", "triple white", "total white"), ("grigio", "grigio", "grigia", "grigi", "grigie", "grey", "gray", "greige", "antracite", "anthracite", "charcoal", "argento", "argentato", "argentata", "silver"), ("blu", "blu", "blue", "navy", "azzurro", "azzurra", "azzurri", "azzurre", "celeste", "indaco", "indigo", "cobalto"), ("rosso", "rosso", "rossa", "rossi", "rosse", "red", "bordeaux", "borgogna", "burgundy", "maroon"), ("verde", "verde", "verdi", "green", "militare", "army", "oliva", "olive"), ("giallo", "giallo", "gialla", "gialli", "gialle", "yellow", "oro", "dorato", "dorata", "gold"), ("rosa", "rosa", "pink", "fucsia", "fuchsia"), ("viola", "viola", "purple", "lilla", "lilac", "lavanda", "lavender"), ("arancione", "arancione", "orange"), ("marrone", "marrone", "brown", "havana", "tortoise", "tartaruga", "tartarugato", "tartarugata"), ("beige", "beige", "cream", "panna", "avorio", "ivory", "ecru", "camel", "sabbia", "sand", "taupe"), ("multicolore", "multicolore", "multicolor", "multi colour"))
# Modificatori di colore. In inglese precedono il colore ("Dark Grey", "Medium
# Brown"), in italiano lo seguono ("Blu Scuro"). Distinguere la lingua evita di
# leggere come colore la misura di "Duffel Medium Nera" (misura + colore).
_COLOR_MODIFIERS_EN = r"(?:dark|light|deep|medium|pale|bright|dk)"
_COLOR_MODIFIERS_IT = r"(?:scuro|scura|scuri|scure|chiaro|chiara|chiari|chiare)"
_COLOR_MODIFIERS = rf"(?:{_COLOR_MODIFIERS_EN[3:-1]}|{_COLOR_MODIFIERS_IT[3:-1]})"
_ENGLISH_COLOR_TERMS = (
    "black", "white", "grey", "gray", "greige", "anthracite", "charcoal", "silver", "blue", "navy", "indigo",
    "red", "burgundy", "maroon", "green", "army", "olive", "yellow", "gold", "pink", "fuchsia", "purple",
    "lilac", "lavender", "orange", "brown", "beige", "cream", "ivory", "ecru", "camel", "sand", "taupe",
)
_ENGLISH_COLOR_PATTERN = "|".join(sorted(_ENGLISH_COLOR_TERMS, key=len, reverse=True))
_ALL_COLOR_PATTERN = "|".join(sorted((re.escape(term) for _, *terms in _COLOR_RULES for term in terms), key=len, reverse=True))
_COLOR_WITH_MODIFIERS = re.compile(
    rf"(?i)(?<!\w)(?:{_COLOR_MODIFIERS_EN}\s+(?=(?:{_ENGLISH_COLOR_PATTERN})(?!\w)))?(?:{_ALL_COLOR_PATTERN})"
    rf"(?:\s+(?:{_COLOR_MODIFIERS_IT}|melange|mélange))?(?!\w)"
)
_COLOR_TERMS_PATTERN = "|".join(sorted((re.escape(term) for _, *terms in _COLOR_RULES for term in terms), key=len, reverse=True))


def _within_one_letter(a: str, b: str) -> bool:
    """Due parole uguali salvo una lettera aggiunta, tolta o cambiata."""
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


_COLOR_TERMS = tuple(term for _, *terms in _COLOR_RULES for term in terms if " " not in term)


def _strip_misspelled_colors(text: str) -> str:
    """"Dark Brow", "Light Gery": dopo un modificatore di colore, una parola che
    differisce di una sola lettera da un colore e' quel colore scritto male."""
    def replace(match: re.Match) -> str:
        word = match.group(2).lower()
        if word in _COLOR_TERMS:
            return match.group(0)  # colore scritto bene: lo gestisce la regola normale
        if len(word) >= 4 and any(_within_one_letter(word, term) for term in _ENGLISH_COLOR_TERMS if len(term) >= 4):
            return " "
        return match.group(0)
    return re.sub(rf"(?i)(?<!\w)({_COLOR_MODIFIERS_EN})\s+([a-z]+)(?!\w)", replace, text)


# Misure di borse, zaini e accessori: fanno parte del nome quando l'articolo
# non ha una taglia vera ("Duffel Small" e "Duffel Medium" sono articoli diversi).
_CAPACITY_WORDS = r"(?:extra\s+small|extra\s+large|small|medium|large|mini|maxi|xs|xl)"


def _model_tokens(text: Optional[str]) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalized_text(text) or "")


_GARMENT_TERMS = frozenset(word for _, *terms in _SUBCATEGORY_RULES for term in terms for word in term.split())
# Forme italiane del nome di ogni sottocategoria (stessa radice del nome):
# "maglione", "ciabatta", "cardigan". "Bomber" o "hoodie" sono sottotipi.
_ITALIAN_NOUN_TERMS = frozenset(
    word for key, *terms in _SUBCATEGORY_RULES for term in terms for word in term.split()
    if word[:5] == key.split()[0][:5]
)


def protect_model_words(model_title: Optional[str], feed_title: Optional[str],
                        colorway: Optional[str] = None) -> Optional[str]:
    """Il nome del modello di Gemini e' accettato solo se:
    1. usa parole del titolo del feed (o nomi di capo), mai della descrizione o
       inventate ("Label Ribbed Ls Knit" da una descrizione -> rifiutato);
    2. toglie dal titolo solo parole della colorazione, sigle di una lettera o
       nomi di capo: se toglie altro ("Crewneck David" -> "Crewneck") ha perso
       una parte del nome e si usa il titolo del feed.
    Il titolo del feed e' gia' ripulito da marca, colori, taglie e materiali."""
    if not model_title or not feed_title:
        return model_title
    feed_tokens = _model_tokens(feed_title)
    model_tokens = _model_tokens(model_title)
    allowed = set(feed_tokens) | _GARMENT_TERMS
    if any(token not in allowed for token in model_tokens):
        return feed_title
    colorway_tokens = set(_model_tokens(colorway))
    dropped = [token for token in feed_tokens if token not in model_tokens and token not in colorway_tokens]
    if any(len(token) > 1 and token not in _GARMENT_TERMS for token in dropped):
        return feed_title
    # Il tipo di capo scritto dal negozio ("Bomber", "Hoodie") resta sempre:
    # Gemini a volte lo toglie e a volte no, e i titoli della stessa linea
    # uscivano diversi ("Giacca CWU 45" accanto a "Giacca Bomber CWU 45").
    # Il nome italiano del capo ("Maglione", "Cardigan") invece si puo' togliere:
    # il titolo per l'utente lo rimette sempre davanti, nella forma standard.
    if any(len(token) > 1 and token in _GARMENT_TERMS and token not in _ITALIAN_NOUN_TERMS for token in dropped):
        kept = set(model_tokens) | (_GARMENT_TERMS - _ITALIAN_NOUN_TERMS)
        rebuilt = [word for word in feed_title.split() if _model_tokens(word) and all(t in kept for t in _model_tokens(word))]
        if set(model_tokens) <= {t for word in rebuilt for t in _model_tokens(word)}:
            return " ".join(rebuilt)
    return model_title


def complete_model_title(model_title: Optional[str], source_title: Optional[str], *,
                         colorway: Optional[str] = None, size: Optional[str] = None) -> Optional[str]:
    """Completa e ripulisce il nome del modello restituito da Gemini con regole
    valide per ogni prodotto, usando solo parole del titolo originale:
    1. toglie in fondo le parole della colorazione ("Saklas Clear" con
       colorazione "Clear Cream" -> "Saklas");
    2. recupera il numero del modello che nel titolo segue il nome
       ("Winter Moc" + "Winter Moc 3 Coffee" -> "Winter Moc 3");
    3. se l'articolo non ha una taglia vera, aggiunge la misura scritta nel
       titolo ("Base Camp Duffel" -> "Base Camp Duffel Small").
    """
    if not model_title or not source_title:
        return model_title
    words = model_title.split()
    colorway_words = set(re.findall(r"[a-z0-9]+", normalized_text(colorway) or ""))
    while len(words) > 1 and (normalized_text(words[-1]) or "") in colorway_words:
        words.pop()
    source_tokens = re.findall(r"[a-z0-9]+", normalized_text(source_title) or "")
    model_tokens = re.findall(r"[a-z0-9]+", normalized_text(" ".join(words)) or "")
    if model_tokens:
        last = model_tokens[-1]
        for index, token in enumerate(source_tokens[:-1]):
            following = source_tokens[index + 1]
            if token == last and following not in model_tokens and re.fullmatch(r"\d{1,3}|i{2,3}|iv|vi{0,3}|x", following):
                words.append(following.upper() if not following.isdigit() else following)
                break
    if size in {None, "taglia unica"}:
        text = " ".join(words)
        for match in re.finditer(rf"(?i)(?<!\w){_CAPACITY_WORDS}(?!\w)(?!\s+(?:{_ENGLISH_COLOR_PATTERN})(?!\w))", source_title):
            capacity = re.sub(r"\s+", " ", match.group(0))
            if not re.search(rf"(?i)(?<!\w){re.escape(capacity)}(?!\w)", text):
                text = f"{text} {capacity}"
        words = text.split()
    return " ".join(words)


def _strip_orphan_color_modifiers(text: Optional[str], source_title: Optional[str]) -> Optional[str]:
    """Toglie "Dark", "Light", "Medium"... rimasti soli SOLO se nel titolo originale
    accompagnavano un colore ("Dark Grey"). "Duffel Medium" (una misura) resta."""
    if not text or not source_title:
        return text
    modifiers = {
        match.group(1).lower()
        for match in re.finditer(rf"(?i)(?<!\w)({_COLOR_MODIFIERS_EN})\s+(?:{_ENGLISH_COLOR_PATTERN})(?!\w)", source_title)
    }
    words = text.split()
    while words and words[-1].lower() in modifiers:
        words.pop()
    return " ".join(words) or text
# Le regole riconoscono solo i nomi di colore veri e propri (italiano/inglese).
# I nomi commerciali delle colorazioni ("Deep Truffle", "Dusted Cocoa") li
# interpreta Gemini, che deve citare la prova e dichiararsi certo.
_COLOR_DETECTION_RULES = _COLOR_RULES

# Nomi di sfumatura del negozio: (nome della famiglia, colore base, sfumatura, termini).
# Il colore base resta il filtro; il nome ("bordeaux") e la sfumatura ("scuro")
# vengono conservati per ordinare i risultati (prima i bordeaux per chi chiede
# "bordeaux", prima i rossi veri per chi chiede "rossi"). Stessi nomi delle famiglie
# usati dal sito (web/src/lib/colors.ts, SHADE_NAMES).
_SHADE_NAME_RULES = (
    ("bordeaux", "rosso", "scuro", "bordeaux", "borgogna", "burgundy", "maroon"),
    ("navy", "blu", "scuro", "navy", "blu navy", "blu notte"),
    ("azzurro", "blu", "chiaro", "azzurro", "azzurra", "azzurri", "azzurre", "celeste", "light blue", "sky blue"),
    ("indaco", "blu", "scuro", "indaco", "indigo"),
    ("cobalto", "blu", "medio", "cobalto"),
    ("antracite", "grigio", "scuro", "antracite", "anthracite", "charcoal"),
    ("argento", "grigio", "chiaro", "argento", "argentato", "argentata", "silver"),
    ("militare", "verde", "scuro", "militare", "army"),
    ("oliva", "verde", "medio", "oliva", "olive"),
    ("panna", "beige", "chiaro", "panna", "cream", "avorio", "ivory", "ecru"),
    ("sabbia", "beige", "chiaro", "sabbia", "sand"),
    ("cammello", "beige", "medio", "camel", "cammello"),
    ("taupe", "beige", "medio", "taupe"),
    ("lilla", "viola", "chiaro", "lilla", "lilac", "lavanda", "lavender"),
    ("fucsia", "rosa", "medio", "fucsia", "fuchsia"),
)
# Aggettivi di sfumatura accanto al colore ("Dark Brown", "blu scuro", "Light Grey").
_SHADE_MODIFIERS = (("scuro", "dark", "deep", "scuro", "scura", "scuri", "scure"),
                    ("chiaro", "light", "pale", "chiaro", "chiara", "chiari", "chiare"))


_COLOR_SEPARATORS = re.compile(r"\s*(?:/|\||,|&|\+|\s-\s|\band\b|\be\b)\s*")


def explicit_feed_colors(column_text: Optional[str], raw_title: Optional[str] = None) -> list[str]:
    """Colori principali dichiarati insieme dal negozio: "Black/White", "bianco e nero".

    Vale la colonna colore; senza, la coppia di colori con la barra nel titolo
    ("Felpa Logo Bianco/Nero"). Un solo colore, o "multicolore", non e' una coppia.
    """
    text = column_text
    if not (text and text.strip()) and raw_title:
        pair = re.search(r"((?:[^\W\d_]+\s+)?[^\W\d_]{2,})\s*/\s*([^\W\d_]{2,}(?:\s+[^\W\d_]+)?)", raw_title)
        text = f"{pair.group(1)}/{pair.group(2)}" if pair else None
    if not text:
        return []
    colors = []
    for part in _COLOR_SEPARATORS.split(str(text)):
        color = _known_canonical_value(part, _COLOR_RULES)
        if color and color != "multicolore" and color not in colors:
            colors.append(color)
    return colors if len(colors) >= 2 else []


def feed_color_shade(text: Optional[str], color: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Nome della sfumatura e sfumatura scritti dal negozio per il colore ``color``.

    Vale solo se il nome indica proprio quel colore base ("Navy/Red" con colore blu ->
    navy, scuro). Un aggettivo accanto al colore ("Dark Brown") da' la sfumatura e,
    se c'e', prevale su quella implicita nel nome ("Light Navy" -> chiaro).
    """
    words = " " + re.sub(r"[\s\-/_|.,;:!?()]+", " ", normalized_text(text) or "") + " "
    if not color or not words.strip():
        return None, None
    name = shade = None
    best = None
    for family, base, family_shade, *terms in _SHADE_NAME_RULES:
        if base != color:
            continue
        for term in terms:
            match = re.search(rf"(?<= ){re.escape(term)}(?= )", words)
            if match and (best is None or match.start() < best):
                best, name, shade = match.start(), family, family_shade
    color_terms = next((terms for value, *terms in _COLOR_RULES if value == color), [])
    for modifier_shade, *modifiers in _SHADE_MODIFIERS:
        for modifier in modifiers:
            for term in color_terms:
                if re.search(rf"(?<= )({re.escape(modifier)} {re.escape(term)}|{re.escape(term)} {re.escape(modifier)})(?= )", words):
                    return name, modifier_shade
    return name, shade
_MATERIAL_RULES = (
    ("cotone", "cotone", "cotton"), ("lana", "lana", "wool", "merino", "lambswool"),
    # Le pelli sintetiche e scamosciate non sono "pelle": il termine piu' lungo
    # vince a parita' di posizione ("pelle sintetica" batte "pelle").
    ("sintetico", "pelle sintetica", "similpelle", "ecopelle", "eco pelle", "synthetic leather", "faux leather", "vegan leather", "synthetic"),
    ("camoscio", "camoscio", "pelle scamosciata", "pelle scamosciato", "suede leather", "suede", "scamosciato", "scamosciata", "nabuk", "nubuck"),
    ("pelle", "pelle", "leather"), ("denim", "denim"), ("lino", "lino", "linen"), ("seta", "seta", "silk"),
    ("poliestere", "poliestere", "polyester"), ("nylon", "nylon"), ("viscosa", "viscosa", "viscose"),
    ("poliammide", "poliammide", "polyamide"), ("elastan", "elastan", "elastane", "spandex"), ("cashmere", "cashmere", "cashmere"),
    ("gomma", "gomma", "rubber", "eva"), ("pile", "pile", "fleece"), ("velluto", "velluto", "corduroy", "velvet"),
    ("tela", "tela", "canvas"), ("montone", "montone", "shearling", "sheepskin"),
)
_GENDER_RULES = (("donna", "donna", "women", "woman", "womens", "wmns", "wms", "female", "ladies"), ("uomo", "uomo", "men", "man", "male", "mens"), ("bambino", "kids", "kid", "bambino", "bambina", "junior", "boys", "girls"), ("unisex", "unisex"))
_AGE_GROUP_RULES = (("adulto", "adult", "adults", "adulto", "adulta"), ("bambino", "kids", "kid", "bambino", "bambina", "junior", "boys", "girls"))
_SIZE_VALUE = r"(?:xxs|xs|s|m|l|xl|xxl|xxxl|[2-6]xl|taglia unica|one size|uni|(?:it|eu)\s*(?:[0-5]?\d(?:[.,]\d+)?)|(?:uk|us)\s*(?:[3-9]|1[0-5])(?:[.,]\d+)?|w\s*\d{2}\s*l\s*\d{2}|[3-5]\d(?:[.,]\d+)?)"
_SIZE_PATTERN = re.compile(rf"(?:taglia|size|misura)\s*[:\-]?\s*({_SIZE_VALUE}(?:\s*[/,;|\-]\s*{_SIZE_VALUE})*)\b", re.IGNORECASE)
_TRAILING_SIZE_PATTERN = re.compile(rf"(?:\s*[-|,]\s*|\s+)({_SIZE_VALUE})$", re.IGNORECASE)
_ONE_SIZE_PATTERN = re.compile(r"(?i)(?:\s*[-|,]\s*)?\b(?:taglia\s+unica|one\s*size|onesize)\b")
_INLINE_ALPHA_SIZE_PATTERN = re.compile(r"(?i)(?<!\w)(?:xxs|xs|xl|xxl|xxxl|[2-6]xl)(?!\w)")
_TRAILING_CONNECTOR_PATTERN = re.compile(r"(?i)(?:\s*[-|,/]\s*|\s+)\b(?:in|di|da|con|per|for|with|made)\b\s*$")
_TRAILING_BROKEN_CONNECTOR_PATTERN = re.compile(r"(?i)(?:\s*[-|,/]\s*|\s+)\b(?:in|di|da|con|per|for|with|made)\s+(?:e|ed|and|&|a)\b\s*$")
# "in e", "con e", "di ed" in mezzo al titolo: restano quando si tolgono i
# materiali da "in tessuto intrecciato e pelle". Non sono mai grammaticali.
_DANGLING_CONNECTOR_PAIR_PATTERN = re.compile(r"(?i)(?<!\w)(?:in|di|da|con|per)\s+(?:e|ed)(?!\w)")
_TRAILING_CONJUNCTION_PATTERN = re.compile(r"(?i)(?:\s*[-|,/]\s*|\s+)\b(?:e|ed|and|&|o|or)\b\s*$")
# Sono parole descrittive del materiale, non nomi di modello. Alcuni feed le
# inseriscono nel titolo senza compilare la colonna `material`; qui le togliamo
# soltanto dal titolo leggibile, senza inventare né sovrascrivere il materiale.
_DISPLAY_ONLY_MATERIAL_TERMS = (
    "tessuto", "intrecciato", "intrecciata", "maglia", "mesh", "suede",
    "scamosciato", "scamosciata", "sintetico", "sintetica", "tecnico",
    "tecnica", "riciclato", "riciclata", "impermeabile", "trapuntato",
    "trapuntata", "jersey", "canvas", "rafia", "rafia", "crochet",
)
# Aggettivi delle pelli e dei tessuti che accompagnano il materiale ("Tumbled
# Leather", "Oiled Leather", "Wool Blend"): vanno via insieme al materiale,
# altrimenti nel titolo restano parole senza senso ("Terry Blend").
_MATERIAL_MODIFIERS = r"(?:tumbled|oiled|natural|genuine|faux|vegan|nappa|full\s+grain|pebbled|brushed|waxed|washed|organic|recycled|riciclato|riciclata|vera|pieno\s+fiore)"
_MATERIAL_WITH_MODIFIERS = re.compile(
    rf"(?i)(?<!\w)(?:{_MATERIAL_MODIFIERS}\s+)*(?:"
    + "|".join(sorted((re.escape(term) for _, *terms in _MATERIAL_RULES for term in terms), key=len, reverse=True))
    + r")(?:\s+(?:blend|mix|misto))?(?!\w)"
)
_UNIT_PATTERN = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*[- ]?\s*(gb|tb|mb|ram|mah|kg|g|cm|mm|pollici|inch)\b", re.IGNORECASE)
_MODEL_PATTERN = re.compile(r"\b(?=[a-z0-9-]{6,}\b)(?=[a-z0-9-]*[a-z])(?=[a-z0-9-]*\d)[a-z0-9-]+\b", re.IGNORECASE)


def normalized_text(value: Any) -> Optional[str]:
    """Uniforma il testo ricercabile; URL e identificativi non passano qui."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = text.lower().replace(",", " ")
    text = re.sub(r"[^\w\s%+./-]", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def clean_title(value: Any) -> Optional[str]:
    """Titolo di ricerca normalizzato, separato dal titolo leggibile mostrato all'utente."""
    text = normalized_text(value)
    if not text:
        return None
    text = _UNIT_PATTERN.sub(lambda match: f"{match.group(1).replace(',', '.')}{match.group(2).lower()}", text)
    for phrase in MARKETING_PHRASES:
        text = re.sub(rf"\b{re.escape(phrase)}\b", " ", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _safe_display_text(value: Any) -> Optional[str]:
    """Rimuove solo caratteri di controllo, senza alterare il titolo commerciale originale."""
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value))
    text = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _normalize_brand(value: Any) -> Optional[str]:
    """Non trasforma valori generici o segnaposto in una marca inesistente."""
    text = normalized_text(value)
    if not text or text in {"n/a", "na", "null", "none", "unknown", "no brand", "brandless", "generico"}:
        return None
    return text


def _first_rule_match(text: str, rules: Iterable[tuple[str, ...]]) -> Optional[str]:
    padded = f" {text} "
    for rule in rules:
        value, *terms = rule
        if any(f" {term} " in padded or text.endswith(f" {term}") for term in terms):
            return value
    return None


def _positional_rule_match(texts: Iterable[Optional[str]], rules: Iterable[tuple[str, ...]]) -> Optional[str]:
    """Cerca i testi in ordine (prima il titolo, poi categoria e descrizione).

    In ogni testo vince il termine che compare per primo; a parita' di
    posizione vince il piu' lungo ("pelle sintetica" batte "pelle").
    ``_first_rule_match`` seguiva invece l'ordine delle regole: "nero" nella
    descrizione ("manico nero") batteva "burgundy" nel titolo.
    """
    rules = tuple(rules)
    for text in texts:
        if not text:
            continue
        # Anche la punteggiatura separa le parole: "in pelle." deve trovare "pelle".
        padded = " " + re.sub(r"[\s\-/_|.,;:!?()]+", " ", text) + " "
        best: Optional[tuple[tuple[int, int], str]] = None
        for value, *terms in rules:
            for term in terms:
                index = padded.find(f" {term} ")
                if index >= 0 and (best is None or (index, -len(term)) < best[0]):
                    best = ((index, -len(term)), value)
        if best:
            return best[1]
    return None


_DETAIL_WORDS = (
    "suola", "suole", "intersuola", "sottopiede", "fodera", "foderato", "foderata", "foderati", "foderate",
    "dettagli", "dettaglio", "inserti", "inserto", "lacci", "laccio", "logo", "cuciture", "cucitura", "bordo",
    "bordi", "cinturino", "toppe", "toppa", "patch", "punta", "tallone", "linguetta",
    "fibbia", "ricamo", "ricami", "manico", "manici", "cerniera", "cerniere", "zip", "profili", "rinforzi",
    "sole", "outsole", "midsole", "insole", "lining", "trim", "details", "detail", "laces", "toe", "heel",
    "embroidery", "embroidered", "stitch", "stitching", "logo", "piping",
    "interno", "interna", "interni", "interne", "inside", "interior",
)
# La frase di dettaglio comincia dalla preposizione: in "with a blue embroidery
# stitch" anche "blue" descrive il ricamo, non il prodotto.
_DETAIL_CLAUSE = re.compile(
    rf"(?i)(?<!\w)(?:(?:con|e|ed|and|with)\s+(?:[^\s.;,]+\s+){{0,3}}?)?(?:{'|'.join(_DETAIL_WORDS)})(?!\w)[^.;,]*"
)
_MAIN_MATERIAL_CUE = re.compile(r"(?i)(?<!\w)(?:esterno|tomaia|upper|realizzat[oaie]|composizione|made of|crafted from)(?!\w)[^.;]{0,40}")


def _comparable_text(value: Any) -> str:
    """Testo confrontabile: minuscolo, senza accenti, punteggiatura come spazio."""
    return " " + re.sub(r"[^a-z0-9]+", " ", normalized_text(value) or "").strip() + " "


def _mentions_rule_value(value: str, rules: Iterable[tuple[str, ...]], *texts: Optional[str]) -> bool:
    text = " " + re.sub(r"[\s\-/_|.,;:!?()]+", " ", normalized_text(" ".join(filter(None, texts))) or "") + " "
    return any(f" {term} " in text for term in _attribute_terms(value, rules) + (value,))


def _main_description(text: Optional[str]) -> Optional[str]:
    """Descrizione senza le frasi sui dettagli: "suola in gomma" o "dettagli neri"
    non dicono di che materiale o colore e' il prodotto."""
    if not text:
        return text
    return re.sub(r"\s+", " ", _DETAIL_CLAUSE.sub(" ", text)).strip() or None


def _explicit_material(text: Optional[str]) -> Optional[str]:
    """"esterno in pelle scamosciata", "tomaia in pelle": la prova piu' diretta."""
    for match in _MAIN_MATERIAL_CUE.finditer(text or ""):
        found = _positional_rule_match((normalized_text(match.group(0)),), _MATERIAL_RULES)
        if found:
            return found
    return None


def _brand_pattern(brand: str) -> re.Pattern:
    """La marca scritta in qualunque modo: "Levis" trova anche "Levi's",
    "Off White" trova "Off-White" (spazi, trattini e apostrofi ignorati)."""
    letters = [char for char in normalized_text(brand) or "" if char.isalnum()]
    return re.compile(r"(?i)(?<![^\W_])" + r"[\W_]*".join(map(re.escape, letters)) + r"(?![^\W_])")


def _without_brand(text: Optional[str], brand: Optional[str]) -> Optional[str]:
    """Il nome della marca non e' un attributo: "Off-White" non e' un colore."""
    if not text or not brand:
        return text
    text = _brand_pattern(brand).sub(" ", text)
    return re.sub(r"\s+", " ", text).strip() or None


def _parse_price(value: Any) -> Optional[float]:
    if value is None:
        return None
    raw = re.sub(r"[^0-9,.-]", "", str(value)).strip()
    if not raw:
        return None
    if "," in raw and "." in raw:
        decimal = "," if raw.rfind(",") > raw.rfind(".") else "."
        raw = raw.replace("." if decimal == "," else ",", "").replace(decimal, ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return None


def canonical_ean(digits: str) -> str:
    """Un solo formato per lo stesso codice: 13 cifre.

    I negozi scrivono lo stesso articolo come UPC a 12 cifre (marchi americani:
    "889589132292") o come EAN a 13 con uno zero davanti ("0889589132292"), a volte
    come GTIN a 14 con un altro zero: e' lo stesso codice. Con un formato solo l'ID del
    prodotto non cambia se il feed cambia formato, e lo stesso articolo venduto da due
    negozi si riconosce. Gli EAN a 8 cifre e i GTIN a 14 che non iniziano con zero
    restano come sono.
    """
    if len(digits) == 12:
        return "0" + digits
    if len(digits) == 14 and digits.startswith("0"):
        return digits[1:]
    return digits


def _valid_ean(value: Any) -> Optional[str]:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) not in {8, 12, 13, 14} or not digits.strip("0"):
        return None
    return canonical_ean(digits)


def _valid_mpn(value: Any) -> Optional[str]:
    raw = str(value or "").strip()
    if not raw or raw.lower() in {"n/a", "na", "null", "none", "-", "0"}:
        return None
    return raw if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{2,79}", raw) else None


def _extract_model(title: str, mpn: Optional[str]) -> Optional[str]:
    if mpn:
        return mpn
    # Nei feed moda questo campo e' opzionale: evitiamo di inventarlo con l'IA.
    for candidate in _MODEL_PATTERN.findall(title):
        if not candidate.isdigit():
            return candidate.upper()
    return None


def _extract_size(text: str) -> Optional[str]:
    match = _SIZE_PATTERN.search(text) or _TRAILING_SIZE_PATTERN.search(text)
    return _normalize_size(match.group(1)) if match else None


def _normalize_size(value: Any) -> Optional[str]:
    if value is None:
        return None
    # normalized_text trasforma le virgole in spazi: prima "S, M, L" diventava
    # l'unica taglia "s m l" e "38,5" diventava "38 5". Proteggiamo la virgola
    # decimale e trattiamo le altre virgole come separatori di taglie.
    raw = str(value).strip()
    # "O/S" (one size) veniva diviso nelle due taglie "o" e "s".
    if re.fullmatch(r"(?i)o\s*/\s*s|o\.?s\.?|unica|uni\.?|u/?n", raw):
        return "taglia unica"
    # Mezze taglie: "6½" e "40 1/2" diventano "6.5" e "40.5"; i terzi di
    # taglia ("40 2/3") restano interi invece di diventare "40 2" e "3".
    raw = raw.replace("½", ".5").replace("⅓", " 1/3").replace("⅔", " 2/3")
    raw = re.sub(r"(\d)\s+1\s*/\s*2\b", r"\1.5", raw)
    raw = re.sub(r"(\d)\s*([12])\s*/\s*3\b", r"\1 \2terzi3", raw)
    raw = re.sub(r"(\d),(\d)", r"\1.\2", raw).replace(",", "/")
    text = normalized_text(raw)
    if not text:
        return None
    # Sostituzioni a parola intera: un semplice str.replace("uni", ...) agiva
    # anche dentro "taglia unica" e produceva "taglia taglia unicaca".
    text = re.sub(r"\b(?:one\s*size|onesize|tu|uni)\b", "taglia unica", text)
    text = re.sub(r"\b(?:it|eu)\s*", "", text)
    values = [part.strip().replace("terzi", "/") for part in re.split(r"\s*[/,;|]\s*", text) if part.strip()]
    unique = list(dict.fromkeys(values))
    return ", ".join(unique) if unique else None


_ONE_SIZE_SUBCATEGORIES = frozenset({"occhiali", "borse", "zaini", "valigie", "portafogli"})


def _title_colorway_color(text: Optional[str]) -> Optional[str]:
    """Colore principale scritto nel titolo.

    Nei titoli la colorazione sta in fondo ("Iron Ranger Black", "Embossed Gold
    Tooth Blacked Out"): un colore piu' a sinistra fa parte del nome del modello
    o di un disegno. Si prende quindi l'ultimo gruppo di colori consecutivi e,
    dentro il gruppo, il primo ("Black Gold" -> nero).
    """
    if not text:
        return None
    padded = " " + re.sub(r"[\s\-/_|.,;:!?()]+", " ", normalized_text(text) or "") + " "
    found: list[tuple[int, int, str]] = []
    for value, *terms in _COLOR_DETECTION_RULES:
        for term in terms:
            for match in re.finditer(rf"(?<= ){re.escape(term)}(?= )", padded):
                found.append((match.start(), match.end(), value))
    if not found:
        return None
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    matches: list[tuple[int, int, str]] = []
    for item in found:  # niente sovrapposizioni: vince il termine piu' lungo
        if not matches or item[0] >= matches[-1][1]:
            matches.append(item)
    gap = re.compile(rf"\s*(?:{_COLOR_MODIFIERS}\s+)*")
    start = len(matches) - 1
    while start > 0 and gap.fullmatch(padded[matches[start - 1][1]:matches[start][0]]):
        start -= 1
    return matches[start][2]


def _contextual_size(size: Optional[str], product_type: Optional[str], subcategory: Optional[str]) -> Optional[str]:
    """Correzioni che dipendono dal tipo di articolo."""
    if not size:
        # Occhiali, borse, zaini, valigie e portafogli non hanno taglie: se il
        # feed non ne indica una, e' comunque una taglia unica.
        return "taglia unica" if subcategory in _ONE_SIZE_SUBCATEGORIES else size
    # Nei feed degli accessori "0" significa "nessuna taglia": e' una taglia unica.
    if product_type == "accessori" and size in {"0", "00"}:
        return "taglia unica"
    # Jeans e pantaloni: "30/32" e' vita 30 e lunghezza 32, non due taglie.
    waist_length = re.fullmatch(r"(2[4-9]|3\d|4[0-4]), (2[6-9]|3[0-8])", size)
    if subcategory in {"jeans", "pantaloni"} and waist_length:
        return f"{waist_length.group(1)}x{waist_length.group(2)}"
    return size


def _implied_material(material: Optional[str], subcategory: Optional[str], source_text: str = "") -> Optional[str]:
    """Jeans in "cotton denim": il materiale da mostrare e' denim, non cotone.

    Solo se "denim" e' scritto nel feed: un materiale non scritto resta null.
    """
    if subcategory == "jeans" and material == "cotone" and " denim " in source_text:
        return "denim"
    return material


def _strip_size_from_title(title: str) -> str:
    """Rimuove taglie esplicite; quelle numeriche restano prudentemente finali."""
    title = _SIZE_PATTERN.sub("", title)
    # "taglia unica" non e' catturata da _SIZE_PATTERN (la parola "taglia" e'
    # gia' consumata come prefisso) e restava nel titolo visibile.
    title = _ONE_SIZE_PATTERN.sub("", title)
    title = _INLINE_ALPHA_SIZE_PATTERN.sub("", title)
    return _TRAILING_SIZE_PATTERN.sub("", title).strip(" -|, ")


def _attribute_terms(value: Optional[str], rules: Iterable[tuple[str, ...]]) -> tuple[str, ...]:
    """Restituisce i termini originali equivalenti a un valore normalizzato."""
    if not value:
        return ()
    for rule in rules:
        canonical, *terms = rule
        if canonical == value:
            return tuple(terms)
    return (value,)


def clean_display_title(
    title: str,
    *,
    brand: Optional[str] = None,
    color: Optional[str] = None,
    material: Optional[str] = None,
    gender: Optional[str] = None,
    age_group: Optional[str] = None,
) -> str:
    """Titolo breve per l'interfaccia; gli attributi restano in colonne dedicate.

    Il tipo di capo e il modello non vengono rimossi: ``air force 1`` o
    ``camicia oxford`` devono rimanere riconoscibili anche fuori dai filtri.
    """
    result = _strip_size_from_title(title)
    for phrase in MARKETING_PHRASES:
        result = re.sub(rf"(?i)(?<!\w){re.escape(phrase)}(?!\w)", " ", result)
    if brand and any(char.isalnum() for char in brand):
        result = _brand_pattern(brand).sub(" ", result)
    # "Dark Grey", "Blu Scuro", "Grey Melange": il modificatore va via insieme
    # al colore, altrimenti restano titoli come "Cappello Censored Dark".
    result = _MATERIAL_WITH_MODIFIERS.sub(" ", result)
    result = _strip_misspelled_colors(result)
    result = _COLOR_WITH_MODIFIERS.sub(" ", result)
    for value, rules in (
        (color, _COLOR_RULES),
        (material, _MATERIAL_RULES),
        (gender, _GENDER_RULES),
        (age_group, _AGE_GROUP_RULES),
    ):
        for term in _attribute_terms(value, rules):
            result = re.sub(rf"(?i)(?<!\w){re.escape(term)}(?!\w)", " ", result)
    # Anche se il merchant ha scritto l'attributo nella colonna sbagliata, non
    # lo lasciamo nel titolo. Le parole rimosse vengono estratte nei loro campi
    # dalle regole o da Gemini quando il contesto le supporta.
    for rules in (_COLOR_RULES, _MATERIAL_RULES, _GENDER_RULES, _AGE_GROUP_RULES):
        for _, *terms in rules:
            for term in terms:
                result = re.sub(rf"(?i)(?<!\w){re.escape(term)}(?!\w)", " ", result)
    # `tessuto intrecciato` (o `mesh`) spesso non appare nella colonna
    # materiale. Non deve quindi lasciare residui come "in ... e" nel nome
    # del modello, ma resta invariato nel titolo e nella descrizione originali.
    for term in _DISPLAY_ONLY_MATERIAL_TERMS:
        result = re.sub(rf"(?i)(?<!\w){re.escape(term)}(?!\w)", " ", result)
    # Dopo una parola eliminata il feed puo lasciare una coda come "in.",
    # "con e" o "di /". Rimuoviamo prima la punteggiatura di chiusura e poi
    # ripetiamo le regole finche il titolo non termina con parole complete.
    result = _DANGLING_CONNECTOR_PAIR_PATTERN.sub(" ", result)
    while True:
        previous = result
        result = re.sub(r"[\s\-–—|,;:/.]+$", "", result).strip()
        result = _TRAILING_BROKEN_CONNECTOR_PATTERN.sub("", result).strip()
        result = _TRAILING_CONJUNCTION_PATTERN.sub("", result).strip()
        result = _TRAILING_CONNECTOR_PATTERN.sub("", result).strip()
        if result == previous:
            break
    # Correzione lessicale molto prudente: "pantaloni jean" e' una grafia
    # ricorrente dei feed, non il nome di un modello, quindi diventa "jeans".
    result = re.sub(r"(?i)\bpantaloni\s+jean\b", "Pantaloni Jeans", result)
    # Separatori rimasti orfani dopo aver tolto i colori ("Yamano 3 - Light /Rose").
    while True:  # "3 - /Rose": piu' separatori di fila
        cleaned = re.sub(r"\s+[-/|]\s*(?=\S)|(?<=\S)\s*[-/|]\s+", " ", result)
        if cleaned == result:
            break
        result = cleaned
    result = re.sub(r"\s+", " ", result).strip(" -|,/:;.")
    return result or _strip_size_from_title(title)


def _canonical_value(value: Optional[str], rules: Iterable[tuple[str, ...]]) -> Optional[str]:
    text = normalized_text(value)
    if not text:
        return None
    return _first_rule_match(text, rules) or text


def _known_canonical_value(value: Optional[str], rules: Iterable[tuple[str, ...]]) -> Optional[str]:
    """Accetta solo valori presenti nel vocabolario, evitando campi contaminati."""
    text = normalized_text(value)
    return _positional_rule_match((text,), rules) if text else None


# Colonne che non descrivono il prodotto (identificativi, link, prezzi, date...)
# oppure gia' lette direttamente. Tutte le ALTRE colonne testuali del feed sono
# prove aggiuntive: un genere o un colore finiti per errore in "keywords",
# "custom_3" o nella categoria del merchant vengono comunque trovati.
_NON_DESCRIPTIVE_COLUMNS = frozenset({
    "advertiserid", "advertisername", "merchantid", "merchantname", "id", "productid", "merchantproductid",
    "awproductid", "title", "productname", "name", "description", "productdescription", "productdetail",
    "link", "merchantdeeplink", "producturl", "awdeeplink", "imagelink", "awimageurl", "merchantimageurl",
    "largeimage", "alternateimage", "alternateimagetwo", "alternateimagethree", "alternateimagefour",
    "awthumburl", "merchantthumburl", "price", "searchprice", "storeprice", "saleprice", "rrpprice",
    "basepriceamount", "baseprice", "basepricetext", "productpriceold", "savingspercent", "savings",
    "currency", "availability", "instock", "stockquantity", "stockstatus", "isforsale", "webofferexpires",
    "webofferstarts", "validfrom", "validto", "lastupdated", "datafeedid", "categoryid", "merchantcategoryid",
    "gtin", "ean", "upc", "isbn", "mpn", "model", "manufacturerpartnumber", "deliverycost", "deliverytime",
    "deliveryrestrictions", "warranty", "condition", "commissiongroup", "brand", "brandname", "brandid",
    "color", "colour", "material", "fabric", "fashionmaterial", "gender", "sex", "agegroup", "size",
    "sizes", "availablesizes", "taglia", "fashionsize", "producttype", "googleproductcategory",
    "merchantcategory", "language", "parentproductid", "productgtin", "number", "reviews", "averagerating",
    "rating", "termsofcontract", "isbestseller", "dimensions", "weight", "promotionaltext", "pre-order",
})


# Colonne in cui il negozio indica la categoria del prodotto.
CATEGORY_COLUMNS = frozenset({
    "categoryname", "merchantcategory", "merchantproductcategorypath", "merchantproductsecondcategory",
    "merchantproductthirdcategory", "producttype", "googleproductcategory", "category", "categorypath",
})
# Chiave interna aggiunta da awin_sync a ogni riga: "1" se le categorie di quel
# negozio distinguono davvero il genere (ne compare piu' di uno nel feed).
CATEGORY_GENDER_KEY = "__trovai_category_gender__"


def _canonical_column(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _category_text(row: Mapping[str, Any]) -> Optional[str]:
    values = [str(value) for key, value in row.items() if key is not None and value and _canonical_column(key) in CATEGORY_COLUMNS]
    return normalized_text(" . ".join(values))


def category_genders(row: Mapping[str, Any]) -> set[str]:
    """Gruppi di persone citati nelle colonne di categoria di una riga
    ("Men's Tops" -> uomo, "Kids Shoes" -> bambino)."""
    text = _comparable_text(_category_text(row))
    groups = {value for value, *terms in _GENDER_RULES if value != "unisex" and any(f" {term} " in text for term in terms)}
    groups |= {"bambino" for value, *terms in _AGE_GROUP_RULES if value == "bambino" and any(f" {term} " in text for term in terms)}
    return groups


def category_gender_is_reliable(genders_in_feed: set[str]) -> bool:
    """La categoria indica a chi e' destinato il prodotto (genere e fascia d'eta')
    solo se il negozio, nel feed, usa categorie per piu' di un gruppo (uomo,
    donna, bambino). Se tutte sono "Men's" (come fa chi sceglie sempre la stessa
    casella della classificazione Awin) la categoria non distingue nulla."""
    return len(genders_in_feed) >= 2


def _descriptive_extra_fields(row: Mapping[str, Any], limit: int = 20, max_chars: int = 300) -> dict[str, str]:
    """Altre colonne testuali del feed, in ordine, come prova aggiuntiva."""
    extra: dict[str, str] = {}
    for key, value in row.items():
        if key is None or value is None:
            continue
        if str(key).startswith("__"):
            continue
        canonical = _canonical_column(key)
        text = _safe_display_text(value)
        # Numeri, codici e URL non descrivono il prodotto.
        if not text or canonical in _NON_DESCRIPTIVE_COLUMNS or re.fullmatch(r"[\d\s.,:/-]+", text) or "://" in text:
            continue
        extra[str(key)] = text[:max_chars]
        if len(extra) >= limit:
            break
    return extra


# Foto in piu' del feed Awin: la grande e le secondarie (retro, dettagli), nell'ordine.
EXTRA_IMAGE_COLUMNS = ("large_image", "alternate_image", "alternate_image_two", "alternate_image_three",
                       "alternate_image_four", "additional_image_link")
MAX_EXTRA_IMAGES = 4


def extra_image_links(row: Mapping[str, Any]) -> list[str]:
    """Foto diverse dalla principale e tra loro, al massimo MAX_EXTRA_IMAGES."""
    main = {str(row.get(c) or "").strip() for c in ("image_link", "aw_image_url", "merchant_image_url")}
    out: list[str] = []
    for column in EXTRA_IMAGE_COLUMNS:
        for value in str(row.get(column) or "").split(","):
            url = value.strip()
            if url.lower().startswith(("http://", "https://")) and url not in main and url not in out:
                out.append(url)
    return out[:MAX_EXTRA_IMAGES]


def _coalesce_text(row: Mapping[str, Any], *names: str) -> Optional[str]:
    # Alcuni feed CSV contengono sporadicamente valori oltre l'ultima intestazione:
    # csv.DictReader li espone con chiave None, che non è una colonna utilizzabile.
    canonical = {
        re.sub(r"[^a-z0-9]", "", str(key).lower()): value
        for key, value in row.items()
        if key is not None
    }
    for name in names:
        value = canonical.get(re.sub(r"[^a-z0-9]", "", name.lower()))
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


@dataclass
class CleanProduct:
    source_product_id: str
    advertiser_id: int
    advertiser_name: str
    ean: Optional[str]
    title: str
    source_title: str
    clean_title: str
    description: Optional[str]
    brand: Optional[str]
    product_type: Optional[str]
    sottocategoria: Optional[str]
    gender: Optional[str]
    age_group: Optional[str]
    color: Optional[str]
    size: Optional[str]
    material: Optional[str]
    price: float
    sale_price: Optional[float]
    discount_percentage: Optional[float]
    extracted_model: Optional[str]
    model_title: Optional[str]
    colorway_name: Optional[str]
    model_match_confidence: Optional[str]
    merchant_deep_link: Optional[str]
    aw_deep_link: Optional[str]
    image_link: Optional[str]
    currency: str
    content_hash: str
    data_quality: str
    # Offerta gia' presente nel database (impostata dal confronto incrementale).
    offer_id: Optional[int] = None
    # Impronta operativa calcolata sui valori del feed, prima di cache/IA: una
    # taglia completata dall'IA non deve far sembrare "cambiato" il prodotto.
    feed_operational_hash: str = ""
    # Sottocategoria letta nel titolo originale: Gemini non la sovrascrive.
    title_subcategory: Optional[str] = None
    # Colore dichiarato dal feed o presente nel titolo: Gemini non lo sovrascrive.
    evidence_color: Optional[str] = None
    # Parte del titolo da cui viene il colore (vuota se il colore e' nella
    # colonna del feed). Una regola prende la prima parola di colore ("Gold
    # Tooth Blacked Out" -> giallo); Gemini legge la frase intera e puo'
    # correggerla, ma solo con una prova presa dalla stessa parte del titolo.
    color_title_text: str = ""
    # Nome della sfumatura ("bordeaux") e sfumatura ("scuro") scritti dal negozio
    # per il colore del prodotto: ordinano soltanto, il filtro resta il colore base.
    color_name: Optional[str] = None
    color_shade: Optional[str] = None
    # Due o piu' colori scritti esplicitamente dal negozio ("Bianco/Nero" nella colonna
    # colore o nel titolo): valgono tutti come colori principali.
    feed_colors: list = dataclass_field(default_factory=list)
    # Marca dichiarata dal negozio: Gemini non la riscrive ("Saucony Original" non
    # diventa "saucony" solo per alcuni articoli della stessa linea).
    brand_from_feed: bool = False
    # Colonne testuali aggiuntive del feed (per le regole e per Gemini).
    extra_fields: dict = dataclass_field(default_factory=dict)
    # Tutto il testo del feed per questo articolo, normalizzato: le prove citate
    # da Gemini devono comparire qui dentro.
    source_text: str = ""
    # Come source_text ma senza le colonne di categoria quando queste non
    # distinguono il pubblico: Gemini non puo' citare "Men's Tops" come prova
    # del genere o della fascia d'eta'.
    gender_source_text: str = ""
    # Altre foto del prodotto nel feed (foto grande, retro, dettagli), diverse dalla principale.
    extra_image_links: list = dataclass_field(default_factory=list)

    @property
    def merchant_product_id(self) -> str:
        return self.ean or self.source_product_id

    @property
    def operational_hash(self) -> str:
        """Impronta dei campi operativi del feed: si aggiornano direttamente, senza IA."""
        return self.feed_operational_hash or self._operational_values_hash()

    def _operational_values_hash(self) -> str:
        values = (
            f"{self.price:.2f}",
            f"{self.sale_price:.2f}" if self.sale_price is not None else "",
            self.size or "",
            self.ean or "",
            self.currency,
            self.advertiser_name,
            self.merchant_deep_link or "",
            self.aw_deep_link or "",
            self.image_link or "",
        )
        # Le foto in piu' entrano nell'impronta solo se ci sono: le offerte senza restano come prima.
        if self.extra_image_links:
            values += (",".join(self.extra_image_links),)
        return hashlib.sha256("|".join(values).encode("utf-8")).hexdigest()

    @property
    def needs_ai(self) -> bool:
        return (
            not self.brand
            or not self.product_type
            or not self.sottocategoria
            or not self.gender
            or not self.age_group
            or not self.color
            or not self.size
            or not self.material
            or not self.model_match_confidence
        )

    def apply_enrichment(self, fields: Mapping[str, Any]) -> None:
        for field in (
            "brand",
            "product_type",
            "sottocategoria",
            "gender",
            "age_group",
            "color",
            "size",
            "material",
            "model_title",
            "colorway_name",
            "model_match_confidence",
        ):
            # I valori del feed e delle regole sono solo una prima ipotesi.
            # Nel bootstrap Gemini esegue una revisione completa e puo
            # correggere anche un valore gia popolato.
            value = normalized_text(fields.get(field))
            if field == "brand":
                value = None if self.brand_from_feed else _normalize_brand(value)
            if field == "gender":
                value = _known_canonical_value(value, _GENDER_RULES)
            elif field == "color":
                title_correction = bool(self.color_title_text and fields.get("color_from_title"))
                value = None if self.evidence_color and not title_correction else _known_canonical_value(value, _COLOR_DETECTION_RULES)
            elif field == "material":
                value = _known_canonical_value(value, _MATERIAL_RULES)
                # Solo materiali citati davvero: "a maglia" non significa lana.
                if value and not _mentions_rule_value(value, _MATERIAL_RULES, self.source_title, self.description,
                                                      *self.extra_fields.values()):
                    value = None
            elif field == "age_group":
                value = _known_canonical_value(value, _AGE_GROUP_RULES)
            elif field == "size":
                # La taglia e' un dato operativo del feed: l'IA la completa solo
                # se manca, cosi' una risposta in cache non la sovrascrive.
                value = None if self.size else _normalize_size(value)
            elif field == "model_match_confidence":
                value = value if value in {"high", "low"} else None
            elif field == "product_type":
                # Un valore fuori elenco non deve cancellare la categoria
                # gia' ricavata dalle regole.
                value = value if value in PRODUCT_TYPES and not self.title_subcategory else None
            elif field == "sottocategoria":
                # Solo sottocategorie del vocabolario, e mai contro il titolo.
                value = value if value in _ALLOWED_SUBCATEGORIES and not self.title_subcategory else None
            if value:
                setattr(self, field, value)
        if self.title_subcategory:
            self.sottocategoria = self.title_subcategory
            self.product_type = _SUBCATEGORY_PRODUCT_TYPES.get(self.title_subcategory, "abbigliamento")
        elif self.sottocategoria in _SUBCATEGORY_PRODUCT_TYPES:
            self.product_type = _SUBCATEGORY_PRODUCT_TYPES[self.sottocategoria]
        if self.product_type not in PRODUCT_TYPES:
            self.product_type = None
        self.size = _contextual_size(self.size, self.product_type, self.sottocategoria)
        self.material = _implied_material(self.material, self.sottocategoria, self.source_text)
        # Il titolo di visualizzazione non deve ripetere attributi che ora sono
        # colonne del database. source_title conserva sempre il testo originale.
        self.title = clean_display_title(
            self.source_title,
            brand=self.brand,
            color=self.color,
            material=self.material,
            gender=self.gender,
            age_group=self.age_group,
        )
        if self.model_title:
            self.model_title = _strip_orphan_color_modifiers(self.model_title, self.source_title)
            self.model_title = clean_display_title(
                self.model_title,
                brand=self.brand,
                color=self.color,
                material=self.material,
                gender=self.gender,
                age_group=self.age_group,
            )
        if self.colorway_name:
            # La colorazione può contenere parole come "chicago", ma mai taglie,
            # marca, materiale, genere o fascia d'età.
            self.colorway_name = clean_display_title(
                self.colorway_name,
                brand=self.brand,
                material=self.material,
                gender=self.gender,
                age_group=self.age_group,
            )
        if self.model_title:
            self.model_title = protect_model_words(self.model_title, self.title, self.colorway_name)
            self.model_title = complete_model_title(
                self.model_title, self.source_title, colorway=self.colorway_name, size=self.size)
        self.clean_title = clean_title(self.title)
        self.data_quality = "ai" if self.product_type and self.sottocategoria else "partial"


def clean_row(row: Mapping[str, Any]) -> Optional[CleanProduct]:
    advertiser_raw = _coalesce_text(row, "advertiser_id", "merchant_id")
    source_product_id = _coalesce_text(row, "id", "merchant_product_id", "product_id")
    raw_title = _safe_display_text(_coalesce_text(row, "title", "product_name", "name"))
    title_without_size = _strip_size_from_title(raw_title) if raw_title else None
    title_for_search = clean_title(raw_title)
    merchant_deep_link = _coalesce_text(row, "link", "merchant_deep_link", "product_url")
    aw_deep_link = _coalesce_text(row, "aw_deep_link")
    regular_price = _parse_price(_coalesce_text(row, "price", "search_price", "store_price"))
    sale_price = _parse_price(_coalesce_text(row, "sale_price"))
    active_price = sale_price if sale_price is not None and sale_price > 0 else regular_price
    if not advertiser_raw or not source_product_id or not raw_title or not title_without_size or not title_for_search or not merchant_deep_link and not aw_deep_link or active_price is None or active_price <= 0:
        return None
    try:
        advertiser_id = int(advertiser_raw)
    except ValueError:
        return None
    # La descrizione visualizzata rimane fedele al feed. Usiamo una copia
    # normalizzata soltanto per classificare e ricercare, senza sovrascriverla.
    description = _safe_display_text(_coalesce_text(row, "description", "product_description", "product_detail"))
    searchable_description = normalized_text(description)
    source_category = normalized_text(_coalesce_text(row, "product_type", "google_product_category", "merchant_category"))
    feed_brand = _normalize_brand(_coalesce_text(row, "brand", "brand_name"))
    # Ordine delle prove: titolo (senza marca), categoria del negozio, descrizione,
    # poi tutte le altre colonne testuali del feed.
    extra_fields = _descriptive_extra_fields(row)
    extra_text = normalized_text(" . ".join(extra_fields.values()))
    evidence = (
        _without_brand(title_for_search, feed_brand), source_category,
        normalized_text(_main_description(description)), _without_brand(extra_text, feed_brand),
    )
    # Una parola chiave nel titolo ("Jeans", "Clog", "Desert Boot") e' la prova
    # piu' forte: la conserviamo anche dopo la revisione di Gemini.
    title_subcategory = _positional_rule_match(evidence[:1], _SUBCATEGORY_RULES)
    if title_subcategory in _GENERIC_FOOTWEAR:
        title_subcategory = _positional_rule_match(evidence[:1], _SPECIFIC_FOOTWEAR_RULES) or title_subcategory
    subcategory = title_subcategory or _positional_rule_match(evidence[1:], _SUBCATEGORY_RULES)
    # "Scarpe" da sola non dice che tipo di scarpa e': resta come prima ipotesi
    # ma Gemini puo' precisarla (es. "Timberland Scarpe Authentic Mid" -> stivali).
    if title_subcategory == "scarpe":
        title_subcategory = None
    # La sottocategoria e' piu' affidabile di parole generiche nella descrizione
    # (es. una giacca non deve diventare "accessori" solo perche' il testo cita accessori).
    product_type = _SUBCATEGORY_PRODUCT_TYPES.get(subcategory, "abbigliamento" if subcategory else None)
    if product_type is None:
        product_type = _positional_rule_match(evidence, _CATEGORY_RULES)
    # Colore: colonna del feed, poi il nome della colorazione nel titolo, solo
    # alla fine la descrizione (che cita spesso dettagli: "manico nero").
    # In "A/B/C" il colore principale e' il primo: se il primo non e' un colore
    # riconoscibile ("Bog Down/Egret/Black") non si prende il terzo, si passa
    # alla descrizione (e a Gemini, con prova).
    title_for_color = evidence[0]
    # La barra separa colori solo tra due parole ("Curcuma/Off White"); in un
    # codice di modello ("CWU-45/P", "1/2 Zip") fa parte del nome.
    color_list = re.search(r"[^\W\d_]{2}\s*(/)\s*[^\W\d_]{2}", raw_title or "")
    if color_list:
        title_for_color = _without_brand(clean_title(raw_title[:color_list.start(1)]), feed_brand)
    title_color = _title_colorway_color(title_for_color)
    column_color = _known_canonical_value(_coalesce_text(row, "color", "colour"), _COLOR_DETECTION_RULES)
    color = column_color or title_color or _positional_rule_match(evidence[1:], _COLOR_DETECTION_RULES)
    evidence_color = column_color or title_color
    material = _known_canonical_value(_coalesce_text(row, "material", "fabric", "fashion:material"), _MATERIAL_RULES) or _explicit_material(description) or _positional_rule_match(evidence, _MATERIAL_RULES)
    # Il genere scritto in una categoria conta solo se il feed usa categorie per
    # piu' generi (vedi category_gender_is_reliable). Senza l'informazione
    # (riga non passata da awin_sync) le categorie restano valide.
    category_gender_ok = str(row.get(CATEGORY_GENDER_KEY, "1")) == "1"
    non_category_extra = normalized_text(" . ".join(
        value for key, value in extra_fields.items() if _canonical_column(key) not in CATEGORY_COLUMNS))
    gender_evidence = (evidence[0], evidence[2], _without_brand(non_category_extra, feed_brand))
    if category_gender_ok:
        gender_evidence = evidence
    gender = _known_canonical_value(_coalesce_text(row, "gender", "sex"), _GENDER_RULES) or _positional_rule_match(gender_evidence, _GENDER_RULES)
    # Fascia d'eta': stesse prove del genere (categoria solo se distintiva).
    age_group = _known_canonical_value(_coalesce_text(row, "age_group"), _AGE_GROUP_RULES) or _positional_rule_match(gender_evidence, _AGE_GROUP_RULES)
    size = _normalize_size(_coalesce_text(row, "size", "sizes", "available_sizes", "taglia", "fashion:size")) or _extract_size(raw_title or "") or _extract_size(description or "")
    size = _contextual_size(size, product_type, subcategory)
    title = clean_display_title(
        title_without_size,
        brand=_normalize_brand(_coalesce_text(row, "brand", "brand_name")),
        color=color,
        material=material,
        gender=gender,
        age_group=age_group,
    )
    if regular_price is not None and regular_price <= 0:
        regular_price = None
    if sale_price is not None and (sale_price <= 0 or regular_price is None or sale_price >= regular_price):
        sale_price = None
    price = regular_price or sale_price
    if price is None or price <= 0:
        return None
    discount_percentage = round((regular_price - sale_price) / regular_price * 100, 2) if regular_price and sale_price else None
    mpn = _valid_mpn(_coalesce_text(row, "mpn", "model", "manufacturer_part_number"))
    # Impronta dei contenuti usati dall'IA. Prezzo, disponibilita' e taglie
    # disponibili NON entrano qui: cambiano spesso e vanno aggiornati senza IA
    # (vedi CleanProduct.operational_hash). Gli attributi testuali invece
    # invalidano la cache quando il merchant li modifica.
    semantic_values = (
        NORMALIZATION_VERSION, raw_title, searchable_description, _normalize_brand(_coalesce_text(row, "brand", "brand_name")), source_category,
        normalized_text(_coalesce_text(row, "color", "colour")),
        normalized_text(_coalesce_text(row, "material", "fabric", "fashion:material")),
        normalized_text(_coalesce_text(row, "gender", "sex")),
        extra_text,
        f"category-gender:{row.get(CATEGORY_GENDER_KEY, '1')}",
    )
    content_hash = hashlib.sha256("|".join(filter(None, semantic_values)).encode("utf-8")).hexdigest()
    product = CleanProduct(source_product_id=str(source_product_id), advertiser_id=advertiser_id, advertiser_name=normalized_text(_coalesce_text(row, "advertiser_name", "merchant_name")) or "awin", ean=_valid_ean(_coalesce_text(row, "gtin", "ean")), title=title, source_title=raw_title, clean_title=clean_title(title), description=description, brand=_normalize_brand(_coalesce_text(row, "brand", "brand_name")), product_type=product_type, sottocategoria=subcategory, gender=gender, age_group=age_group, color=color, size=size, material=material, price=price, sale_price=sale_price, discount_percentage=discount_percentage, extracted_model=_extract_model(title, mpn), model_title=None, colorway_name=None, model_match_confidence=None, merchant_deep_link=merchant_deep_link, aw_deep_link=aw_deep_link, image_link=_coalesce_text(row, "image_link", "aw_image_url", "merchant_image_url"), extra_image_links=extra_image_links(row), currency=(normalized_text(_coalesce_text(row, "currency")) or "eur").upper(), content_hash=content_hash, data_quality="rules" if product_type and subcategory else "partial")
    product.feed_operational_hash = product._operational_values_hash()
    product.title_subcategory = title_subcategory
    product.evidence_color = evidence_color
    product.color_title_text = _comparable_text(title_for_color) if title_color and not column_color else ""
    # Sfumatura solo dal testo da cui viene il colore (colonna del feed o titolo),
    # mai dalla descrizione, che cita spesso dettagli.
    shade_text = _coalesce_text(row, "color", "colour") if column_color else (title_for_color if title_color else None)
    product.color_name, product.color_shade = feed_color_shade(shade_text, color)
    product.feed_colors = explicit_feed_colors(_coalesce_text(row, "color", "colour"), raw_title)
    product.brand_from_feed = feed_brand is not None
    product.extra_fields = extra_fields
    product.source_text = _comparable_text(" . ".join(filter(None, (
        raw_title, description, _coalesce_text(row, "product_type", "google_product_category", "merchant_category"),
        _coalesce_text(row, "brand", "brand_name"), _coalesce_text(row, "color", "colour"),
        _coalesce_text(row, "material", "fabric", "fashion:material"), _coalesce_text(row, "gender", "sex"),
        _coalesce_text(row, "age_group"), _coalesce_text(row, "size", "sizes", "available_sizes", "taglia", "fashion:size"),
        *extra_fields.values(),
    ))))
    product.material = _implied_material(product.material, product.sottocategoria, product.source_text)
    # Prove ammesse per genere ed eta': mai il nome della marca ("Selected Homme"
    # non dice che quel capo e' da uomo) e le categorie solo se distintive.
    product.gender_source_text = _comparable_text(" . ".join(filter(None, (
        _brand_pattern(feed_brand).sub(" ", raw_title or "") if feed_brand else raw_title,
        description, _coalesce_text(row, "gender", "sex"), _coalesce_text(row, "age_group"),
        *(value for key, value in extra_fields.items()
          if category_gender_ok or _canonical_column(key) not in CATEGORY_COLUMNS),
    ))))
    return product


def harmonize_colorway_colors(products: Iterable[CleanProduct]) -> int:
    """Stesso nome di colorazione = stesso colore, per tutti i prodotti.

    Se nella stessa importazione un nome di colorazione ("Chestnut") ha gia' un
    colore verificato su altri articoli, e tutti concordano, gli articoli con
    quella colorazione e colore vuoto ricevono lo stesso colore. Non cambia mai
    un colore gia' presente e non decide nulla se i colori sono discordanti.
    Restituisce il numero di colori completati.
    """
    products = list(products)
    colors_by_colorway: dict[str, set[str]] = {}
    for product in products:
        key = normalized_text(product.colorway_name)
        if key and product.color:
            colors_by_colorway.setdefault(key, set()).add(product.color)
    filled = 0
    for product in products:
        key = normalized_text(product.colorway_name)
        known = colors_by_colorway.get(key or "")
        if not product.color and known and len(known) == 1:
            product.color = next(iter(known))
            filled += 1
    return filled


def _colorway_phrases(colorway: Optional[str]) -> set[tuple[str, ...]]:
    """Il nome della colorazione e la sua versione senza i colori standard
    ("Clear Cream" -> "clear cream" e "clear": "Cream" e' gia' stato tolto dal titolo)."""
    tokens = tuple(_model_tokens(colorway))
    without_colors = tuple(token for token in tokens if token not in _COLOR_TERMS)
    return {phrase for phrase in (tokens, without_colors) if phrase}


def _strip_colorway_suffix(text: Optional[str], phrases: Iterable[tuple[str, ...]]) -> Optional[str]:
    """Toglie dalla fine del titolo un nome di colorazione completo (mai parole sciolte)."""
    if not text:
        return text
    words = text.split()
    changed = True
    while changed:
        changed = False
        tokens = [(_model_tokens(word) or [""])[0] for word in words]
        for phrase in sorted(phrases, key=len, reverse=True):
            if len(words) > len(phrase) and tuple(tokens[-len(phrase):]) == phrase:
                words = words[:-len(phrase)]
                changed = True
                break
    return " ".join(words)


def harmonize_colorway_names(products: Iterable[CleanProduct]) -> int:
    """Nomi di colorazione imparati dall'importazione, per marca.

    Se un articolo ha un nome di colorazione riconosciuto ("Deep Truffle"), lo
    stesso nome viene tolto dalla fine del titolo degli altri articoli della
    stessa marca dove Gemini non l'aveva separato ("Jeans Ross Deep Truffle" ->
    "Jeans Ross"). Si toglie solo il nome completo, in fondo al titolo.
    """
    products = list(products)
    phrases_by_brand: dict[str, set[tuple[str, ...]]] = {}
    for product in products:
        if product.colorway_name:
            phrases_by_brand.setdefault(product.brand or "", set()).update(_colorway_phrases(product.colorway_name))
    changed = 0
    for product in products:
        phrases = phrases_by_brand.get(product.brand or "", set())
        for field in ("model_title", "title"):
            before = getattr(product, field)
            after = _strip_colorway_suffix(before, phrases)
            if after != before:
                setattr(product, field, after)
                changed += 1
    return changed


# Sigle di genere davanti al nome del modello ("UGG Ciabatta W Tasman").
_GENDER_INITIAL_VALUES = {"W": "donna", "M": "uomo"}


def harmonize_gender_initials(products: Iterable[CleanProduct]) -> int:
    """Sigle di genere imparate per marca dall'importazione.

    Una "W" o una "M" isolata nel titolo da sola non basta. Ma se nella stessa
    importazione, per la stessa marca, gli articoli con quella sigla hanno un
    genere verificato (W -> donna, M -> uomo) e tutti concordano, la sigla vale
    anche per gli articoli della stessa marca dove Gemini non era certo.
    """
    products = list(products)
    def initials(product: CleanProduct) -> set[str]:
        return {word for word in re.findall(r"[A-Za-z]+", product.source_title or "") if word in _GENDER_INITIAL_VALUES}
    learned: dict[tuple[str, str], set[str]] = {}
    for product in products:
        for initial in initials(product):
            if product.gender:
                learned.setdefault((product.brand or "", initial), set()).add(product.gender)
    filled = 0
    for product in products:
        found = initials(product)
        if product.gender or len(found) != 1:
            continue
        initial = next(iter(found))
        genders = learned.get((product.brand or "", initial), set())
        if genders == {_GENDER_INITIAL_VALUES[initial]}:
            product.gender = _GENDER_INITIAL_VALUES[initial]
            filled += 1
    return filled


def harmonize_import(products: Iterable[CleanProduct]) -> None:
    """Regole di coerenza su tutti i prodotti della stessa importazione."""
    products = list(products)
    harmonize_colorway_names(products)
    harmonize_colorway_colors(products)
    harmonize_gender_initials(products)


class EnrichmentBatch(dict):
    """Risultato di un blocco Gemini (hash -> campi) con i token consumati."""

    prompt_tokens: int = 0
    output_tokens: int = 0


# Campi che Gemini compila con valore, prova testuale e certezza.
_EVIDENCE_FIELDS = ("brand", "product_type", "sottocategoria", "gender", "age_group", "color", "size", "material")
# Per questi campi la prova viene confrontata con il vocabolario: se la frase
# citata indica un valore diverso ("blue stitch" per un colore "marrone"), il
# valore viene scartato.
_FIELD_VOCABULARY = {
    "gender": _GENDER_RULES, "age_group": _AGE_GROUP_RULES, "color": _COLOR_RULES,
    "material": _MATERIAL_RULES, "sottocategoria": _SUBCATEGORY_RULES,
}


def verified_gemini_value(field: str, answer: Any, product: CleanProduct) -> Optional[str]:
    """Accetta un valore di Gemini solo con prova verificabile e certezza alta.

    Criteri oggettivi, uguali per ogni prodotto:
    1. Gemini deve dichiarare certainty="alta";
    2. la prova ("evidence") deve essere una frase presente davvero nel feed
       (titolo, descrizione o un'altra colonna dell'articolo);
    3. se la prova contiene un termine del vocabolario, deve indicare lo stesso
       valore restituito (nessuna contraddizione).
    """
    if not isinstance(answer, Mapping):
        return None
    value = normalized_text(answer.get("value"))
    evidence = _comparable_text(answer.get("evidence"))
    certainty = normalized_text(answer.get("certainty"))
    if not value or certainty not in {"alta", "high"} or not evidence.strip():
        return None
    demographic = field in {"gender", "age_group"}
    allowed_text = product.gender_source_text if demographic else product.source_text
    if evidence not in (allowed_text or ""):
        return None
    rules = _FIELD_VOCABULARY.get(field)
    if rules:
        stated = _positional_rule_match((evidence.strip(),), rules)
        canonical = _known_canonical_value(value, rules)
        if stated and canonical and stated != canonical:
            return None
    return value


def _evidence_schema() -> types.Schema:
    text = types.Schema(type=types.Type.STRING, nullable=True)
    return types.Schema(type=types.Type.OBJECT, nullable=True, properties={
        "value": text, "evidence": text,
        "certainty": types.Schema(type=types.Type.STRING, enum=["alta", "media", "bassa"], nullable=True),
    })


# Schema imposto alla risposta di Gemini: il JSON esce sempre ben formato e con
# i campi attesi (prima un blocco poteva fallire per una virgola di troppo).
_GEMINI_RESPONSE_SCHEMA = types.Schema(type=types.Type.ARRAY, items=types.Schema(
    type=types.Type.OBJECT, required=["hash"],
    properties={
        "hash": types.Schema(type=types.Type.STRING),
        **{field: _evidence_schema() for field in _EVIDENCE_FIELDS},
        "model_title": types.Schema(type=types.Type.STRING, nullable=True),
        "colorway_name": types.Schema(type=types.Type.STRING, nullable=True),
        "model_match_confidence": types.Schema(type=types.Type.STRING, enum=["high", "low"], nullable=True),
    },
))


def parse_json_list(text: Optional[str]) -> list:
    """Legge la lista JSON di Gemini, riparando gli errori di formato innocui
    (virgole prima di una parentesi di chiusura, testo attorno al JSON)."""
    raw = (text or "").strip() or "[]"
    candidates = [raw]
    start, end = raw.find("["), raw.rfind("]")
    if start != -1 and end > start:
        candidates.append(raw[start:end + 1])
    for candidate in candidates:
        for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
            try:
                parsed = json.loads(attempt)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, list):
                return parsed
    raise ValueError("Gemini ha restituito un JSON non leggibile o che non e' una lista di prodotti.")


def enrich_with_gemini(products: list[CleanProduct], api_key: str, model: str) -> EnrichmentBatch:
    if not products:
        return EnrichmentBatch()
    client = gemini_client(api_key)
    payload = [
        {
            "hash": item.content_hash,
            "source_title": item.source_title,
            "description": item.description,
            "other_fields": item.extra_fields,
            "merchant_name": item.advertiser_name,
            "known_brand": item.brand,
            "known_product_type": item.product_type,
            "known_sottocategoria": item.sottocategoria,
            "known_gender": item.gender,
            "known_age_group": item.age_group,
            "known_color": item.color,
            "known_size": item.size,
            "known_material": item.material,
        }
        for item in products
    ]
    prompt = """Sei un catalogatore di prodotti moda per un e-commerce italiano.
Per ogni prodotto leggi TUTTO il testo disponibile: source_title, description e
other_fields (colonne aggiuntive del feed, dove un dato puo essere finito per
errore). I campi known_* sono ipotesi automatiche: verificale, non copiarle.

Restituisci SOLO JSON: una lista di oggetti, uno per hash, con questa forma:
{"hash": "...",
 "brand": {"value": ..., "evidence": ..., "certainty": ...},
 "product_type": {...}, "sottocategoria": {...}, "gender": {...},
 "age_group": {...}, "color": {...}, "size": {...}, "material": {...},
 "model_title": ..., "colorway_name": ..., "model_match_confidence": ...}

REGOLA DELLA PROVA (vale per ogni campo e ogni prodotto):
- "evidence" e la frase ESATTA, copiata carattere per carattere dal testo del
  prodotto, che dimostra il valore (es. "Woman", "in pelle scamosciata",
  "Deep Burgundy"). Mai parafrasare, tradurre o inventare la frase.
- "certainty" e "alta" solo se una persona esperta, leggendo quella frase,
  arriverebbe senza dubbi allo stesso valore. Altrimenti "media" o "bassa".
- Se non c'e una frase che dimostri il valore con certezza, metti value=null.
  Un campo vuoto e sempre meglio di un dato non sicuro: verranno accettati
  SOLO i valori con certainty "alta" e una evidence presente nel testo.
- Puoi DEDURRE un valore che non e scritto in modo letterale solo quando la
  deduzione e oggettiva: un nome commerciale di colore ha un colore base
  riconoscibile (es. "Navy" -> blu, "Bordeaux" -> rosso), una sigla di genere
  usata nel nome del modello indica il genere, un tipo di capo implica la
  categoria. Non dedurre mai da stile, prezzo, taglia o colore.

VALORI AMMESSI (italiano, minuscolo, senza accenti):
- product_type: abbigliamento, scarpe, accessori, altro.
- sottocategoria: una di __SUBCATEGORIES__. Scegli il tipo reale
  dell'articolo, anche quando il negozio usa una parola generica come
  "sneakers" o "scarpe" per ogni calzatura: zoccoli, sabot, mule, slide e
  pantofole sono "ciabatte"; scarponcini e stivaletti alla caviglia sono
  "stivali"; i jeans sono "jeans".
- gender: donna, uomo, unisex, bambino.
- age_group: adulto, bambino (bambino solo con segnali espliciti come kids,
  junior, boys, girls o una categoria infantile).
- color: il colore PRINCIPALE, uno di nero, bianco, grigio, blu, rosso, verde,
  giallo, rosa, viola, arancione, marrone, beige, multicolore. Quando il nome
  elenca piu colori ("A/B/C") il principale e il primo. Ignora il colore di
  dettagli, loghi, cuciture, lacci e suola. Un colore dentro il nome di un
  disegno o di una stampa ("Gold Tooth", "Shark Mouth") non e il colore
  dell'articolo: se il titolo dice anche il colore d'insieme ("Blacked Out",
  "All Black") usa quello e cita come prova solo quelle parole.
- material: il materiale principale ESTERNO, uno di __MATERIALS__.
  Ignora suola, fodera e dettagli. "A maglia"/"knit" indica la lavorazione,
  non la lana. Il materiale va sempre scritto nel testo.
- size: la taglia come scritta nel feed (xs, s, m, 42, taglia unica...).
- brand: la marca reale; il negozio non e la marca, salvo che produca
  l'articolo con il proprio marchio.

MODELLO (senza prova, ma con regole rigide):
- model_title: nome del modello SENZA marca, colore, taglia, materiale o
  genere, usando SOLO parole presenti nel titolo originale (puoi aggiungere il
  nome italiano del capo). Non correggere, tradurre o accorciare i nomi propri
  del modello. Se il titolo non contiene un nome di modello, null.
- colorway_name: il nome commerciale COMPLETO della colorazione, cioe' tutte
  le parole del titolo che descrivono il colore o la finitura dell'articolo e
  non il modello (es. "Deep Truffle", "Rootbeer", "Clear Cream", "Burnt Cedar",
  "Summit Gold", "Washed"). Queste parole non devono mai stare in model_title.
  Le parole che identificano il modello (nomi propri, numeri, versioni) vanno
  sempre in model_title, anche se non sai a cosa si riferiscono.
- model_match_confidence: "high" solo se titolo o descrizione identificano un
  modello preciso, altrimenti "low".

""".replace("__SUBCATEGORIES__", ", ".join(sorted(_ALLOWED_SUBCATEGORIES))).replace(
        "__MATERIALS__", ", ".join(rule[0] for rule in _MATERIAL_RULES)) + json.dumps(payload, ensure_ascii=False)
    # Nessun try/except generico: gli errori (anche un 429 di quota) risalgono
    # al chiamante, che ritenta i limiti di quota e registra gli altri fallimenti.
    response = client.models.generate_content(
        model=model, contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=_GEMINI_RESPONSE_SCHEMA),
    )
    try:
        parsed = parse_json_list(response.text)
    except ValueError:
        # Risposta illeggibile: si divide il blocco e si ritenta ogni meta',
        # invece di perdere tutti i prodotti del blocco.
        if len(products) == 1:
            raise
        middle = len(products) // 2
        first = enrich_with_gemini(products[:middle], api_key, model)
        second = enrich_with_gemini(products[middle:], api_key, model)
        merged = EnrichmentBatch({**first, **second})
        merged.prompt_tokens = first.prompt_tokens + second.prompt_tokens
        merged.output_tokens = first.output_tokens + second.output_tokens
        return merged
    by_hash = {item.content_hash: item for item in products}
    result = EnrichmentBatch()
    for item in parsed:
        if not isinstance(item, dict) or item.get("hash") not in by_hash:
            continue
        product = by_hash[item["hash"]]
        fields = {field: verified_gemini_value(field, item.get(field), product) for field in _EVIDENCE_FIELDS}
        color_answer = item.get("color")
        if fields.get("color") and isinstance(color_answer, Mapping) and product.color_title_text:
            evidence = _comparable_text(color_answer.get("evidence"))
            if evidence.strip() and evidence in product.color_title_text:
                fields["color_from_title"] = "1"
        for field in ("model_title", "colorway_name", "model_match_confidence"):
            fields[field] = normalized_text(item.get(field))
        result[str(item["hash"])] = fields
    usage = getattr(response, "usage_metadata", None)
    result.prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    result.output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    return result
