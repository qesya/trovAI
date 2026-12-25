"""Stampe dei prodotti: cosa raffigurano, per cercarle con qualsiasi soggetto.

Ogni grafica stampata (non il logo del marchio, non una fantasia su tutto il tessuto) e' una
riga di ``catalog_product_prints``: posizione, grandezza, tipo, stile, testo scritto, scena e una
descrizione libera, piu' il suo vettore (stesso modello e dimensioni della domanda).

I soggetti (le cose e gli esseri raffigurati) sono nodi di un albero che cresce da solo
(``print_subject_vocabulary``): "cavalli" e "horse" diventano cavallo, che sta sotto animale.
``catalog_print_subjects`` tiene per ogni stampa i suoi soggetti e tutti i nodi sopra di loro,
cosi' chi cerca "animali" trova anche il cavallo.

Regola del sito: i soggetti FILTRANO (devono stare tutti sulla stessa stampa), il resto
(scena, stile, colori, descrizione) ORDINA soltanto.

I soggetti si leggono insieme alla voce "con stampa" (stessa chiamata a Gemini, nessuna in piu').
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, Iterable, Mapping

from trovai_pipeline.catalog_features import comparable
from trovai_pipeline.image_embeddings import DIMENSIONS, MODEL_NAME

PRINT_FEATURE = "con stampa"
# Voci del capo che vengono dalle grafiche: tecnica -> voce.
# "tessuta": lavorata nella maglia o nel tessuto (jacquard, intarsio); "impressa": in rilievo o incisa
# (goffrata, stampata a caldo sulla pelle, stampata nella gomma). Nessuna delle due e' un ricamo.
TECHNIQUES = ("stampata", "ricamata", "applicata", "tessuta", "impressa")
TECHNIQUE_FEATURES = {"stampata": "con stampa", "ricamata": "ricamato", "applicata": "con applicazioni"}
GRAPHIC_FEATURES = ("con stampa", "ricamato", "con applicazioni")
LOGO_FEATURES = ("con logo", "logo piccolo", "logo standard", "logo grande")
PRINT_LOGO = "logo del marchio"
FALLBACK_PARENT = "oggetto"
MAX_SUBJECTS_PER_PRINT = 6
# Soggetto principale: occupa almeno un quarto della grafica in larghezza o in altezza. Quelli piu' piccoli sono
# dettagli: restano nella descrizione e li ordinano i vettori delle immagini, non filtrano.
MIN_SUBJECT_SHARE = 0.25
MAX_PRINTS_PER_PRODUCT = 4
# Posizioni dove sul capo c'e' un posto solo (a differenza di maniche, fianchi, gambe: destra e sinistra).
SINGLE_POSITIONS = ("petto", "schiena", "fronte intero", "linguetta")
POSITIONS = ("petto", "schiena", "manica", "fronte intero", "gamba", "fianco", "tallone", "linguetta", "interno",
             "altro")
# Un logo o una grafica che indossando non si vede (soletta, etichetta, colletto interno, fodera)
# non e' una caratteristica del capo: non si salva.
INSIDE = "interno"
# Parole che Gemini usa al posto di quelle della lista: si riportano alla posizione giusta.
POSITION_WORDS = (
    (INSIDE, ("intern", "soletta", "sottopiede", "plantare", "fodera", "etichett", "colletto interno", "dentro")),
    ("fianco", ("fianco", "lato", "later", "side")),
    ("tallone", ("tallone", "tacco", "heel", "retro della scarpa")),
    ("linguetta", ("linguetta", "lingua", "tongue")),
    ("schiena", ("schiena", "retro", "dietro", "back")),
    ("manica", ("manica", "maniche", "braccio", "polsino", "sleeve")),
    ("gamba", ("gamba", "coscia", "ginocchio")),
    ("petto", ("petto", "cuore", "chest", "taschino")),
    ("fronte intero", ("fronte", "davanti", "frontale", "centro", "front", "tomaia", "patta")),
)


def position_of(value: Any) -> str | None:
    """Posizione sul capo nella lista, anche quando Gemini usa un'altra parola ("soletta" -> interno)."""
    clean = comparable(value)
    if not clean:
        return None
    if clean in POSITIONS:
        return clean
    for position, words in POSITION_WORDS:
        if any(word in clean for word in words):
            return position
    return "altro"
SIZES = ("piccola", "media", "grande")
KINDS = ("disegno", "fotografia", "scritta", "grafica astratta")
# Segnali di una scritta difficile da leggere (passo 2.2, decisione 1): fatti che si vedono, non un
# giudizio del modello su se stesso. Con almeno uno la scritta va all'analisi profonda.
# Com'e' disegnata una grafica: sagoma piatta (basta Gemini) o illustrazione (analisi profonda).
RENDERINGS = ("piatta", "illustrata")
TEXT_SIGNALS = ("carattere decorativo", "curva o deformata", "coperta o tagliata", "lettere incerte")

# Albero di partenza: nodo -> (nodo sopra, sinonimi). Gemini aggiunge i nodi che mancano.
# Niente colori ("rosa"), azioni o momenti (tramonto, notte): quelli ordinano soltanto.
DEFAULT_SUBJECTS: dict[str, tuple[str | None, tuple[str, ...]]] = {
    # Esseri viventi: animali e persone (chi chiede "il logo di un essere vivente" vede gli uni e le altre).
    "essere vivente": (None, ("esseri viventi", "creatura", "creature", "living being")),
    "animale": ("essere vivente", ("animali", "animal", "animals")),
    "felino": ("animale", ("felini", "feline", "big cat")),
    "cavallo": ("animale", ("puledro", "horse", "pony")),
    "cane": ("animale", ("cucciolo", "dog", "puppy")),
    "gatto": ("felino", ("gattino", "cat", "kitten")),
    "tigre": ("felino", ("tiger",)),
    # Animali che sono anche nomi di marche (Puma, Jaguar): "felpa con un puma" e' un disegno.
    "puma": ("felino", ("cougar", "coguaro")),
    "giaguaro": ("felino", ("jaguar",)),
    "coccodrillo": ("animale", ("crocodile", "alligatore", "alligator")),
    "leone": ("felino", ("lion",)),
    "orso": ("animale", ("bear",)),
    "lupo": ("animale", ("wolf",)),
    "volpe": ("animale", ("fox",)),
    "uccello": ("animale", ("bird", "rondine")),
    "aquila": ("uccello", ("eagle",)),
    "stormo": ("uccello", ("flock",)),
    "farfalla": ("animale", ("butterfly",)),
    "pesce": ("animale", ("fish",)),
    "squalo": ("pesce", ("shark",)),
    "banco di pesci": ("pesce", ("school of fish",)),
    "gregge": ("animale", ("flock of sheep",)),
    "mandria": ("animale", ("bestiame", "herd", "cattle")),
    "delfino": ("animale", ("dolphin",)),
    "serpente": ("animale", ("snake",)),
    "dinosauro": ("animale", ("dinosaur", "t rex")),
    "unicorno": ("animale", ("unicorn",)),
    "drago": ("animale", ("dragon",)),
    "persona": ("essere vivente", ("persone", "people", "person")),
    "folla": ("persona", ("gente", "moltitudine", "pubblico", "crowd")),
    "bambino": ("persona", ("bambina", "bimbo", "bimba", "ragazzino", "kid", "child")),
    "donna": ("persona", ("ragazza", "woman", "girl")),
    "uomo": ("persona", ("ragazzo", "man", "boy")),
    "volto": ("persona", ("viso", "faccia", "ritratto", "face", "portrait")),
    "personaggio": (None, ("cartone animato", "fumetto", "character", "cartoon")),
    "paesaggio": (None, ("panorama", "landscape")),
    "mare": ("paesaggio", ("oceano", "sea", "ocean")),
    "spiaggia": ("paesaggio", ("beach",)),
    "onda": ("mare", ("wave",)),
    "montagna": ("paesaggio", ("vetta", "alpi", "mountain")),
    "bosco": ("paesaggio", ("foresta", "forest")),
    "citta": ("paesaggio", ("skyline", "city")),
    "deserto": ("paesaggio", ("desert",)),
    "lago": ("paesaggio", ("lake",)),
    "isola": ("paesaggio", ("island",)),
    "natura": (None, ("nature",)),
    # Le piante sono esseri viventi e anche natura (secondo nodo sopra: EXTRA_PARENTS).
    "pianta": ("essere vivente", ("piante", "vegetale", "vegetali", "plant", "plants")),
    "fiore": ("pianta", ("flower",)),
    "albero": ("pianta", ("tree",)),
    "palma": ("albero", ("palm",)),
    "foglia": ("pianta", ("leaf",)),
    "sole": ("natura", ("sun",)),
    "luna": ("natura", ("moon",)),
    "stella": ("natura", ("star",)),
    "pianeta": ("natura", ("planet", "spazio", "space")),
    "sport": (None, ("sportivo",)),
    "calcio": ("sport", ("pallone", "pallone da calcio", "calciatore", "football", "soccer")),
    "basket": ("sport", ("pallacanestro", "basketball")),
    "tennis": ("sport", ()),
    "surf": ("sport", ("surfista", "tavola da surf", "surfer")),
    "skateboard": ("sport", ("skate", "skater")),
    "boxe": ("sport", ("pugilato", "boxing")),
    "veicolo": (None, ("mezzo di trasporto", "vehicle")),
    "auto": ("veicolo", ("automobile", "macchina", "car")),
    "moto": ("veicolo", ("motocicletta", "motorbike", "motorcycle")),
    "bicicletta": ("veicolo", ("bici", "bike", "bicycle")),
    "aereo": ("veicolo", ("airplane", "plane")),
    "barca": ("veicolo", ("barca a vela", "nave", "veliero", "boat", "ship")),
    # Gruppi: tanti soggetti dello stesso tipo sono UN soggetto con il nome collettivo (e il tipo in "di").
    "flotta": ("barca", ("flottiglia", "fleet")),
    "treno": ("veicolo", ("train",)),
    "cibo": (None, ("food",)),
    "pizza": ("cibo", ()),
    "frutta": ("cibo", ("frutto", "fruit")),
    "gelato": ("cibo", ("ice cream",)),
    "edificio": (None, ("palazzo", "building")),
    "simbolo": (None, ("symbol",)),
    "cuore": ("simbolo", ("heart",)),
    "teschio": ("simbolo", ("skull",)),
    "croce": ("simbolo", ("cross",)),
    "fulmine": ("simbolo", ("lightning",)),
    "smile": ("simbolo", ("smiley", "faccina", "emoji")),
    "musica": (None, ("music",)),
    "chitarra": ("musica", ("guitar",)),
    "oggetto": (None, ("object",)),
    # Il logo del marchio DENTRO una grafica (un Nike dentro un paesaggio) e' un soggetto di quella
    # stampa: il sito puo' cercarlo dentro ("montagna, logo del marchio") o fuori ("!logo del marchio").
    "logo del marchio": (None, ("logo", "logo del brand", "brand logo", "marchio")),
    "astratto": (None, ("forme geometriche", "abstract")),
    # --- Fase 1.3 (19/12/2026): soggetti comuni sui vestiti, per avere meno nodi doppioni creati da
    # Gemini. Niente parole che nella domanda hanno un altro senso: colori ("rosa", "tartaruga",
    # "color cielo", "verde mela", "giallo limone", "color caffe'"), categorie e usi ("occhiali",
    # "orologio", "golf", "cappellino da baseball", "giacca da sci", "pantofole da casa"), parole
    # comuni ("ancora"), motivi del tessuto ("trapuntato a diamante").
    # Felini, rettili, insetti, animali marini: nodi intermedi (chi chiede "felino" vede tigri e gatti).
    "leopardo": ("felino", ()),
    "pantera": ("felino", ("panther", "pantera nera")),
    "ghepardo": ("felino", ("cheetah",)),
    "rettile": ("animale", ("rettili", "reptile")),
    "lucertola": ("rettile", ("geco", "lizard", "gecko")),
    "camaleonte": ("rettile", ("chameleon",)),
    "tartaruga marina": ("rettile", ("testuggine", "turtle", "sea turtle")),
    "insetto": ("animale", ("insetti", "insect", "bug")),
    "ape": ("insetto", ("calabrone", "honeybee")),
    "coccinella": ("insetto", ("ladybug",)),
    "libellula": ("insetto", ("dragonfly",)),
    "ragno": ("animale", ("spider", "ragnatela")),
    "scorpione": ("animale", ("scorpion",)),
    "animale marino": ("animale", ("animali marini", "sea creature")),
    "polpo": ("animale marino", ("piovra", "octopus")),
    "medusa": ("animale marino", ("jellyfish",)),
    "granchio": ("animale marino", ("crab",)),
    "balena": ("animale marino", ("whale",)),
    "orca": ("animale marino", ("orca whale", "killer whale")),
    "gufo": ("uccello", ("civetta", "owl")),
    "pappagallo": ("uccello", ("parrot", "ara")),
    "pinguino": ("uccello", ("penguin",)),
    "fenicottero": ("uccello", ("flamingo",)),
    "cigno": ("uccello", ("swan",)),
    "corvo": ("uccello", ("cornacchia", "raven")),
    "colibri": ("uccello", ("hummingbird",)),
    "gallo": ("uccello", ("rooster", "gallina")),
    "coniglio": ("animale", ("coniglietto", "lepre", "bunny", "rabbit")),
    "panda": ("animale", ()),
    "koala": ("animale", ()),
    "elefante": ("animale", ("elephant",)),
    "giraffa": ("animale", ("giraffe",)),
    "zebra": ("animale", ()),
    "scimmia": ("animale", ("monkey", "scimpanze", "gorilla")),
    "cervo": ("animale", ("renna", "alce", "deer", "reindeer")),
    "toro": ("animale", ("bull", "bufalo")),
    "mucca": ("animale", ("cow",)),
    "maiale": ("animale", ("pig", "maialino")),
    "pecora": ("animale", ("agnello", "sheep", "lamb")),
    "capra": ("animale", ()),
    "rana": ("animale", ("frog", "rospo")),
    "fenice": ("animale", ("phoenix",)),
    # Persone e personaggi di fantasia (mai personaggi famosi: quelli li riconosce Gemini come tali).
    "astronauta": ("persona", ("astronaut", "cosmonauta")),
    "pirata": ("persona", ("pirate",)),
    "cowboy": ("persona", ()),
    "ninja": ("persona", ()),
    "samurai": ("persona", ()),
    "cavaliere": ("persona", ("knight", "armatura")),
    "clown": ("persona", ("pagliaccio",)),
    "angelo": ("personaggio", ("angel", "cherubino")),
    "diavolo": ("personaggio", ("demone", "devil", "demon")),
    "sirena": ("personaggio", ("mermaid",)),
    "robot": ("personaggio", ("androide", "cyborg")),
    "alieno": ("personaggio", ("alien", "extraterrestre", "ufo")),
    "fantasma": ("personaggio", ("ghost", "spettro")),
    "mostro": ("personaggio", ("monster",)),
    "supereroe": ("personaggio", ("superhero", "supereroina")),
    "scheletro": ("simbolo", ("skeleton", "ossa")),
    # Piante e natura.
    "girasole": ("fiore", ("sunflower",)),
    "tulipano": ("fiore", ("tulip",)),
    "cactus": ("pianta", ("cacti", "succulenta")),
    "fungo": ("pianta", ("funghi", "mushroom")),
    "quadrifoglio": ("pianta", ("trifoglio", "clover", "shamrock")),
    "foglia di cannabis": ("pianta", ("marijuana", "cannabis", "weed")),
    "nuvola": ("natura", ("nuvole", "cloud")),
    "arcobaleno": ("natura", ("rainbow",)),
    "fiocco di neve": ("natura", ("snowflake",)),
    "fiamma": ("natura", ("fuoco", "fiamme", "fire", "flames")),
    "cielo stellato": ("natura", ("starry sky", "notte stellata")),
    "galassia": ("pianeta", ("galaxy", "nebulosa", "universo")),
    "vulcano": ("paesaggio", ("volcano",)),
    "cascata": ("paesaggio", ("waterfall",)),
    # Sport, veicoli, musica.
    "hockey": ("sport", ()),
    "karate": ("sport", ("arti marziali", "judo", "kung fu", "martial arts")),
    "camion": ("veicolo", ("truck", "furgone")),
    "autobus": ("veicolo", ("bus", "pullman")),
    "razzo": ("veicolo", ("rocket", "navicella", "astronave", "spaceship")),
    "elicottero": ("veicolo", ("helicopter",)),
    "trattore": ("veicolo", ("tractor",)),
    "pianoforte": ("musica", ("piano", "tastiera")),
    "microfono": ("musica", ("microphone",)),
    "cuffie": ("musica", ("headphones",)),
    "nota musicale": ("musica", ("note musicali", "music note")),
    "tamburo": ("musica", ("drum", "batteria musicale")),
    "disco in vinile": ("musica", ("giradischi",)),
    # Cibo.
    "hamburger": ("cibo", ("burger",)),
    "sushi": ("cibo", ()),
    "ciambella": ("cibo", ("donut", "doughnut")),
    "torta": ("cibo", ("cake", "cupcake", "pasticcino")),
    "tazza di caffe": ("cibo", ("tazzina di caffe", "coffee cup")),
    "birra": ("cibo", ("boccale di birra",)),
    "banana": ("frutta", ()),
    "ananas": ("frutta", ("pineapple",)),
    "anguria": ("frutta", ("cocomero", "watermelon")),
    # Edifici.
    "castello": ("edificio", ("castle", "fortezza")),
    "torre": ("edificio", ("tower",)),
    "ponte": ("edificio", ("bridge",)),
    "faro": ("edificio", ("lighthouse",)),
    "piramide": ("edificio", ("pyramid",)),
    # Simboli e oggetti.
    "simbolo della pace": ("simbolo", ("peace", "peace and love")),
    "yin yang": ("simbolo", ("yin e yang",)),
    "infinito": ("simbolo", ("infinity",)),
    "occhio": ("simbolo", ("occhi", "eye")),
    "rosa dei venti": ("simbolo", ("bussola", "compass")),
    "bandiera": ("simbolo", ("flag",)),
    "corona": ("oggetto", ("crown", "diadema")),
    "spada": ("oggetto", ("sword", "pugnale", "dagger", "coltello")),
    "freccia": ("oggetto", ("frecce", "arrow")),
    "ancora nautica": ("oggetto", ("anchor",)),
    "chiave": ("oggetto", ("chiavi", "key")),
    "macchina fotografica": ("oggetto", ("fotocamera", "camera")),
    "videogioco": ("oggetto", ("joystick", "controller", "gamepad", "console")),
    "dado": ("oggetto", ("dadi", "dice")),
    "carta da gioco": ("oggetto", ("carte da gioco", "playing card", "asso")),
    "libro": ("oggetto", ("libri",)),
    "lampadina": ("oggetto", ("light bulb",)),
}


def subject_stem(value: Any) -> str:
    """Forma per confrontare i soggetti: "cavalli" e "cavallo" -> "cavall", "montagne" -> "montagn".

    Le parole in -io fanno il plurale in -i ("teschio" / "teschi", "orologio" / "orologi"): "tesch".
    Stessa regola del sito (web/src/lib/server/prints.ts)."""
    return " ".join(_stem_word(word) for word in comparable(value).split())


def _stem_word(word: str) -> str:
    if len(word) > 4 and word.endswith("io"):
        return word[:-2]
    return word[:-1] if len(word) > 3 else word


def ensure_print_schema(conn) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS print_subject_vocabulary (
            key TEXT PRIMARY KEY,
            parent TEXT,
            synonyms TEXT[] NOT NULL DEFAULT '{}',
            origin TEXT NOT NULL DEFAULT 'predefinita',
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS catalog_product_prints (
            id BIGSERIAL PRIMARY KEY,
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            posizione TEXT,
            grandezza TEXT,
            tipo TEXT,
            stile TEXT,
            testo TEXT,
            scena TEXT,
            descrizione TEXT NOT NULL,
            embedding_model TEXT,
            embedding_dimensions INTEGER,
            embedding vector({DIMENSIONS}),
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS catalog_product_prints_product ON catalog_product_prints (product_id)")
    # Grafiche, non solo stampe: come e' fatta (stampata, ricamata, applicata) e se e' il logo del
    # marchio o una sua parte (il cuore sotto la scritta ARTE): conta come logo, non come stampa.
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS tecnica TEXT")
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS del_marchio BOOLEAN NOT NULL DEFAULT FALSE")
    # Colori della grafica (ordinano soltanto) e riquadro nella foto [ymin, xmin, ymax, xmax] da 0 a 1000:
    # il ritaglio da' alla grafica un vettore d'immagine, piu' fedele della descrizione scritta.
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS colori TEXT[] NOT NULL DEFAULT '{}'")
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS riquadro INTEGER[]")
    conn.execute(f"ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS image_embedding vector({DIMENSIONS})")
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS image_embedding_model TEXT")
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS image_embedding_dimensions INTEGER")
    # Loghi del marchio visti sul capo, con i loro colori: "felpa con logo bianco" filtra qui. Un logo
    # che e' anche una grafica salvata (il cuore di ARTE) la indica in print_id.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_product_logos (
            id BIGSERIAL PRIMARY KEY,
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            print_id BIGINT REFERENCES catalog_product_prints(id) ON DELETE CASCADE,
            colori TEXT[] NOT NULL DEFAULT '{}',
            grandezza TEXT,
            posizione TEXT,
            tecnica TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS catalog_product_logos_product ON catalog_product_logos (product_id)")
    # In quale foto sta la grafica (1 = la principale); per i loghi anche la grandezza misurata
    # (larghezza del logo rispetto al capo nella stessa foto) e il controllo del colore sul ritaglio.
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS foto INTEGER NOT NULL DEFAULT 1")
    # Larghezza del disegno rispetto al capo nella stessa foto (0-1): sul sito i disegni piu' grandi escono prima.
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS larghezza_relativa REAL")
    # Perche' la grandezza non e' misurata (allora decide la parola di Gemini): per il report, cosi' si capisce
    # cosa e' mancato. NULL quando la misura c'e'.
    conn.execute("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS misura_mancante TEXT")
    conn.execute("ALTER TABLE catalog_product_logos ADD COLUMN IF NOT EXISTS misura_mancante TEXT")
    for column in ("riquadro INTEGER[]", "foto INTEGER NOT NULL DEFAULT 1", "larghezza_relativa REAL",
                   "grandezza_misurata TEXT", "colori_pixel TEXT[]", "colore_controllo TEXT",
                   "controllo_versione INTEGER NOT NULL DEFAULT 0"):
        conn.execute(f"ALTER TABLE catalog_product_logos ADD COLUMN IF NOT EXISTS {column}")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_print_subjects (
            print_id BIGINT NOT NULL REFERENCES catalog_product_prints(id) ON DELETE CASCADE,
            subject TEXT NOT NULL,
            direct BOOLEAN NOT NULL,
            PRIMARY KEY (print_id, subject)
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS catalog_print_subjects_subject ON catalog_print_subjects (subject)")
    # Larghezza del soggetto rispetto al capo (0-1): la capra dentro un paesaggio ha la sua grandezza. I nodi sopra
    # (animale) prendono quella del soggetto piu' grande sotto di loro.
    conn.execute("ALTER TABLE catalog_print_subjects ADD COLUMN IF NOT EXISTS larghezza_relativa REAL")
    # Perche' un soggetto non ha la sua misura (NULL se ce l'ha, o se e' l'unico e vale quanto la grafica).
    conn.execute("ALTER TABLE catalog_print_subjects ADD COLUMN IF NOT EXISTS misura_mancante TEXT")
    for key, (parent, synonyms) in DEFAULT_SUBJECTS.items():
        # I sinonimi aggiunti da Gemini a un nodo predefinito restano.
        conn.execute("""
            INSERT INTO print_subject_vocabulary (key, parent, synonyms, origin)
            VALUES (?, ?, CAST(? AS TEXT[]), 'predefinita')
            ON CONFLICT (key) DO UPDATE SET parent = excluded.parent,
                synonyms = ARRAY(SELECT DISTINCT unnest(print_subject_vocabulary.synonyms || excluded.synonyms))
            WHERE print_subject_vocabulary.origin = 'predefinita'
        """, (key, parent, list(synonyms)))
    refresh_print_ancestors(conn)


def load_tree(conn) -> dict[str, tuple[str | None, list[str]]]:
    """Nodi attivi: nodo -> (nodo sopra, sinonimi)."""
    return {key: (parent, list(synonyms or [])) for key, parent, synonyms in conn.execute(
        "SELECT key, parent, synonyms FROM print_subject_vocabulary WHERE enabled ORDER BY key").fetchall()}


def subject_index(tree: Mapping[str, tuple[str | None, list[str]]]) -> dict[str, str]:
    """Forma confrontabile di nomi e sinonimi -> nodo."""
    index: dict[str, str] = {}
    for key in tree:
        index.setdefault(subject_stem(key), key)
    for key, (_, synonyms) in tree.items():
        for synonym in synonyms:
            index.setdefault(subject_stem(synonym), key)
    return index


# Nodi che stanno anche sotto un secondo nodo: chi cerca "natura" trova anche le piante (che sono esseri viventi).
EXTRA_PARENTS: dict[str, tuple[str, ...]] = {"pianta": ("natura",)}


def ancestors(key: str, tree: Mapping[str, tuple[str | None, list[str]]]) -> list[str]:
    """Il nodo e tutti quelli sopra, anche dal secondo nodo sopra (senza giri infiniti)."""
    chain: list[str] = []
    todo: list[str | None] = [key]
    while todo:
        node = todo.pop(0)
        while node and node in tree and node not in chain:
            chain.append(node)
            todo.extend(p for p in EXTRA_PARENTS.get(node, ()) if p in tree)
            node = tree[node][0]
    return chain


def refine_subject(key: str, description: Any, tree: Mapping[str, tuple[str | None, list[str]]],
                   index: Mapping[str, str]) -> str:
    """Il nodo piu' preciso sotto quello scelto, se la descrizione lo nomina ("pesce" e "sagoma di uno
    squalo" -> squalo): conta il soggetto piu' preciso, come chiede il prompt."""
    words = comparable(description).split()
    stems = {subject_stem(" ".join(words[i:i + n])) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
    best, depth = key, len(ancestors(key, tree))
    for stem in stems:
        node = index.get(stem)
        if node and node != key:
            chain = ancestors(node, tree)
            if key in chain and len(chain) > depth:
                best, depth = node, len(chain)
    return best


def subjects_in_description(description: Any, tree: Mapping[str, tuple[str | None, list[str]]],
                            index: Mapping[str, str]) -> list[str]:
    """Nodi dell'albero nominati nella descrizione, solo i piu' precisi ("squalo", non anche "pesce");
    mai il logo del marchio (quello lo decide del_marchio)."""
    words = comparable(description).split()
    stems = {subject_stem(" ".join(words[i:i + n])) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
    nodes = {index[s] for s in stems if s in index and index[s] != PRINT_LOGO}
    return sorted(n for n in nodes if not any(n != other and n in ancestors(other, tree) for other in nodes))


def resolve_subject(conn, item: Mapping[str, Any], tree: dict[str, tuple[str | None, list[str]]],
                    index: dict[str, str]) -> str | None:
    """Il nodo dell'albero per un soggetto letto da Gemini; se non c'e', lo aggiunge.

    Un nome o un sinonimo gia' nell'albero porta a quel nodo ("cavalli", "horse" -> cavallo).
    Un nodo nuovo va sotto il nodo indicato in "sopra" se esiste, altrimenti sotto oggetto."""
    name = comparable(item.get("nome"))
    if not name:
        return None
    synonyms = [comparable(s) for s in item.get("sinonimi") or [] if comparable(s)]
    for candidate in [name, *synonyms]:
        if subject_stem(candidate) in index:
            return index[subject_stem(candidate)]
    above = index.get(subject_stem(item.get("sopra") or ""))
    parent = above if above in tree else (FALLBACK_PARENT if FALLBACK_PARENT in tree else None)
    clean_synonyms = sorted({s for s in synonyms if s != name})
    conn.execute("""
        INSERT INTO print_subject_vocabulary (key, parent, synonyms, origin)
        VALUES (?, ?, CAST(? AS TEXT[]), 'gemini') ON CONFLICT (key) DO NOTHING
    """, (name, parent, clean_synonyms))
    tree[name] = (parent, clean_synonyms)
    for term in [name, *clean_synonyms]:
        index.setdefault(subject_stem(term), name)
    return name


def _choice(value: Any, allowed: Iterable[str]) -> str | None:
    clean = comparable(value)
    return clean if clean in allowed else None


def _short(value: Any, limit: int = 300) -> str | None:
    text = " ".join(str(value or "").split())
    return text[:limit] or None


def brand_words(brand: Any) -> set[str]:
    return set(comparable(brand).split())


def is_brand_text(text: Any, brand: Any) -> bool:
    """La scritta e' il nome del marchio ("ARTE" per Arte Antwerp, "THE NORTH FACE")."""
    words = comparable(text).split()
    names = brand_words(brand)
    return bool(words) and bool(names) and all(word in names for word in words)


def logo_size_of(item: Mapping[str, Any]) -> str | None:
    """Grandezza del logo da quella della grafica (media: non si sa)."""
    size = _choice(item.get("grandezza"), SIZES)
    return {"grande": "logo grande", "media": "logo standard", "piccola": "logo piccolo"}.get(size or "")


def graphic_colors(value: Any) -> list[str]:
    """Colori della grafica nei nomi del catalogo (oro -> giallo), senza doppioni, al massimo 4."""
    from trovai_pipeline.visual_enrichment import _palette_color

    out: list[str] = []
    for item in value if isinstance(value, list) else []:
        color = _palette_color(item)
        if color and color not in out:
            out.append(color)
    return out[:4]


# Lato minimo di un riquadro (su 1000): un micro logo e' largo pochi millesimi della foto, ma e' vero e
# si misura (sara' "logo piccolo"). Sotto questo lato il riquadro non e' leggibile.
MIN_BOX_SIDE = 4
# Gemini a volte sfora il bordo di poco (1003, -2): fino a questo margine si riporta dentro la foto.
BOX_MARGIN = 15


def box_problem(value: Any) -> str | None:
    """Perche' un riquadro di Gemini non si puo' usare (None se va bene)."""
    if not isinstance(value, list) or len(value) != 4:
        return "riquadro non leggibile"
    try:
        y0, x0, y1, x1 = (float(v) for v in value)
    except (TypeError, ValueError):
        return "riquadro non leggibile"
    if min(y0, x0, y1, x1) < -BOX_MARGIN or max(y0, x0, y1, x1) > 1000 + BOX_MARGIN:
        return "riquadro fuori dalla foto"
    if y1 <= y0 or x1 <= x0:
        return "riquadro con i lati invertiti"
    if min(y1, 1000) - max(y0, 0) < MIN_BOX_SIDE or min(x1, 1000) - max(x0, 0) < MIN_BOX_SIDE:
        return f"riquadro piu' piccolo di {MIN_BOX_SIDE} millesimi della foto"
    return None


def graphic_box(value: Any) -> list[int] | None:
    """Riquadro [ymin, xmin, ymax, xmax] da 0 a 1000; None se non e' valido (vedi box_problem)."""
    if box_problem(value) is not None:
        return None
    y0, x0, y1, x1 = (min(1000, max(0, int(round(float(v))))) for v in value)
    return [y0, x0, y1, x1]


# Grandezza del logo misurata: larghezza del logo rispetto a quella del capo nella stessa foto.
LOGO_SMALL_MAX = 0.15    # fino al 15%: logo piccolo (tarato sul catalogo di prova)
LOGO_LARGE_MIN = 1 / 3   # da un terzo: logo grande; in mezzo: logo standard


def box_overlap(a: list[int], b: list[int]) -> float:
    """Quanto due riquadri si sovrappongono (intersezione / unione)."""
    height = min(a[2], b[2]) - max(a[0], b[0])
    width = min(a[3], b[3]) - max(a[1], b[1])
    if height <= 0 or width <= 0:
        return 0.0
    inter = height * width
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def same_graphic(a: tuple[int, list[int] | None, str | None, str], b: tuple[int, list[int] | None, str | None, str]) -> bool:
    """Doppione solo se sta nello stesso punto della stessa foto (riquadri quasi uguali). Senza riquadro
    non si unisce mai: lo stesso marchio puo' comparire piu' volte in punti diversi del capo."""
    return bool(a[1] and b[1]) and a[0] == b[0] and box_overlap(a[1], b[1]) >= 0.6


def same_on_pair(a: tuple[int, list[int] | None, str | None, str], b: tuple[int, list[int] | None, str | None, str]) -> bool:
    """Foto di un paio (scarpe): lo stesso logo sulle due scarpe, nello stesso punto, con larghezza
    simile, e' un logo solo."""
    if a[0] != b[0] or a[2] != b[2] or a[3] != b[3] or not a[3]:
        return False
    if a[1] and b[1]:
        wa, wb = a[1][3] - a[1][1], b[1][3] - b[1][1]
        return min(wa, wb) / max(wa, wb, 1) >= 0.7
    return True


def photo_number(item: Mapping[str, Any]) -> int:
    try:
        number = int(item.get("foto") or 1)
    except (TypeError, ValueError):
        return 1
    return number if 1 <= number <= 10 else 1


def measured_logo_size(ratio: float | None) -> str | None:
    if ratio is None:
        return None
    return "logo piccolo" if ratio < LOGO_SMALL_MAX else "logo grande" if ratio >= LOGO_LARGE_MIN else "logo standard"


def garment_boxes(value: Any) -> dict[int, list[int]]:
    """Riquadro del capo in ogni foto ("capo": [{"foto": 1, "riquadro": [...]}])."""
    out: dict[int, list[int]] = {}
    for item in value if isinstance(value, list) else []:
        if isinstance(item, Mapping) and (box := graphic_box(item.get("riquadro"))):
            out.setdefault(photo_number(item), box)
    return out


def pixel_garment_box(data: bytes) -> list[int] | None:
    """Riquadro del capo trovato nei pixel quando la foto e' il prodotto su sfondo uniforme (quasi tutte le
    foto dei negozi), quando Gemini non lo da': gratis. None se lo sfondo non e' uniforme (foto
    indossata, ambiente) o se l'immagine non si legge."""
    import io

    from PIL import Image, ImageChops

    try:
        with Image.open(io.BytesIO(data)) as raw:
            image = raw.convert("RGB")
    except Exception:
        return None
    image.thumbnail((400, 400))
    width, height = image.size
    if width < 20 or height < 20:
        return None
    border = [image.getpixel((x, y)) for x in range(width) for y in (0, height - 1)] + \
             [image.getpixel((x, y)) for y in range(height) for x in (0, width - 1)]
    background = tuple(sorted(c[i] for c in border)[len(border) // 2] for i in range(3))
    near = sum(1 for c in border if max(abs(c[i] - background[i]) for i in range(3)) <= 18)
    if near < 0.95 * len(border):
        return None  # sfondo non uniforme: decide il riquadro di Gemini
    diff = ImageChops.difference(image, Image.new("RGB", image.size, background)).convert("L")
    box = diff.point(lambda value: 255 if value > 30 else 0).getbbox()
    if not box:
        return None
    left, top, right, bottom = box
    found = [round(top * 1000 / height), round(left * 1000 / width), round(bottom * 1000 / height),
             round(right * 1000 / width)]
    return graphic_box(found)


def subject_share(subject: list[int] | None, graphic: list[int] | None) -> float | None:
    """Quanto della grafica occupa il soggetto: la piu' grande tra larghezza e altezza relative (None senza riquadri)."""
    if not subject or not graphic:
        return None
    return max((subject[3] - subject[1]) / max(1, graphic[3] - graphic[1]),
               (subject[2] - subject[0]) / max(1, graphic[2] - graphic[0]))


def main_subjects(boxes: Mapping[str, list[int] | None], graphic: list[int] | None) -> list[str]:
    """I soggetti principali: via i dettagli piccoli (meno di un quarto della grafica). Il logo dentro la grafica
    e i soggetti senza riquadro restano; se tutti sono piccoli resta il piu' grande."""
    shares = {key: subject_share(box, graphic) for key, box in boxes.items()}
    kept = [key for key, share in shares.items() if key == PRINT_LOGO or share is None or share >= MIN_SUBJECT_SHARE]
    if not kept and shares:
        kept = [max(shares, key=lambda k: shares[k] or 0)]
    return kept


def relative_width(item: Mapping[str, Any], box: list[int] | None, garments: Mapping[int, list[int]]) -> float | None:
    """Larghezza della grafica divisa per quella del capo, nella stessa foto (None se uno dei due manca)."""
    garment = garments.get(photo_number(item))
    if not box or not garment:
        return None
    return round(min(1.0, (box[3] - box[1]) / max(1, garment[3] - garment[1])), 3)


def why_unmeasured(item: Mapping[str, Any], box: list[int] | None, garments: Mapping[int, list[int]], *,
                   photo: bool = True, photos: int | None = None) -> str | None:
    """Perche' il codice non ha potuto misurare la grafica (None se la misura c'e'): allora vale la parola di
    Gemini (grande, media, piccola)."""
    if not photo:
        return "la foto non mostra il prodotto: conta solo il testo"
    number = photo_number(item)
    if box is None:
        raw = item.get("riquadro")
        if raw is None or raw == [] or raw == "":
            return "Gemini non ha dato il riquadro della grafica"
        return f"riquadro della grafica dato da Gemini scartato: {box_problem(raw)}"
    if number not in garments:
        if photos is not None and number > photos:
            return f"Gemini indica la foto {number}, che non c'e'"
        return (f"manca il riquadro del capo nella foto {number}: Gemini non l'ha dato e il codice non l'ha trovato "
                "nei pixel (sfondo non uniforme: foto indossata o ambientata)")
    return None


def _save_logo(conn, product_id: int, item: Mapping[str, Any], technique: str | None, print_id: int | None,
               box: list[int] | None, garments: Mapping[int, list[int]], missing: str | None = None) -> str | None:
    """Salva il logo; restituisce la grandezza misurata (None se il logo o il capo non si vedono)."""
    number = photo_number(item)
    ratio = relative_width(item, box, garments)
    size = measured_logo_size(ratio)
    conn.execute("""
        INSERT INTO catalog_product_logos (product_id, print_id, colori, grandezza, posizione, tecnica, riquadro, foto,
                                           larghezza_relativa, grandezza_misurata, misura_mancante, logo_modificato,
                                           resa, piu_elementi, confidenza_colori)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (product_id, print_id, graphic_colors(item.get("colori")), _choice(item.get("grandezza"), SIZES),
          position_of(item.get("posizione")), technique, box, number, ratio, size,
          None if ratio is not None else missing, *_complexity(item)))
    return size


def _yes_no(value: Any) -> bool | None:
    """Vero o falso detto da Gemini; None se non l'ha detto."""
    return value if isinstance(value, bool) else None


def percent(value: Any) -> int | None:
    """Confidenza da 0 a 100; None se manca o e' fuori scala (True non e' un numero)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100 else None


def _complexity(item: Mapping[str, Any]) -> tuple[bool | None, str | None, bool | None, int | None]:
    """logo_modificato, resa, piu_elementi, confidenza_colori: i fatti comuni a grafiche e loghi."""
    return (_yes_no(item.get("logo_modificato")), _choice(item.get("resa"), RENDERINGS),
            _yes_no(item.get("piu_elementi")), percent(item.get("confidenza_colori")))


LABEL_WORDS = re.compile(r"\b(etichett|targhett|cartellin|label\b|hang ?tag)", re.IGNORECASE)


def is_label(item: Mapping[str, Any]) -> bool:
    """Etichetta, targhetta o cartellino: lo dice Gemini (etichetta) o la descrizione della grafica."""
    return item.get("etichetta") is True or bool(LABEL_WORDS.search(str(item.get("descrizione") or "")))


def text_signals(value: Any) -> list[str]:
    """Segnali di scritta difficile, solo quelli della lista (gli altri valori si scartano)."""
    items = value if isinstance(value, list) else []
    return [s for s in TEXT_SIGNALS if s in {comparable(v) for v in items if isinstance(v, str)}]


def save_prints(conn, product_id: int, prints: Any, tree: dict[str, tuple[str | None, list[str]]],
                index: dict[str, str], brand: Any = None, *, photo: bool = True,
                garments: Mapping[int, list[int]] | None = None, pair: bool = False,
                photos: int | None = None) -> dict[str, Any]:
    """Sostituisce le grafiche del prodotto con quelle lette ora.

    Regola "togli il logo e guarda cosa resta": una grafica che, tolti il soggetto "logo del
    marchio" e una scritta che e' il nome del marchio, non ha piu' nessun soggetto ne' altra
    scritta, e' solo il logo: non si salva, e torna come logo (con la sua grandezza). Lo stesso una
    grafica del marchio (del_marchio) senza soggetti: il nome, la sigla, l'ovale. Un logo che raffigura
    una cosa del mondo (il coccodrillo Lacoste, il felino Puma, l'albero Timberland) e' logo E disegno:
    una riga di logo e una di grafica collegate, con i suoi soggetti, cosi' "felpa con un coccodrillo"
    trova anche le Lacoste (dopo i coccodrilli piu' grandi). Etichette, targhette e cartellini non sono
    ne' loghi ne' grafiche (etichette).
    Restituisce {"salvate", "tecniche": tecniche delle grafiche che non sono il logo,
    "ricamate_del_marchio", "loghi": grandezze dei loghi trovati (None se non si sa)}."""
    conn.execute("DELETE FROM catalog_product_logos WHERE product_id = ?", (product_id,))
    conn.execute("DELETE FROM catalog_product_prints WHERE product_id = ?", (product_id,))
    result: dict[str, Any] = {"salvate": 0, "tecniche": set(), "tecniche_logo": set(), "loghi": [], "loghi_misurati": []}
    garments = garments or {}
    kept: list[tuple[int, list[int] | None, str | None, str]] = []
    logo_spots: set[str] = set()  # posizioni con un posto solo che hanno gia' un logo
    items = [i for i in (prints if isinstance(prints, list) else [])[:MAX_PRINTS_PER_PRODUCT] if isinstance(i, Mapping)]
    # Prima le grafiche con il riquadro: un doppione senza riquadro si riconosce dopo.
    items.sort(key=lambda i: graphic_box(i.get("riquadro")) is None)
    for item in items:
        description = _short(item.get("descrizione"))
        subjects = [s for s in (item.get("soggetti") or []) if isinstance(s, Mapping)][:MAX_SUBJECTS_PER_PRINT]
        written = _short(item.get("testo"), 120)
        if not description and not subjects and not written:
            continue
        subject_boxes: dict[str, list[int] | None] = {}
        for s in subjects:
            box_of = graphic_box(s.get("riquadro")) if photo else None
            resolved = resolve_subject(conn, s, tree, index)
            if resolved:
                subject_boxes.setdefault(refine_subject(resolved, description, tree, index), box_of)
            # Gruppo ("stormo" di "gabbiano"): vale anche il tipo, con il riquadro di tutto il gruppo.
            group_of = {"nome": s.get("di"), "sopra": tree.get(resolved, (None, []))[0]} if resolved else {}
            if comparable(s.get("di")) and (kind := resolve_subject(conn, group_of, tree, index)):
                subject_boxes.setdefault(kind, box_of)
        if len(subject_boxes) > 1 and photo:
            graphic = graphic_box(item.get("riquadro"))
            subject_boxes = {k: subject_boxes[k] for k in main_subjects(subject_boxes, graphic)}
        direct = list(subject_boxes)
        if not direct and item.get("del_marchio") is not True:
            # Disegno senza soggetti ("sagoma di bocca di squalo"): quelli dell'albero nominati nella descrizione.
            direct = subjects_in_description(description, tree, index)
        brand_text = bool(written) and is_brand_text(written, brand)
        rest = [key for key in direct if key != PRINT_LOGO]
        technique = _choice(item.get("tecnica"), TECHNIQUES)
        if position_of(item.get("posizione")) == INSIDE:
            result["interni"] = result.get("interni", 0) + 1
            continue
        if is_label(item):
            # Etichetta, targhetta o cartellino (anche fuori, con il marchio): mai un logo ne' una grafica.
            result["etichette"] = result.get("etichette", 0) + 1
            continue
        # La stessa grafica scritta due volte (vista in due foto o ripetuta): una sola.
        key = (photo_number(item), graphic_box(item.get("riquadro")), position_of(item.get("posizione")),
               comparable(written or description))
        if any(same_graphic(key, other) or (pair and same_on_pair(key, other)) for other in kept):
            continue
        kept.append(key)
        symbol = item.get("del_marchio") is True
        spot = position_of(item.get("posizione"))
        if (symbol or brand_text) and spot in SINGLE_POSITIONS:
            if spot in logo_spots and not (photo and graphic_box(item.get("riquadro"))):
                continue  # lo stesso logo scritto due volte nello stesso punto, senza riquadro che li distingua
            logo_spots.add(spot)
        # Solo il logo (l'ovale Diesel, la scritta THE NORTH FACE, il logo deformato della T-Boxt): logo,
        # non grafica. Un logo che raffigura qualcosa (il coccodrillo Lacoste) va avanti: logo e disegno.
        if not rest and (symbol or brand_text or (PRINT_LOGO in direct and not written)):
            result["loghi"].append(logo_size_of(item))
            if technique:
                result["tecniche_logo"].add(technique)
            logo_box = graphic_box(item.get("riquadro")) if photo else None
            measured = _save_logo(conn, product_id, item, technique, None, logo_box, garments,
                                  why_unmeasured(item, logo_box, garments, photo=photo, photos=photos))
            if measured:
                result["loghi_misurati"].append(measured)
            continue
        of_brand = bool(symbol or brand_text)
        box = graphic_box(item.get("riquadro")) if photo else None
        missing = why_unmeasured(item, box, garments, photo=photo, photos=photos)
        print_id = conn.execute("""
            INSERT INTO catalog_product_prints (product_id, posizione, grandezza, tipo, stile, testo, scena,
                                                descrizione, tecnica, del_marchio, colori, riquadro, foto,
                                                larghezza_relativa, misura_mancante, personaggio, segnali_scritta,
                                                logo_modificato, resa, piu_elementi, confidenza_colori)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
        """, (product_id, position_of(item.get("posizione")), _choice(item.get("grandezza"), SIZES),
              _choice(item.get("tipo"), KINDS), _short(item.get("stile"), 60), written,
              _short(item.get("scena"), 160), description or written or "grafica", technique, of_brand,
              graphic_colors(item.get("colori")), box, photo_number(item),
              relative_width(item, box, garments), missing,
              _yes_no(item.get("personaggio")), text_signals(item.get("scritta_difficile")) if written else [],
              *_complexity(item))).fetchone()[0]
        # Grandezza di ogni soggetto: il suo riquadro rispetto al capo; un soggetto solo vale quanto la grafica.
        whole = relative_width(item, box, garments)
        sizes = {key: relative_width(item, subject_boxes.get(key), garments) for key in direct}
        reasons: dict[str, str | None] = {}
        if len(direct) == 1 and sizes.get(direct[0]) is None:
            sizes[direct[0]] = whole
        elif len(direct) > 1:
            # Soggetto senza la sua misura in una grafica con piu' soggetti: il motivo (la seconda domanda lo chiede).
            for key in direct:
                if sizes.get(key) is None and key != PRINT_LOGO:
                    reasons[key] = missing or ("Gemini non ha dato il riquadro di questo soggetto"
                                               if subject_boxes.get(key) is None else
                                               "riquadro del soggetto scartato o capo non misurato")
        _write_subjects(conn, int(print_id), direct, tree, sizes, reasons)
        result["salvate"] += 1
        # Tecnica non detta: "?" (non decide se e' una stampa).
        (result["tecniche_logo"] if of_brand else result["tecniche"]).add(technique or "?")
        if of_brand:
            # Il simbolo del marchio e' il logo: ha la sua grandezza; un disegno con il nome dentro no.
            result["loghi"].append(logo_size_of(item) if symbol or brand_text or PRINT_LOGO in direct else None)
            measured = _save_logo(conn, product_id, item, technique, int(print_id), box, garments, missing)
            if measured:
                result["loghi_misurati"].append(measured)
    return result


def _write_subjects(conn, print_id: int, direct: Iterable[str], tree: Mapping[str, tuple[str | None, list[str]]],
                    sizes: Mapping[str, float | None] | None = None,
                    reasons: Mapping[str, str | None] | None = None) -> None:
    """Soggetti della grafica e tutti i nodi sopra; ogni riga con la grandezza del soggetto (un nodo sopra: quella
    del soggetto piu' grande sotto di lui)."""
    direct = list(dict.fromkeys(direct))
    sizes = sizes or {}
    for key in direct:
        # Nodo nuovo: c'e' anche se la scrittura che l'ha aggiunto e' stata rifatta dopo una caduta.
        parent, synonyms = tree.get(key, (None, []))
        conn.execute("INSERT INTO print_subject_vocabulary (key, parent, synonyms, origin) "
                     "VALUES (?, ?, CAST(? AS TEXT[]), 'gemini') ON CONFLICT (key) DO NOTHING",
                     (key, parent, list(synonyms)))
    rows: dict[str, bool] = {}
    widths: dict[str, float | None] = {}
    for key in direct:
        for node in ancestors(key, tree):
            rows[node] = rows.get(node, False) or node in direct
            size = sizes.get(key)
            if size is not None and (widths.get(node) is None or size > (widths[node] or 0)):
                widths[node] = size
            widths.setdefault(node, None)
    reasons = reasons or {}
    conn.executemany("INSERT INTO catalog_print_subjects (print_id, subject, direct, larghezza_relativa, misura_mancante) "
                     "VALUES (?, ?, ?, ?, ?) "
                     "ON CONFLICT (print_id, subject) DO UPDATE SET direct = excluded.direct OR catalog_print_subjects.direct, "
                     "larghezza_relativa = GREATEST(excluded.larghezza_relativa, catalog_print_subjects.larghezza_relativa), "
                     "misura_mancante = CASE WHEN GREATEST(excluded.larghezza_relativa, catalog_print_subjects.larghezza_relativa) "
                     "IS NULL THEN COALESCE(excluded.misura_mancante, catalog_print_subjects.misura_mancante) END",
                     [(print_id, node, is_direct, widths.get(node),
                       reasons.get(node) if is_direct and widths.get(node) is None else None)
                      for node, is_direct in rows.items()])


def refresh_print_ancestors(conn) -> None:
    """Rifa i nodi sopra di ogni stampa (l'albero puo' essere cambiato: nodo spostato o spento)."""
    tree = load_tree(conn)
    direct: dict[int, dict[str, float | None]] = {}
    reasons: dict[int, dict[str, str | None]] = {}
    for print_id, subject, size, reason in conn.execute(
            "SELECT print_id, subject, larghezza_relativa, misura_mancante FROM catalog_print_subjects WHERE direct "
            "ORDER BY print_id, subject").fetchall():
        direct.setdefault(int(print_id), {})[subject] = None if size is None else float(size)
        reasons.setdefault(int(print_id), {})[subject] = reason
    conn.execute("DELETE FROM catalog_print_subjects WHERE NOT direct")
    for print_id, sizes in direct.items():
        _write_subjects(conn, print_id, [k for k in sizes if k in tree], tree, sizes, reasons.get(print_id))


def has_print(conn, product_id: int) -> bool:
    return conn.execute("SELECT 1 FROM catalog_product_features WHERE product_id = ? AND feature = ?",
                        (product_id, PRINT_FEATURE)).fetchone() is not None


def has_graphic_voice(conn, product_id: int, found: Iterable[str] = ()) -> bool:
    """Il prodotto ha una stampa, un ricamo, un'applicazione o un logo (letti ora o gia' salvati):
    solo allora si tengono le grafiche descritte da Gemini."""
    wanted = set(GRAPHIC_FEATURES) | set(LOGO_FEATURES)
    if wanted & set(found):
        return True
    return conn.execute(f"SELECT 1 FROM catalog_product_features WHERE product_id = ? AND feature IN "
                        f"({', '.join('?' for _ in wanted)})", (product_id, *sorted(wanted))).fetchone() is not None


def tree_for_prompt(tree: Mapping[str, tuple[str | None, list[str]]]) -> str:
    """Una riga per nodo in cima: "animale: cavallo, cane, ..." (nodi piu' in basso tra parentesi)."""
    children: dict[str | None, list[str]] = {}
    for key, (parent, _) in tree.items():
        children.setdefault(parent, []).append(key)

    def below(key: str) -> str:
        kids = sorted(children.get(key, []))
        return ", ".join(f"{k} ({below(k)})" if children.get(k) else k for k in kids)

    also = {parent: [k for k, ps in EXTRA_PARENTS.items() if parent in ps and k in tree] for p in EXTRA_PARENTS.values()
            for parent in p}
    return "\n".join(f"- {root}: {below(root) or '-'}" + (f"; anche: {', '.join(also[root])}" if also.get(root) else "")
                     for root in sorted(children.get(None, [])))


def triage_facts_text() -> str:
    """I fatti con cui il codice decide chi va all'analisi profonda: stesse parole nella lettura
    completa e nella domanda breve per le grafiche lette prima (deep_analysis.read_missing_facts)."""
    return f"""- personaggio: true se raffigura un personaggio (cartoni, fumetti, film, videogiochi, mascotte), una
  persona famosa, un'opera d'arte, una copertina o un simbolo famoso riconoscibile; altrimenti false.
  Il logo o il simbolo della marca del prodotto NON e' un personaggio, anche se e' famoso: false;
- logo_modificato: solo per il logo della marca. true se e' DIVERSO dal logo originale: ridisegnato in un
  altro stile (il coccodrillo Lacoste in stile giapponese), trasformato in un'illustrazione, deformato,
  riempito da un'immagine o fuso in un disegno piu' grande. false se e' il logo di sempre, anche grande,
  ripetuto, tono su tono, ricamato, in rilievo o di un altro colore. Se non conosci il logo originale o
  non sei sicuro: true se il logo e' grande (circa un terzo della larghezza del capo o piu'), false se e'
  piu' piccolo. Sempre false per quello che non e' il logo della marca;
- scritta_difficile: per una scritta, quali di questi fatti si vedono: {", ".join(TEXT_SIGNALS)}
  (carattere gotico, graffiti, corsivo intrecciato; lettere su una curva o deformate; scritta coperta da
  pieghe o tagliata dalla foto; lettere che non leggi con sicurezza); vuoto se la scritta si legge bene
  o se non c'e' una scritta;
- resa: "piatta" se e' una sagoma, un contorno, un'icona o delle lettere a tinta piena (una stella, un cuore,
  una freccia, la sagoma di un cavallo), di qualunque grandezza e con quanti colori vuoi; "illustrata" se ha
  ombre, sfumature, volume, dettagli disegnati all'interno (pelo, squame, pieghe, espressione) o uno stile
  artistico (manga, realistico, fotografico, graffiti, acquerello, vintage). Nel dubbio "illustrata";
- piu_elementi: true se ci sono soggetti DIVERSI tra loro, una scena o uno sfondo disegnato; false se c'e' un
  soggetto solo, anche ripetuto (tre stelle uguali), o solo una scritta. Nel dubbio true;
- confidenza_colori: da 0 a 100, quanto sei sicuro dei colori della grafica che hai scritto, quanti che siano, e
  di quanto sono chiari o scuri: vale il colore di cui sei MENO sicuro. Abbassala se la grafica e' troppo
  piccola o sfocata, in ombra, con riflessi, o se un colore potrebbe essere un altro;"""


def prints_prompt(tree: Mapping[str, tuple[str | None, list[str]]]) -> str:
    return f"""
GRAFICHE: per ogni prodotto con una stampa, un ricamo, una toppa o un logo in vista, compila anche
"stampe": una voce per ogni grafica messa SOPRA il tessuto (NON una fantasia che copre tutto il tessuto:
righe, quadri, fiori, motivi). ECCEZIONE: il nome, la sigla o il simbolo DEL MARCHIO ripetuto su tutto il capo
(monogramma, scritta in diagonale), anche tono su tono, tessuto o in rilievo, E' un logo: UNA voce sola per tutte le
ripetizioni, del_marchio true, posizione "fronte intero", grandezza "grande", riquadro di tutta la zona coperta.
Due grafiche staccate (una davanti e una dietro, o due disegni separati sullo stesso lato) sono due voci;
una sola scena con piu' soggetti (un bambino che gioca a pallone) e' una voce sola. Campi:
- tecnica: {", ".join(TECHNIQUES)} (stampata sul tessuto, ricamata con il filo cucito sopra, applicata
  come toppa, tessuta = lavorata nella maglia o nel tessuto stesso, jacquard o intarsio;
  impressa = in rilievo o incisa nella pelle o nella gomma, goffrata, stampata a caldo: non e' un ricamo);
- del_marchio: true se la grafica e' il logo del marchio o una sua parte (il nome, la sigla, il simbolo,
  un cuore o una stella accanto al nome), anche il logo di una tecnologia o di un tessuto (GORE-TEX,
  Vibram, Cordura): un logo non e' mai una stampa. Il simbolo del marchio E' il logo, non un disegno:
  il felino Puma, il coccodrillo Lacoste, l'albero Timberland, il giocatore di polo Ralph Lauren, il cuore
  accanto al nome sono del_marchio true. Un logo che raffigura una cosa del mondo (animale, pianta,
  oggetto, persona) ha anche i SOGGETTI, con il nome piu' preciso: coccodrillo Lacoste -> "coccodrillo",
  felino Puma -> "puma", albero Timberland -> "albero", giocatore di polo -> "cavallo", "persona"; una
  scritta o una sigla ha soggetti vuoti. false per un disegno che non e' un logo; un disegno grande che
  contiene il logo (un paesaggio con il logo dentro) e' del_marchio false con "{PRINT_LOGO}" tra i soggetti.
- etichetta: true se e' un'etichetta, una targhetta o un cartellino (cucita fuori o dentro, anche con il
  nome o il simbolo del marchio): un'etichetta NON e' mai un logo ne' una grafica; altrimenti false.
  Se nella grafica si legge il nome del marchio, anche enorme, deformato, tagliato, stilizzato o tono su
  tono, la grafica E' il logo: del_marchio true e il nome nel campo testo (mai "grafica astratta");
- posizione: {", ".join(POSITIONS)}; grandezza: {", ".join(SIZES)}; tipo: {", ".join(KINDS)};
- stile: poche parole (cartone, realistico, vintage, minimal, acquerello...);
- testo: le parole scritte nella grafica, esatte; vuoto se non ce ne sono;
{triage_facts_text()}
- scena: cosa succede o quando, in breve ("gioca a calcio", "al tramonto"); vuoto se non serve;
- descrizione: una frase in italiano con tutto quello che la grafica raffigura;
- colori: i colori della grafica (per un logo: i colori del logo), dal piu' presente, con questi nomi:
  nero, bianco, grigio, blu, rosso, verde, giallo, rosa, viola, arancione, marrone, beige; vuoto se non si vedono;
- posizione: dove sta SUL CAPO (petto, schiena, manica; per scarpe e borse fianco, tallone, linguetta,
  fronte intero), che conta per la ricerca; "interno" se indossando non si vede (soletta, etichetta,
  colletto interno, fodera; per scarpe e borse anche il logo che si vede solo guardando dentro); la stessa grafica
  vista in piu' foto e' UNA voce sola; due loghi o due disegni in punti diversi del capo sono voci diverse;
- foto: il numero della foto in cui la grafica si vede meglio (1 = la principale), serve solo al ritaglio;
- colori, foto e riquadro vanno SEMPRE scritti (colori e riquadro vuoti solo se la grafica non si vede);
- riquadro: dove sta la grafica in quella foto, [ymin, xmin, ymax, xmax] da 0 a 1000, stretto attorno
  alla grafica; vuoto se la grafica non si vede in nessuna foto (stampa sul retro e solo foto del davanti);
Scrivi anche ogni logo del marchio in vista (anche da solo: un nome, un simbolo), con del_marchio true,
colori, foto e riquadro: serve a misurarne la grandezza e a controllarne il colore. Elenca OGNI logo:
lo stesso marchio in punti diversi sono voci diverse (un piccolo logo e una grande scritta sullo
stesso lato sono due voci; una scritta ripetuta sulle due maniche sono due voci). Guarda bene anche i
loghi grandi poco visibili (tono su tono, sotto una rete, in rilievo). Nella foto di un PAIO (scarpe,
calze, guanti) lo stesso logo sulle due scarpe e' UNA voce sola. La posizione si sceglie SOLO dalla lista.
- soggetti: le cose e gli esseri raffigurati, solo quelli PRINCIPALI, concreti e ben visibili, che occupano
  una parte considerevole della grafica (montagna, capra, fiume; al massimo {MAX_SUBJECTS_PER_PRINT}). I dettagli
  piccoli (un uccellino nel cielo, un sasso, una persona minuscola sullo sfondo) NON sono soggetti: restano
  nella descrizione. Tanti soggetti dello stesso tipo insieme, che occupano una parte considerevole della
  grafica, sono UN soggetto con il nome collettivo (folla, gregge, mandria, stormo, flotta, banco di pesci)
  e in "di" il tipo al singolare: una folla di gente -> nome "folla", di "persona"; uno stormo di gabbiani
  -> nome "stormo", di "gabbiano"; il riquadro e' quello di tutto il gruppo. Per ognuno: "nome" (italiano, singolare, minuscolo), "sinonimi" (altri modi di
  dirlo, anche in inglese), "sopra" (il nodo piu' generale dell'albero) e "riquadro" (dove sta QUEL soggetto
  nella stessa foto della grafica, [ymin, xmin, ymax, xmax] da 0 a 1000, stretto attorno al soggetto: la capra
  dentro un paesaggio ha il suo riquadro, piu' piccolo di quello del paesaggio). Usa i nomi dell'albero quando
  corrispondono ("cavalli" -> cavallo, "squali" -> squalo), sempre il nodo PIU' PRECISO che descrive il
  soggetto (uno squalo e' "squalo", non "pesce"). Colori, stile, azioni e momenti (tramonto, notte)
  NON sono soggetti: vanno in scena o descrizione. Una scritta senza disegno ha soggetti vuoti e il testo.
  Se il logo del marchio sta DENTRO la grafica (un logo dentro un paesaggio, un logo riempito da
  un'immagine), metti tra i soggetti anche "{PRINT_LOGO}".
Un logo all'interno (etichetta, colletto interno, soletta) non e' una grafica: non scriverlo. Se nella foto
ci sono un'etichetta del marchio e un logo vero (una grande scritta), il logo e' solo la scritta.
Prendi le grafiche dalla foto vera quando e' utile, altrimenti dal testo del negozio.
ALBERO DEI SOGGETTI:
{tree_for_prompt(tree)}
"""


def print_embedding_text(conn, print_id: int) -> str:
    row = conn.execute("SELECT descrizione, scena, testo, stile, colori FROM catalog_product_prints WHERE id = ?",
                       (print_id,)).fetchone()
    subjects = [r[0] for r in conn.execute(
        "SELECT subject FROM catalog_print_subjects WHERE print_id = ? AND direct ORDER BY subject", (print_id,)).fetchall()]
    parts = [f"Stampa: {row[0]}"]
    if row[1]:
        parts.append(f"Scena: {row[1]}")
    if subjects:
        parts.append("Soggetti: " + ", ".join(subjects))
    if row[2]:
        parts.append(f"Scritta: {row[2]}")
    if row[3]:
        parts.append(f"Stile: {row[3]}")
    if row[4]:
        parts.append("Colori: " + ", ".join(row[4]))
    return ". ".join(parts)


def crop_box(data: bytes, box: list[int], *, margin: float = 0.05) -> tuple[bytes, str]:
    """Ritaglio della grafica dalla foto (riquadro da 0 a 1000, con un po' di margine), in JPEG."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
        y0, x0, y1, x1 = (v / 1000 for v in box)
        dy, dx = (y1 - y0) * margin, (x1 - x0) * margin
        area = (max(0, int((x0 - dx) * width)), max(0, int((y0 - dy) * height)),
                min(width, int((x1 + dx) * width)), min(height, int((y1 + dy) * height)))
        if area[2] - area[0] < 16 or area[3] - area[1] < 16:
            raise ValueError("ritaglio troppo piccolo")
        out = io.BytesIO()
        image.crop(area).convert("RGB").save(out, format="JPEG", quality=90)
    return out.getvalue(), "image/jpeg"


class _PhotoCache:
    """Foto dei prodotti scaricate una volta sola (stessa foto letta da Gemini, per numero)."""

    def __init__(self, conn, download: Callable[[str], tuple[bytes, str]]):
        from trovai_pipeline.catalog_facets import product_photos

        self.photos = product_photos(conn)
        self.download = download
        self.cache: dict[tuple[int, int], tuple[bytes, str] | None] = {}

    def get(self, product_id: int, number: int) -> tuple[bytes, str] | None:
        from trovai_pipeline.catalog_facets import download_photo, photo_links

        key = (product_id, number)
        if key not in self.cache:
            links = photo_links(self.photos[product_id]) if product_id in self.photos else []
            try:
                data, mime, _ = download_photo(links[number - 1], self.download) if number <= len(links) else (b"", "", "")
                self.cache[key] = (data, mime) if data else None
            except Exception as exc:
                print(f"Foto {number} del prodotto {product_id} non scaricata per il ritaglio: {str(exc)[:120]}")
                self.cache[key] = None
        return self.cache[key]


def embed_print_images(conn, embed_image: Callable[[bytes, str], list[float]],
                       download: Callable[[str], tuple[bytes, str]], *, limit: int = 0) -> int:
    """Vettore d'immagine del ritaglio di ogni grafica che si vede in una foto (la stessa letta da
    Gemini). Il sito lo usa solo per ORDINARE, prima del vettore della descrizione."""
    rows = conn.execute("""
        SELECT id, product_id, riquadro, foto FROM catalog_product_prints
        WHERE riquadro IS NOT NULL AND (image_embedding IS NULL OR image_embedding_model IS DISTINCT FROM ?
              OR image_embedding_dimensions IS DISTINCT FROM ?)
        ORDER BY product_id, id
    """, (MODEL_NAME, DIMENSIONS)).fetchall()
    photos = _PhotoCache(conn, download)
    done = 0
    for print_id, product_id, box, number in rows[:limit] if limit > 0 else rows:
        conn.commit()  # nessuna transazione aperta durante l'attesa
        photo = photos.get(int(product_id), int(number or 1))
        if photo is None:
            continue
        try:
            vector = embed_image(*crop_box(photo[0], list(box)))
        except Exception as exc:  # resta senza: vale il vettore della descrizione
            print(f"Ritaglio della grafica {print_id} non calcolato: {str(exc)[:120]}")
            continue
        if len(vector) != DIMENSIONS:
            continue
        conn.execute(f"""
            UPDATE catalog_product_prints SET image_embedding = CAST(? AS vector({DIMENSIONS})),
                image_embedding_model = ?, image_embedding_dimensions = ? WHERE id = ?
        """, ("[" + ",".join(str(v) for v in vector) + "]", MODEL_NAME, DIMENSIONS, print_id))
        done += 1
    conn.commit()
    return done


# --- Colore del logo controllato sui pixel del ritaglio ------------------------------------

def pixel_color(red: int, green: int, blue: int) -> str:
    """Colore di un pixel nei nomi del catalogo (regole semplici su tonalita', saturazione, luce)."""
    import colorsys

    hue, saturation, value = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
    degrees = hue * 360
    if value < 0.2:
        return "nero"
    if saturation < 0.15:
        return "bianco" if value > 0.85 else "grigio"
    if 15 <= degrees < 50 and saturation < 0.4 and value >= 0.6:
        return "beige"
    if 10 <= degrees < 45 and value < 0.6:
        return "marrone"
    if degrees < 15 or degrees >= 345:
        return "rosa" if saturation < 0.5 and value > 0.75 else "rosso"
    if degrees < 40:
        return "arancione"
    if degrees < 70:
        return "giallo"
    if degrees < 170:
        return "verde"
    if degrees < 255:
        return "blu"
    if degrees < 290:
        return "viola"
    return "rosa" if value > 0.6 else "viola"


MIN_LOGO_COLOR_SHARE = 0.15
# Colori che i pixel confondono facilmente (ombre, luce, tono su tono): per il controllo vanno d'accordo.
SIMILAR_PIXEL_COLORS = {frozenset(pair) for pair in (("bianco", "grigio"), ("bianco", "beige"), ("nero", "grigio"),
                                                     ("beige", "marrone"))}


def pixels_agree(color: str, seen: Iterable[str]) -> bool:
    return any(color == other or frozenset((color, other)) in SIMILAR_PIXEL_COLORS for other in seen)


def logo_pixel_colors(data: bytes, box: list[int]) -> list[str]:
    return logo_pixels(data, box)[0]


def graphic_pixels(data: bytes, box: list[int]) -> tuple[dict[str, float], str]:
    """Quote (0-1) dei colori della grafica nel ritaglio, dal piu' presente, e colore del fondo: quello del bordo
    del ritaglio, cioe' il capo attorno, che non conta. Una grafica dello stesso colore del capo (tono su tono)
    restituisce solo il colore del fondo."""
    import io

    from PIL import Image

    crop, _ = crop_box(data, box, margin=0.1)
    with Image.open(io.BytesIO(crop)) as image:
        small = image.convert("RGB").resize((48, 48))
        pixels = [[pixel_color(*small.getpixel((x, y))) for x in range(48)] for y in range(48)]
    ring = [pixels[y][x] for y in range(48) for x in range(48) if min(x, y, 47 - x, 47 - y) < 3]
    background = max(set(ring), key=ring.count)
    inner = [pixels[y][x] for y in range(4, 44) for x in range(4, 44)]
    logo = [color for color in inner if color != background]
    # Un logo sottile occupa poco del riquadro: bastano pochi pixel diversi dal fondo.
    if len(logo) < 0.02 * len(inner):
        return {background: 1.0}, background
    shares = {color: logo.count(color) / len(logo) for color in set(logo)}
    return dict(sorted(shares.items(), key=lambda item: -item[1])), background


def logo_pixels(data: bytes, box: list[int]) -> tuple[list[str], str]:
    """Colori che coprono almeno il 15% della grafica, dal piu' presente, e colore del fondo."""
    shares, background = graphic_pixels(data, box)
    return [color for color, share in shares.items() if share >= MIN_LOGO_COLOR_SHARE], background


# Un colore detto da Gemini "c'e'" se si trova almeno in questa parte dei pixel della grafica.
MIN_SEEN_COLOR_SHARE = 0.03


def doubtful_colors(said: Iterable[str], shares: Mapping[str, float], background: str) -> list[str]:
    """Colori su cui Gemini e i pixel non sono d'accordo, nei due sensi: detti e non visti, oppure ben visibili
    (almeno il 15%, come i colori secondari del capo) e non detti. I colori simili valgono come uguali; quello
    del tessuto attorno non si giudica: dai pixel non si distingue dal capo."""
    said = list(said)
    present = [color for color, share in shares.items() if share >= MIN_SEEN_COLOR_SHARE]
    out = [f"{color}: detto da Gemini, non visto nei pixel" for color in said
           if not pixels_agree(color, [*present, background])]
    return out + [f"{color}: visto nei pixel, non detto da Gemini" for color, share in shares.items()
                  if share >= MIN_LOGO_COLOR_SHARE and not pixels_agree(color, [*said, background])]


def logo_color_prompt() -> str:
    return ("Nel ritaglio c'e' il logo di un marchio stampato, ricamato o applicato su un capo. Di che colore e' il "
            "LOGO (non il tessuto attorno)? Rispondi SOLO JSON: {\"colori\": [...]}, dal piu' presente, con questi "
            "nomi: nero, bianco, grigio, blu, rosso, verde, giallo, rosa, viola, arancione, marrone, beige.")


# Versione del controllo: con un controllo migliorato i loghi gia' controllati si ricontrollano.
LOGO_CHECK_VERSION = 3


# Il motivo che nessuna seconda domanda puo' risolvere: la foto non mostra il prodotto.
NO_PHOTO_REASON = "la foto non mostra il prodotto"
BOXES_PER_CALL = 10  # prodotti per chiamata
# Segno nel motivo: la seconda domanda e' gia' stata fatta (non si rifa' finche' la grafica non si rilegge).
SECOND_ASK = "anche alla seconda domanda"


def graphics_without_box(conn) -> dict[int, list[dict[str, Any]]]:
    """Grafiche, loghi e soggetti principali che il codice non ha potuto misurare (manca il riquadro della grafica,
    del soggetto o del capo), per prodotto. Esclusi: la foto che non mostra il prodotto; i loghi degli articoli
    dove la grandezza del logo non conta (scarpe, occhiali...); quello gia' chiesto con la seconda domanda. Un logo
    che e' anche una grafica si misura con la sua grafica."""
    neutral: set[int] = set()
    if conn.execute("SELECT to_regclass(current_schema() || '.logo_size_types') IS NOT NULL").fetchone()[0]:
        from trovai_pipeline.logo_sizes import neutral_products

        neutral = neutral_products(conn)
    open_reason = "misura_mancante IS NOT NULL AND misura_mancante NOT LIKE ? AND misura_mancante NOT LIKE ?"
    skip = (NO_PHOTO_REASON + "%", f"%{SECOND_ASK}%")
    out: dict[int, list[dict[str, Any]]] = {}
    for print_id, product_id, description, where, written, number, whole_missing, subjects in conn.execute("""
        SELECT p.id, p.product_id, p.descrizione, p.posizione, p.testo, p.foto,
               p.misura_mancante IS NOT NULL AND p.misura_mancante NOT LIKE ? AND p.misura_mancante NOT LIKE ?,
               ARRAY(SELECT s.subject FROM catalog_print_subjects AS s WHERE s.print_id = p.id AND s.direct
                     AND s.misura_mancante IS NOT NULL AND s.misura_mancante NOT LIKE ? AND s.misura_mancante NOT LIKE ?
                     ORDER BY s.subject)
        FROM catalog_product_prints AS p
        WHERE (p.misura_mancante IS NULL OR p.misura_mancante NOT LIKE ?)
        ORDER BY p.product_id, p.id
    """, (*skip, *skip, NO_PHOTO_REASON + "%")).fetchall():
        if not whole_missing and not subjects:
            continue
        what = description + (f' (scritta "{written}")' if written and written not in description else "")
        item: dict[str, Any] = {"id": f"s{print_id}", "descrizione": what, "posizione": where, "foto": number}
        if subjects:
            item["soggetti_senza_riquadro"] = list(subjects)
        if not whole_missing:
            item["misurata"] = True  # solo i soggetti: la grafica ha gia' la sua misura
        out.setdefault(int(product_id), []).append(item)
    for logo_id, product_id, where, colors, number in conn.execute(f"""
        SELECT id, product_id, posizione, colori, foto FROM catalog_product_logos
        WHERE {open_reason} AND print_id IS NULL ORDER BY product_id, id
    """, skip).fetchall():
        if int(product_id) in neutral:
            continue
        what = "logo del marchio" + (f" ({', '.join(colors)})" if colors else "")
        out.setdefault(int(product_id), []).append(
            {"id": f"l{logo_id}", "descrizione": what, "posizione": where, "foto": number})
    return out


def boxes_prompt(products: Mapping[int, list[dict[str, Any]]]) -> str:
    listing = json.dumps([{"id": str(pid), "grafiche": [{k: v for k, v in i.items() if k != "misurata"} for i in items]}
                          for pid, items in products.items()], ensure_ascii=False)
    return f"""Per ogni prodotto ricevi le sue foto, numerate ("Foto 2 del prodotto id 7"), e le grafiche gia'
trovate sul capo (stampe, ricami, loghi) a cui manca un riquadro. Per ogni grafica scegli la foto in cui si
vede meglio e scrivi in "grafiche" il suo id, il numero della foto e il riquadro [ymin, xmin, ymax, xmax] da 0
a 1000 della SOLA grafica in quella foto. Se la grafica ha "soggetti_senza_riquadro", scrivi in "soggetti" il
riquadro di ognuno nella stessa foto ("nome" uguale a quello della lista; un gruppo, come una folla o uno
stormo, ha il riquadro di tutto il gruppo). Per ogni foto che usi scrivi anche in "capo" il riquadro del
prodotto intero in quella foto (dal bordo piu' a sinistra a quello piu' a destra del capo, maniche comprese):
serve a misurare la grafica rispetto al capo. Un'etichetta cucita non e' la grafica. Se una grafica o un
soggetto non si vede in nessuna foto non scriverlo. Rispondi SOLO JSON:
[{{"id": "7", "capo": [{{"foto": 1, "riquadro": [...]}}], "grafiche": [{{"id": "s12", "foto": 1, "riquadro": [...],
"soggetti": [{{"nome": "capra", "riquadro": [...]}}]}}]}}]
GRAFICHE:
{listing}"""


def _measure_subjects(conn, print_id: int, asked: list[str], got: Mapping[str, Any], graphic: list[int] | None,
                      garments: Mapping[int, list[int]], tree: dict[str, tuple[str | None, list[str]]]) -> int:
    """Soggetti della grafica misurati con la seconda domanda; un soggetto che risulta un dettaglio piccolo (meno
    di un quarto della grafica) non e' piu' un soggetto. Restituisce quanti soggetti ha misurato."""
    rows = conn.execute("SELECT subject, larghezza_relativa, misura_mancante FROM catalog_print_subjects "
                        "WHERE print_id = ? AND direct", (print_id,)).fetchall()
    sizes = {r[0]: None if r[1] is None else float(r[1]) for r in rows}
    reasons: dict[str, str | None] = {r[0]: r[2] for r in rows}
    boxes = {comparable(s.get("nome")): graphic_box(s.get("riquadro"))
             for s in got.get("soggetti") or [] if isinstance(s, Mapping)}
    measured = 0
    small: set[str] = set()
    for key in asked:
        box = boxes.get(key)
        ratio = relative_width(got, box, garments)
        share = subject_share(box, graphic)
        if share is not None and share < MIN_SUBJECT_SHARE:
            small.add(key)
        if ratio is not None:
            sizes[key], reasons[key] = ratio, None
            measured += 1
        else:
            why = "Gemini non ha dato il riquadro di questo soggetto" if box is None else \
                "riquadro del soggetto scartato o capo non misurato"
            reasons[key] = f"{why} ({SECOND_ASK})"
    kept = [k for k in sizes if k not in small] or [max(sizes, key=lambda k: sizes[k] or 0)]
    conn.execute("DELETE FROM catalog_print_subjects WHERE print_id = ?", (print_id,))
    _write_subjects(conn, print_id, [k for k in kept if k in tree], tree, sizes, reasons)
    return measured


def locate_missing_boxes(conn, generate: Callable[..., str], download: Callable[[str], tuple[bytes, str]],
                         *, limit: int = 0) -> dict[str, int]:
    """Seconda domanda a Gemini SOLO per le grafiche e i soggetti senza misura: i riquadri che mancano (della
    grafica, del soggetto e del capo), con le foto di quei prodotti. Poi il codice misura come sempre. Quello che
    resta senza misura tiene il suo motivo (lo mostra il report) e non si richiede fino alla rilettura."""
    from trovai_pipeline.catalog_facets import MAX_PHOTOS_PER_PRODUCT

    stats = {"grafiche_senza_riquadro": 0, "riquadri_trovati": 0, "soggetti_misurati": 0, "chiamate_riquadri": 0}
    todo = graphics_without_box(conn)
    stats["grafiche_senza_riquadro"] = sum(len(v) for v in todo.values())
    ids = list(todo)[:limit] if limit > 0 else list(todo)
    photos = _PhotoCache(conn, download)
    tree = load_tree(conn)
    for start in range(0, len(ids), BOXES_PER_CALL):
        batch = {pid: todo[pid] for pid in ids[start:start + BOXES_PER_CALL]}
        images: list[tuple[int, bytes, str]] = []
        count: dict[int, int] = {}
        for pid in batch:
            for number in range(1, MAX_PHOTOS_PER_PRODUCT + 1):
                photo = photos.get(pid, number)
                if photo is None:
                    break
                images.append((pid, photo[0], photo[1]))
                count[pid] = number
        batch = {pid: items for pid, items in batch.items() if pid in count}
        if not batch:
            continue
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        try:
            reply = json.loads(generate(boxes_prompt(batch), images))
            stats["chiamate_riquadri"] += 1
        except Exception as exc:  # restano senza misura, con il loro motivo: si riprova al prossimo passaggio
            print(f"Riquadri mancanti non letti (prodotti {start + 1}-{start + len(batch)}): {str(exc)[:160]}")
            continue
        answers = {str(a.get("id")): a for a in reply if isinstance(a, Mapping)} if isinstance(reply, list) else {}
        for pid, items in batch.items():
            answer = answers.get(str(pid)) or {}
            garments = garment_boxes(answer.get("capo"))
            for number in range(1, count[pid] + 1):
                if number not in garments and (photo := photos.get(pid, number)) and (box := pixel_garment_box(photo[0])):
                    garments[number] = box
            found = {str(g.get("id")): g for g in answer.get("grafiche") or [] if isinstance(g, Mapping)}
            for item in items:
                # Non vista alla seconda domanda: resta com'e', con il motivo, fino alla rilettura.
                got = found.get(item["id"]) or {"foto": item.get("foto")}
                kind, row_id = item["id"][0], int(item["id"][1:])
                box = graphic_box(got.get("riquadro"))
                if kind == "s" and item.get("misurata"):
                    # La grafica ha gia' la sua misura: si misurano solo i soggetti (rispetto al riquadro di adesso).
                    graphic = box or graphic_box(conn.execute(
                        "SELECT riquadro FROM catalog_product_prints WHERE id = ?", (row_id,)).fetchone()[0])
                    stats["soggetti_misurati"] += _measure_subjects(
                        conn, row_id, item.get("soggetti_senza_riquadro", []), got, graphic, garments, tree)
                    continue
                missing = why_unmeasured(got, box, garments, photos=count[pid])
                ratio = relative_width(got, box, garments)
                number = photo_number(got)
                if ratio is None:
                    missing = f"{missing} ({SECOND_ASK})"
                else:
                    stats["riquadri_trovati"] += 1
                if kind == "s":
                    if box is None:
                        conn.execute("UPDATE catalog_product_prints SET misura_mancante = ? WHERE id = ?", (missing, row_id))
                    else:
                        conn.execute("UPDATE catalog_product_prints SET riquadro = ?, foto = ?, larghezza_relativa = ?, "
                                     "misura_mancante = ?, colori_dubbi = NULL WHERE id = ?",
                                     (box, number, ratio, None if ratio is not None else missing, row_id))
                    asked = item.get("soggetti_senza_riquadro", [])
                    direct = [r[0] for r in conn.execute(
                        "SELECT subject FROM catalog_print_subjects WHERE print_id = ? AND direct", (row_id,)).fetchall()]
                    if asked:
                        stats["soggetti_misurati"] += _measure_subjects(conn, row_id, asked, got, box, garments, tree)
                    elif ratio is not None and len(direct) == 1:
                        # Un soggetto solo vale quanto la grafica (e cosi' i nodi sopra di lui).
                        _write_subjects(conn, row_id, direct, tree, {direct[0]: ratio})
                    targets = [r[0] for r in conn.execute(
                        "SELECT id FROM catalog_product_logos WHERE print_id = ?", (row_id,)).fetchall()]
                else:
                    targets = [row_id]
                for logo_id in targets:
                    if box is None:
                        conn.execute("UPDATE catalog_product_logos SET misura_mancante = ? WHERE id = ?", (missing, logo_id))
                        continue
                    conn.execute("UPDATE catalog_product_logos SET riquadro = ?, foto = ?, larghezza_relativa = ?, "
                                 "grandezza_misurata = ?, misura_mancante = ?, colore_controllo = NULL, "
                                 "colori_dubbi = NULL WHERE id = ?",
                                 (box, number, ratio, measured_logo_size(ratio), None if ratio is not None else missing,
                                  logo_id))
        conn.commit()
    return stats


def check_logo_colors(conn, download: Callable[[str], tuple[bytes, str]],
                      reread: Callable[[str, bytes, str], str] | None = None, *, limit: int = 0) -> dict[str, int]:
    """Controlla sul ritaglio il colore di ogni logo che si vede in una foto: i pixel (nessun costo)
    contro Gemini. Se coincidono il colore e' "confermato"; se no, una seconda lettura del solo ritaglio
    (``reread``): conferma se concorda con i pixel o con la prima lettura di Gemini (due letture uguali),
    altrimenti il colore resta "incerto" (il sito mostra quei prodotti solo con il pulsante in fondo). Il
    colore del tessuto attorno al logo, scritto da Gemini insieme a quello del logo, si toglie. Un logo
    senza riquadro (detto dal negozio) non si tocca."""
    stats = {"loghi_controllati": 0, "colori_confermati": 0, "colori_incerti": 0, "riletture_colore": 0}
    rows = conn.execute("""
        SELECT id, product_id, riquadro, foto, colori FROM catalog_product_logos
        WHERE riquadro IS NOT NULL AND cardinality(colori) > 0
          AND (colore_controllo IS NULL OR controllo_versione < ?)
        ORDER BY product_id, id
    """, (LOGO_CHECK_VERSION,)).fetchall()
    photos = _PhotoCache(conn, download)
    for logo_id, product_id, box, number, colors in rows[:limit] if limit > 0 else rows:
        conn.commit()  # nessuna transazione aperta durante l'attesa
        photo = photos.get(int(product_id), int(number or 1))
        if photo is None:
            continue
        try:
            seen, background = logo_pixels(photo[0], list(box))
        except Exception as exc:
            print(f"Colore del logo {logo_id} non controllato: {str(exc)[:120]}")
            continue
        stats["loghi_controllati"] += 1
        final, verdict = list(colors), "confermato"
        if not pixels_agree(colors[0], seen):
            verdict = "incerto"
            if reread is not None:
                try:
                    crop, mime = crop_box(photo[0], list(box), margin=0.1)
                    answer = json.loads(reread(logo_color_prompt(), crop, mime))
                    stats["riletture_colore"] += 1
                    again = graphic_colors(answer.get("colori") if isinstance(answer, Mapping) else None)
                    if again and (pixels_agree(again[0], seen) or again[0] == colors[0]):
                        final, verdict = again, "confermato"
                except Exception as exc:  # senza seconda lettura il colore resta incerto
                    print(f"Seconda lettura del colore del logo {logo_id} non riuscita: {str(exc)[:120]}")
        if len(final) > 1 and background in final and background not in seen:
            final = [c for c in final if c != background]  # il tessuto attorno al logo non e' il logo
        stats["colori_confermati" if verdict == "confermato" else "colori_incerti"] += 1
        conn.execute("UPDATE catalog_product_logos SET colori = ?, colori_pixel = ?, colore_controllo = ?, "
                     "controllo_versione = ?, colori_dubbi = NULL WHERE id = ?", (final, seen, verdict, LOGO_CHECK_VERSION, logo_id))
    conn.commit()
    return stats


def check_graphic_colors(conn, download: Callable[[str], tuple[bytes, str]], *, limit: int = 0) -> dict[str, int]:
    """Confronta TUTTI i colori di disegni, scritte e loghi con i pixel del ritaglio e salva quelli in dubbio in
    colori_dubbi (vuoto: tutti confermati; NULL: non ancora controllati). Solo pixel, nessuna chiamata. Non cambia
    i colori ne' colore_controllo dei loghi, che il sito usa per la ricerca: un dubbio serve solo a mandare il
    prodotto all'analisi profonda."""
    stats = {"grafiche_controllate": 0, "colori_grafiche_dubbi": 0}
    rows = conn.execute("""
        SELECT 'catalog_product_prints', id, product_id, riquadro, foto, colori FROM catalog_product_prints
        WHERE riquadro IS NOT NULL AND cardinality(colori) > 0 AND colori_dubbi IS NULL
        UNION ALL
        SELECT 'catalog_product_logos', id, product_id, riquadro, foto, colori FROM catalog_product_logos
        WHERE print_id IS NULL AND riquadro IS NOT NULL AND cardinality(colori) > 0 AND colori_dubbi IS NULL
        ORDER BY 3, 1, 2
    """).fetchall()
    photos = _PhotoCache(conn, download)
    for table, row_id, product_id, box, number, colors in rows[:limit] if limit > 0 else rows:
        conn.commit()  # nessuna transazione aperta durante l'attesa
        photo = photos.get(int(product_id), int(number or 1))
        if photo is None:
            continue
        try:
            doubts = doubtful_colors(colors, *graphic_pixels(photo[0], list(box)))
        except Exception as exc:
            print(f"Colori della grafica {row_id} non controllati: {str(exc)[:120]}")
            continue
        stats["grafiche_controllate"] += 1
        stats["colori_grafiche_dubbi"] += bool(doubts)
        conn.execute(f"UPDATE {table} SET colori_dubbi = ? WHERE id = ?", (doubts, row_id))
    conn.commit()
    return stats


def embed_prints(conn, embed: Callable[[str], list[float]], *, limit: int = 0) -> int:
    """Vettore della descrizione di ogni stampa che non l'ha ancora (o l'ha di un altro modello).

    Il sito lo usa solo per ORDINARE le stampe che hanno passato i filtri."""
    ids = [int(r[0]) for r in conn.execute("""
        SELECT id FROM catalog_product_prints
        WHERE embedding IS NULL OR embedding_model IS DISTINCT FROM ? OR embedding_dimensions IS DISTINCT FROM ?
        ORDER BY id
    """, (MODEL_NAME, DIMENSIONS)).fetchall()]
    done = 0
    for print_id in ids[:limit] if limit > 0 else ids:
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        try:
            vector = embed(print_embedding_text(conn, print_id))
        except Exception as exc:  # resta senza vettore: si riprova al prossimo passaggio
            print(f"Vettore della stampa {print_id} non calcolato: {str(exc)[:120]}")
            continue
        if len(vector) != DIMENSIONS:
            continue
        conn.execute(f"""
            UPDATE catalog_product_prints SET embedding = CAST(? AS vector({DIMENSIONS})), embedding_model = ?,
                embedding_dimensions = ? WHERE id = ?
        """, ("[" + ",".join(str(v) for v in vector) + "]", MODEL_NAME, DIMENSIONS, print_id))
        done += 1
    conn.commit()
    return done
