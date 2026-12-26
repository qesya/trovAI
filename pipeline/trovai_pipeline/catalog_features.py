"""Caratteristiche e stili dei prodotti, con una tabella che li descrive.

Ogni caratteristica che l'utente puo' chiedere sta in ``feature_vocabulary`` (una riga
ciascuna, si aggiungono senza toccare il codice):
- ``kind``: "caratteristica" (impermeabile, zip...) oppure "stile" (elegante, sportivo...);
- ``sources``: dove si verifica, "testo" (cio' che il negozio dichiara, anche con prove
  implicite: Gore-Tex -> impermeabile) e/o "foto" (tag visivi gia' estratti da Gemini);
- ``query_terms``: come la chiede l'utente (li usa il sito, anche senza Gemini);
- ``text_terms``: parole sicure nel testo del prodotto; ``photo_terms``: tag delle foto;
- ``implied_by``: prove dai dati del catalogo, es. [{"material": ["gomma"], "sottocategoria":
  ["stivali"]}] -> uno stivale di gomma e' impermeabile anche se il negozio non lo scrive;
- ``opposites``: per gli stili, quelli contrari (per Gemini e per chi li vuole usare);
- ``simili``: per gli stili, quelli molto simili: chi chiede sportivo vede anche outdoor
  e streetwear, dopo i capi sportivi;
- ``guidance``: indicazioni per Gemini quando legge le descrizioni.
Sintassi dei termini: parole normali, "*" per qualsiasi finale ("impermeabil*").

Le caratteristiche dei prodotti finiscono in ``catalog_product_features`` con la fonte:
- "testo": regole sui termini sicuri, rifatte a ogni passaggio (nessun costo);
- "gemini": lettura della descrizione con una frase come prova (non salvata). Gemini
  viene chiamato solo per le voci non ancora controllate su quel testo: aggiungere una
  caratteristica costa una lettura per prodotto, non una nuova normalizzazione. Se cambia la
  spiegazione di una voce (guidance), si rilegge solo quella voce su tutti i prodotti;
- "foto": tag visivi gia' salvati, tradotti nelle voci della tabella (nessun costo);
- "dati": prove dai dati del catalogo (materiale, sottocategoria, tipologia).
La vista catalog_search espone ``features`` e ``styles`` per prodotto (tutti i colori,
le taglie e i negozi dello stesso modello).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping

from trovai_pipeline.database import prepare_schema, write_with_reconnect

KINDS = ("caratteristica", "stile")
SOURCES = ("testo", "gemini", "foto", "dati")

# Prima serie per abbigliamento e scarpe. I valori predefiniti vengono aggiornati a ogni
# passaggio; per personalizzare una riga predefinita metti origin = 'utente'.
DEFAULT_VOCABULARY: list[dict[str, Any]] = [
    # --- Caratteristiche dichiarate nel testo ---
    {"key": "impermeabile", "kind": "caratteristica", "label": "impermeabile", "sources": ["testo"],
     "query_terms": ["impermeabil*", "waterproof", "water proof", "rainproof", "gore tex", "goretex", "gtx",
                     "pioggia", "piov*", "resistent* all acqua", "resiste all acqua", "a prova d acqua",
                     "idrorepellent*", "anti acqua", "antiacqua", "water resistant"],
     "text_terms": ["impermeabil*", "waterproof", "water proof", "gore tex", "goretex", "gtx", "wasserdicht",
                    "stival* da pioggia", "rain boot*", "wellington*"],
     "implied_by": [{"material": ["gomma"], "sottocategoria": ["stivali"]}],
     "guidance": "non fa passare l'acqua: impermeabile, waterproof, membrana Gore-Tex/GTX, stivale da pioggia, "
                 "stivale interamente in gomma. NON bastano suola in gomma, idrorepellente, water resistant."},
    {"key": "antivento", "kind": "caratteristica", "label": "antivento", "sources": ["testo"],
     "query_terms": ["antivento", "anti vento", "frangivento", "windproof", "wind proof", "windstopper",
                     "wind resistant", "resistent* al vento", "per il vento", "contro il vento", "ventos*"],
     "text_terms": ["antivento", "anti vento", "frangivento", "windproof", "wind proof", "windstopper", "wind resistant"],
     "guidance": "protegge dal vento: antivento, windproof, windstopper."},
    {"key": "termico", "kind": "caratteristica", "label": "termico", "sources": ["testo"],
     "query_terms": ["termic*", "thermal", "thermo", "isolant*", "isolamento termico"],
     "text_terms": ["termic*", "thermal", "thermo", "thinsulate", "primaloft", "isolamento termico"],
     "guidance": "isolamento termico dichiarato: termico, thermal, Thinsulate, PrimaLoft."},
    {"key": "traspirante", "kind": "caratteristica", "label": "traspirante", "sources": ["testo"],
     "query_terms": ["traspir*", "breathable", "lascia respirare", "lasciano respirare"],
     "text_terms": ["traspirant*", "breathable"],
     "guidance": "il testo dice che e' traspirante (traspirante, breathable)."},
    {"key": "antiscivolo", "kind": "caratteristica", "label": "antiscivolo", "sources": ["testo"],
     "query_terms": ["antiscivolo", "anti scivolo", "non scivol*", "antislip", "anti slip", "slip resistant", "grip"],
     "text_terms": ["antiscivolo", "anti scivolo", "antislip", "anti slip", "non slip", "slip resistant"],
     "guidance": "suola o superficie dichiarata antiscivolo (anti-slip, slip resistant)."},
    {"key": "elasticizzato", "kind": "caratteristica", "label": "elasticizzato", "sources": ["testo"],
     "query_terms": ["elasticizzat*", "stretch", "elasticita"],
     "text_terms": ["elasticizzat*", "stretch", "elastan*", "elastane", "spandex", "lycra"],
     "guidance": "tessuto elastico: elasticizzato, stretch, con elastan/elastane/spandex/lycra."},
    {"key": "lavabile in lavatrice", "kind": "caratteristica", "label": "lavabile in lavatrice", "sources": ["testo"],
     "query_terms": ["lavabil* in lavatrice", "si lava in lavatrice", "lavatrice", "machine washable"],
     "text_terms": ["lavabil* in lavatrice", "lavaggio in lavatrice", "machine washable", "machine wash"],
     "guidance": "il testo dice che si lava in lavatrice (machine washable)."},
    # --- Caratteristiche dal testo e dalla foto ---
    {"key": "imbottito", "kind": "caratteristica", "label": "imbottito", "sources": ["testo", "foto"],
     "query_terms": ["imbottit*", "imbottitura", "padded", "insulated", "ovattat*"],
     "text_terms": ["imbottit*", "padded", "insulated", "puffer", "piumin*", "down jacket", "down filled",
                    "ovattat*"],
     # Dalla foto solo i segni chiari: "imbottito" tra le finiture compare anche per una
     # fodera in pelliccia o un bordo morbido. "Trapuntato" e' una voce a parte: una borsa
     # trapuntata non e' imbottita.
     "photo_terms": ["puffer", "piumin*"],
     "guidance": "imbottitura dichiarata: piumino, piuma, padded, insulated, ovatta. Una fodera semplice no."},
    {"key": "cappuccio", "kind": "caratteristica", "label": "con cappuccio", "sources": ["testo", "foto"],
     "query_terms": ["cappucci*", "incappucciat*", "hood", "hooded", "hoodie*"],
     "text_terms": ["cappucci*", "hood", "hooded", "hoodie*"],
     "photo_terms": ["cappucci*", "hood*"],
     "guidance": "ha un cappuccio (anche staccabile)."},
    {"key": "zip", "kind": "caratteristica", "label": "con zip", "sources": ["testo", "foto"],
     "query_terms": ["zip", "zip up", "full zip", "half zip", "cerniera", "cerniere", "lampo", "chiusura lampo", "zippat*"],
     "text_terms": ["zip", "full zip", "half zip", "quarter zip", "zip up", "zipper", "cerniera", "cerniere",
                    "chiusura lampo", "zippat*"],
     "photo_terms": ["zip*", "cernier*", "lampo"],
     "guidance": "chiusura o tasche con zip/cerniera."},
    {"key": "lacci", "kind": "caratteristica", "label": "con lacci", "sources": ["testo", "foto"],
     "query_terms": ["lacci", "laccio", "stringhe", "stringat*", "allacciat*"],
     "text_terms": ["lacci", "stringat*", "lace up", "laces", "allacciatura"],
     "photo_terms": ["lacci", "laccio", "stringhe", "stringat*"],
     "guidance": "chiusura con lacci o stringhe."},
    {"key": "tasche", "kind": "caratteristica", "label": "con tasche", "sources": ["testo", "foto"],
     "query_terms": ["tasca", "tasche", "taschino", "taschini"],
     "text_terms": ["tasca", "tasche", "taschino", "taschini", "pocket", "pockets"],
     "photo_terms": ["tasca", "tasche", "taschin*"],
     "guidance": "ha tasche o taschini."},
    {"key": "collo alto", "kind": "caratteristica", "label": "a collo alto", "sources": ["testo", "foto"],
     "query_terms": ["collo alto", "turtleneck", "mock neck", "lupett*", "dolcevit*", "roll neck", "rollneck"],
     "text_terms": ["collo alto", "dolcevita", "lupetto", "turtleneck", "roll neck", "rollneck", "mock neck"],
     "photo_terms": ["collo alto", "dolcevita", "lupetto"],
     "guidance": "collo alto, dolcevita o lupetto."},
    {"key": "vita alta", "kind": "caratteristica", "label": "a vita alta", "sources": ["testo", "foto"],
     "query_terms": ["vita alta", "high waist*", "high rise"],
     "text_terms": ["vita alta", "high waist*", "high rise"],
     "photo_terms": ["vita alta"],
     "guidance": "pantaloni, jeans o gonne a vita alta."},
    # --- Caratteristiche dalla foto (fantasia) ---
    {"key": "a righe", "kind": "caratteristica", "label": "a righe", "sources": ["testo", "foto"],
     "query_terms": ["a righe", "rigat*", "striped", "stripes"],
     "text_terms": ["a righe", "rigat*", "striped", "stripes"],
     "photo_terms": ["righe"],
     "guidance": "fantasia a righe."},
    {"key": "a quadri", "kind": "caratteristica", "label": "a quadri", "sources": ["testo", "foto"],
     "query_terms": ["a quadri", "quadrettat*", "scozzes*", "tartan"],
     "text_terms": ["a quadri", "quadrettat*", "scozzes*", "tartan", "plaid"],
     "photo_terms": ["quadri"],
     "guidance": "fantasia a quadri, scozzese o tartan."},
    {"key": "a fiori", "kind": "caratteristica", "label": "a fiori", "sources": ["testo", "foto"],
     "query_terms": ["a fiori", "fiorat*", "floreal*", "floral"],
     "text_terms": ["a fiori", "fiorat*", "floreal*", "floral"],
     "photo_terms": ["floreal*"],
     "guidance": "fantasia a fiori."},
    # --- Collo, maniche, chiusura, vestibilita', lunghezza, fantasia, vita, dettagli (dal testo e
    # dalla foto). Le voci dello stesso gruppo sono alternative tra loro (girocollo, scollo a V,
    # cappuccio...): il sito le usa per proporre "Vuoi vedere anche...?".
    {"key": "girocollo", "kind": "caratteristica", "label": "girocollo", "sources": ["testo", "foto"],
     "query_terms": ["girocoll*", "collo rotond*", "collo tond*", "scollo rotond*", "scollo tond*", "collo basso",
                     "crew neck", "crewneck", "round neck"],
     "text_terms": ["girocoll*", "collo rotondo", "collo tondo", "scollo rotondo", "crew neck", "crewneck", "round neck"],
     "photo_terms": ["girocoll*", "collo rotond*", "scollo rotond*", "crew neck"],
     "guidance": "collo rotondo aderente alla base del collo, senza colletto ne' cappuccio (girocollo, crew neck)."},
    {"key": "scollo a v", "kind": "caratteristica", "label": "con scollo a V", "sources": ["testo", "foto"],
     "query_terms": ["scollo a v", "collo a v", "scollatura a v", "v neck", "vneck"],
     "text_terms": ["scollo a v", "collo a v", "scollatura a v", "v neck", "vneck"],
     "photo_terms": ["scollo a v", "collo a v", "v neck"],
     "guidance": "scollatura a forma di V."},
    {"key": "colletto", "kind": "caratteristica", "label": "con colletto", "sources": ["testo", "foto"],
     "query_terms": ["colletto", "collett*", "collo polo", "colletto polo", "collo a camicia", "collo classico",
                     "collar", "polo collar", "shirt collar"],
     "text_terms": ["collo polo", "colletto polo", "polo collar", "collo a camicia", "colletto", "shirt collar"],
     "photo_terms": ["colletto", "collo polo", "collo a camicia"],
     "guidance": "colletto con risvolti (di polo, camicia, giacca, cappotto...)."},
    {"key": "maniche corte", "kind": "caratteristica", "label": "a maniche corte", "sources": ["testo", "foto"],
     "query_terms": ["manic* cort*", "mezz* manic*", "short sleeve*"],
     "text_terms": ["manica corta", "maniche corte", "mezza manica", "mezze maniche", "short sleeve*"],
     "photo_terms": ["manic* cort*", "mezz* manic*"],
     "guidance": "maniche che arrivano al massimo a meta' braccio."},
    {"key": "maniche lunghe", "kind": "caratteristica", "label": "a maniche lunghe", "sources": ["testo", "foto"],
     "query_terms": ["manic* lung*", "long sleeve*", "longsleeve"],
     "text_terms": ["manica lunga", "maniche lunghe", "long sleeve*", "longsleeve"],
     "photo_terms": ["manic* lung*"],
     "guidance": "maniche fino al polso."},
    {"key": "senza maniche", "kind": "caratteristica", "label": "senza maniche", "sources": ["testo", "foto"],
     "query_terms": ["senza maniche", "smanicat*", "sleeveless"],
     "text_terms": ["senza maniche", "smanicat*", "sleeveless"],
     "photo_terms": ["senza maniche", "smanicat*"],
     "guidance": "capo senza maniche (smanicato, sleeveless)."},
    {"key": "maniche a tre quarti", "kind": "caratteristica", "label": "a maniche a tre quarti", "sources": ["testo", "foto"],
     "query_terms": ["manic* a tre quarti", "manic* 3 4", "three quarter sleeve*"],
     "text_terms": ["maniche a tre quarti", "manica a tre quarti", "manica 3 4", "maniche 3 4", "three quarter sleeve*"],
     "photo_terms": ["tre quarti"],
     "guidance": "maniche che arrivano tra gomito e polso."},
    {"key": "bottoni", "kind": "caratteristica", "label": "con bottoni", "sources": ["testo", "foto"],
     "query_terms": ["bottoni", "abbottonat*", "con i bottoni", "button up", "button down"],
     "text_terms": ["abbottonatura", "chiusura a bottoni", "chiusura con bottoni", "button up", "button down", "button front"],
     "photo_terms": ["bottoni", "abbottonatura"],
     "guidance": "chiusura principale con bottoni (non bottoni solo decorativi o sui polsini)."},
    {"key": "strappo", "kind": "caratteristica", "label": "con chiusura a strappo", "sources": ["testo", "foto"],
     "query_terms": ["strappo", "velcro", "chiusura a strappo"],
     "text_terms": ["chiusura a strappo", "chiusure a strappo", "velcro", "hook and loop"],
     "photo_terms": ["strappo", "velcro"],
     "guidance": "chiusura a strappo (velcro)."},
    {"key": "slip on", "kind": "caratteristica", "label": "slip-on (da infilare)", "sources": ["testo", "foto"],
     "query_terms": ["slip on", "slipon", "da infilare", "senza allacciatura"],
     "text_terms": ["slip on", "slipon"],
     "photo_terms": ["slip on"],
     "guidance": "scarpa da infilare, senza lacci ne' chiusure."},
    {"key": "slim", "kind": "caratteristica", "label": "slim (aderente)", "sources": ["testo", "foto"],
     "query_terms": ["slim", "slim fit", "aderent*", "attillat*", "stretto", "stretti", "skinny"],
     "text_terms": ["slim fit", "vestibilita slim", "skinny fit", "aderente", "attillat*"],
     "photo_terms": ["slim", "aderent*", "skinny"],
     "guidance": "vestibilita' aderente o stretta (slim fit, skinny)."},
    {"key": "regular", "kind": "caratteristica", "label": "regular (vestibilita' classica)", "sources": ["testo", "foto"],
     "query_terms": ["regular", "regular fit", "vestibilita regolare", "vestibilita classica"],
     "text_terms": ["regular fit", "vestibilita regolare", "vestibilita regular", "straight fit"],
     "photo_terms": ["regular"],
     "guidance": "vestibilita' regolare, ne' aderente ne' ampia (regular, straight fit)."},
    {"key": "oversize", "kind": "caratteristica", "label": "oversize (ampio)", "sources": ["testo", "foto"],
     "query_terms": ["oversize*", "over size", "ampi*", "loose", "relaxed", "boxy", "baggy"],
     "text_terms": ["oversize*", "over size", "loose fit", "relaxed fit", "boxy", "baggy", "vestibilita ampia"],
     "photo_terms": ["oversize*", "ampi*", "boxy", "baggy"],
     "guidance": "vestibilita' ampia o abbondante (oversize, relaxed, boxy, baggy)."},
    {"key": "crop", "kind": "caratteristica", "label": "corto (crop)", "sources": ["testo", "foto"],
     "query_terms": ["crop", "cropped", "corto in vita", "sopra l ombelico"],
     "text_terms": ["crop", "cropped", "corto in vita"],
     "photo_terms": ["crop*"],
     "guidance": "capo corto che lascia scoperta la vita (crop top, cropped)."},
    {"key": "midi", "kind": "caratteristica", "label": "lunghezza midi", "sources": ["testo", "foto"],
     "query_terms": ["midi", "sotto il ginocchio", "a meta polpaccio"],
     "text_terms": ["midi", "lunghezza midi"],
     "photo_terms": ["midi"],
     "guidance": "gonna o abito che arriva sotto il ginocchio, a meta' polpaccio."},
    {"key": "maxi", "kind": "caratteristica", "label": "lungo (maxi)", "sources": ["testo", "foto"],
     "query_terms": ["maxi", "lung* fino ai piedi", "lung* fino alla caviglia"],
     "text_terms": ["maxi abito", "maxi dress", "gonna maxi", "maxi skirt", "lunghezza maxi", "abito lungo", "gonna lunga"],
     "photo_terms": ["maxi"],
     "guidance": "gonna, abito o cappotto lungo fino alla caviglia (maxi)."},
    {"key": "vita bassa", "kind": "caratteristica", "label": "a vita bassa", "sources": ["testo", "foto"],
     "query_terms": ["vita bassa", "low rise", "low waist"],
     "text_terms": ["vita bassa", "low rise", "low waist"],
     "photo_terms": ["vita bassa"],
     "guidance": "pantaloni, jeans o gonne a vita bassa."},
    {"key": "tinta unita", "kind": "caratteristica", "label": "in tinta unita", "sources": ["testo", "foto"],
     "query_terms": ["tinta unita", "monocolor*", "senza fantasi*", "plain"],
     "text_terms": ["tinta unita", "monocolore"],
     "photo_terms": ["tinta unita", "monocolor*"],
     "guidance": "tessuto di un solo colore, anche se c'e' sopra una stampa, una scritta o un logo "
                 "(niente righe, quadri, fiori o altre fantasie del tessuto)."},
    {"key": "a pois", "kind": "caratteristica", "label": "a pois", "sources": ["testo", "foto"],
     "query_terms": ["pois", "a pois", "a pallini", "polka dot*"],
     "text_terms": ["a pois", "pois", "polka dot*", "a pallini"],
     "photo_terms": ["pois", "pallini"],
     "guidance": "fantasia a pois o a pallini."},
    {"key": "animalier", "kind": "caratteristica", "label": "animalier", "sources": ["testo", "foto"],
     "query_terms": ["animalier", "leopardat*", "zebrat*", "maculat*", "pitonat*", "leopard*"],
     "text_terms": ["animalier", "leopardat*", "zebrat*", "maculat*", "pitonat*", "leopard print"],
     "photo_terms": ["animalier", "leopardat*", "zebrat*", "maculat*", "pitonat*"],
     "guidance": "fantasia animalier: leopardato, zebrato, pitonato, maculato."},
    {"key": "mimetico", "kind": "caratteristica", "label": "mimetico", "sources": ["testo", "foto"],
     "query_terms": ["mimetic*", "camouflage", "camo"],
     "text_terms": ["mimetic*", "camouflage", "camo"],
     "photo_terms": ["mimetic*", "camouflage", "camo"],
     "guidance": "fantasia mimetica (camouflage)."},
    {"key": "jacquard", "kind": "caratteristica", "label": "jacquard", "sources": ["testo", "foto"],
     "query_terms": ["jacquard*", "jaquard*"],
     "text_terms": ["jacquard", "jaquard"],
     "photo_terms": ["jacquard"],
     "guidance": "disegno tessuto dentro il tessuto (jacquard), non stampato sopra."},
    {"key": "tessuto a coste", "kind": "caratteristica", "label": "a coste", "sources": ["testo", "foto"],
     "query_terms": ["a coste", "costine", "costin*", "lavorazione a coste", "tessuto a coste", "rib knit",
                     "ribbed", "a costa"],
     "text_terms": ["a coste", "lavorazione a coste", "tessuto a coste", "maglia a coste", "rib knit", "ribbed"],
     "photo_terms": ["a coste", "costine"],
     "guidance": "tessuto o maglia a coste (righe in rilievo dello stesso colore) su tutto il capo, "
                 "non solo polsini o fondo."},
    {"key": "trapuntato", "kind": "caratteristica", "label": "trapuntato", "sources": ["testo", "foto"],
     "query_terms": ["trapuntat*", "quilted", "matelasse*", "matelassé"],
     "text_terms": ["trapuntato", "trapuntata", "trapuntati", "trapuntate", "quilted", "matelasse", "matelassé"],
     "photo_terms": ["trapuntat*", "quilted", "matelass*"],
     "guidance": "tessuto cucito a rombi, righe o riquadri in rilievo (trapuntato, quilted, matelasse'), "
                 "imbottito o no."},
    {"key": "con stampa", "kind": "caratteristica", "label": "con stampa o grafica", "sources": ["testo", "foto"],
     "query_terms": ["stampa", "stampat*", "grafic*", "print", "printed", "con disegno", "con scritta"],
     "text_terms": ["stampa grafica", "con stampa", "stampa frontale", "stampato", "stampata", "printed", "graphic print"],
     "photo_terms": ["stampa*", "grafic*"],
     "guidance": "immagine, disegno, grafica o scritta stampati SOPRA il tessuto (non una fantasia che copre "
                 "tutto il tessuto, non un ricamo, non una toppa). Regola: togli il logo del marchio e guarda cosa resta. Se "
                 "resta un'immagine con un suo soggetto (paesaggio, animale, persona, scritta non del marchio) "
                 "e' una stampa, anche se il logo sta dentro l'immagine. Se non resta niente perche' la grafica "
                 "e' il marchio stesso (nome, sigla, ovale, monogramma, simbolo del marchio, anche grande, "
                 "stilizzato o deformato, con gli elementi che lo accompagnano come un cuore o una stella "
                 "accanto al nome), o il logo di una tecnologia come GORE-TEX, NON e' una stampa: e' logo; una grande "
                 "scritta del marchio, anche deformata, e' logo. La grandezza non conta: un grande cuore ricamato e' "
                 "un ricamo, non una stampa. Il simbolo del marchio (il felino Puma, l'albero Timberland) e' logo. "
                 "Per ogni grafica scrivi anche cosa raffigura, i colori, la posizione e il riquadro (sezione "
                 "GRAFICHE): se dai \"con stampa\" la stampa deve essere li'."},
    {"key": "ricamato", "kind": "caratteristica", "label": "con ricamo", "sources": ["testo", "foto"],
     "query_terms": ["ricam*", "embroider*"],
     "text_terms": ["ricamato", "ricamata", "ricamati", "ricamate", "ricamo", "ricami", "embroidered", "embroidery"],
     "photo_terms": ["ricam*", "embroider*"],
     "guidance": "ricamo: disegno, scritta o logo cuciti con il filo sopra il tessuto, di qualsiasi grandezza. "
                 "Una scritta o un disegno lavorati nella maglia (jacquard, intarsio) o impressi in rilievo "
                 "nella pelle o nella gomma NON sono un ricamo. "
                 "Per ogni ricamo scrivi anche cosa raffigura, i colori, la posizione e il riquadro (sezione GRAFICHE)."},
    # Logo del marchio: "con logo" e' qualsiasi logo in vista e contiene "logo piccolo" e "logo
    # grande" (colonna contiene): un prodotto con una delle due ha anche "con logo" (vista
    # catalog_search), quindi "senza logo" toglie tutti i loghi.
    {"key": "con logo", "kind": "caratteristica", "label": "con logo in vista", "sources": ["testo", "foto"],
     # "logo stampato", "stampa del logo": frasi intere, cosi' "stampato" non vale anche per "con stampa".
     "query_terms": ["logo", "loghi", "logo in vista", "logo visibile", "logato", "logata", "logati", "logate",
                     "logo stampat*", "stampa del logo", "stampa logo", "logo print", "printed logo"],
     "text_terms": ["logato", "logata", "logati", "logate", "logo in vista", "logo a contrasto", "logo frontale",
                    "logo sul petto", "logo sulla manica", "logo sul retro"],
     "photo_terms": ["logo*"],
     "contiene": ["logo piccolo", "logo standard", "logo grande"],
     "guidance": "logo del marchio visibile sul capo, di qualsiasi grandezza e forma (nome, sigla, ovale, "
                 "monogramma, simbolo, anche stilizzato, ricamato o dentro una stampa). NON conta un logo che "
                 "indossando non si vede: etichetta interna, colletto interno, soletta, fodera (nella sezione GRAFICHE "
                 "ha posizione \"interno\"). NON e' un logo nemmeno un'etichetta o una targhetta cucita fuori con il "
                 "nome o il simbolo del marchio, ne' un cartellino appeso. Anche il logo di una tecnologia (GORE-TEX, Vibram) e' un logo. "
                 "Lo stesso marchio in punti diversi del capo sono loghi diversi, ognuno con la sua grandezza; "
                 "nella foto di un paio di scarpe lo stesso logo sulle due scarpe e' uno solo. "
                 "Indica anche la grandezza (logo piccolo, logo standard o logo grande) e quanto ne sei sicuro "
                 "(logo_confidenza); scrivi il logo anche nella sezione GRAFICHE con il suo riquadro (e quello di ogni soggetto), la stessa "
                 "grandezza e, se raffigura qualcosa (il coccodrillo Lacoste, il felino Puma), i suoi soggetti. "
                 "Se non vedi nessun logo nella foto, non dare \"con logo\" (vale solo se lo scrive il "
                 "negozio)."},
    {"key": "logo piccolo", "kind": "caratteristica", "label": "con logo piccolo", "sources": ["testo", "foto"],
     "query_terms": ["logo piccol*", "piccol* logo", "mini logo", "small logo", "micro logo", "logo discret*",
                     "logo piccino"],
     "text_terms": ["logo piccolo", "piccolo logo", "mini logo", "small logo", "micro logo", "logo discreto"],
     "photo_terms": ["logo piccol*", "piccol* logo", "mini logo"],
     "guidance": "logo del marchio piccolo: largo meno di circa un ottavo del capo (un piccolo simbolo sul "
                 "petto, su una manica, su una tasca, come un coccodrillo o un piccolo ricamo). Si misura il logo, "
                 "non la stampa che lo contiene: un piccolo logo dentro un grande disegno e' logo piccolo."},
    {"key": "logo standard", "kind": "caratteristica", "label": "con logo standard", "sources": ["testo", "foto"],
     "query_terms": ["logo standard", "logo medi*", "logo normal*", "logo classic*", "logo di media grandezza"],
     "text_terms": ["logo standard", "logo medio", "logo classico"],
     "photo_terms": ["logo medi*", "logo standard"],
     "guidance": "logo del marchio di grandezza normale: il classico logo sul petto o sul fianco, largo piu' di "
                 "un ottavo e meno di un terzo del capo (nome o simbolo leggibile ma non dominante). Si misura il "
                 "logo, non la stampa che lo contiene."},
    {"key": "logo grande", "kind": "caratteristica", "label": "con logo grande", "sources": ["testo", "foto"],
     "query_terms": ["logo grand*", "grand* logo", "maxi logo", "big logo", "logo oversize", "logone",
                     "logo enorme", "logo in evidenza"],
     "text_terms": ["logo grande", "maxi logo", "big logo", "logo oversize", "allover logo", "logo all over",
                    "maxi stampa logo"],
     "photo_terms": ["logo grand*", "maxi logo", "big logo"],
     "guidance": "logo del marchio grande, largo almeno un terzo del capo (gran parte del petto, della "
                 "schiena, della gamba, della patta di uno zaino), anche stilizzato o deformato (un grande ovale, "
                 "una grande sigla) o riempito da un'immagine. Si misura il logo, non la stampa che lo contiene."},
    {"key": "con applicazioni", "kind": "caratteristica", "label": "con applicazioni", "sources": ["testo", "foto"],
     "query_terms": ["applicazion*", "topp*", "patch*", "borchi*", "paillettes", "paillette", "strass", "perline"],
     "text_terms": ["applicazioni", "applicazione", "toppe", "toppa", "patch", "borchie", "borchiato", "borchiata",
                    "paillettes", "strass", "perline"],
     "photo_terms": ["applicazion*", "topp*", "patch*", "borchi*", "paillettes", "strass"],
     "guidance": "elementi applicati sopra il tessuto: toppe, patch, borchie, paillettes, strass, perline "
                 "(un'etichetta o una targhetta del marchio non e' un'applicazione). "
                 "Per ogni toppa con un disegno scrivi anche cosa raffigura, i colori, la posizione e il riquadro "
                 "(sezione GRAFICHE)."},
    {"key": "coulisse", "kind": "caratteristica", "label": "con coulisse", "sources": ["testo", "foto"],
     "query_terms": ["coulisse", "cordino", "cordin*", "drawstring", "laccetti"],
     "text_terms": ["coulisse", "drawstring", "cordino in vita", "cordino regolabile"],
     "photo_terms": ["coulisse", "cordin*"],
     "guidance": "cordino regolabile in vita, al cappuccio o sul fondo (coulisse, drawstring)."},
    {"key": "foderato", "kind": "caratteristica", "label": "foderato", "sources": ["testo", "foto"],
     "query_terms": ["foderat*", "fodera", "con la fodera", "lined"],
     "text_terms": ["foderat*", "fodera interna", "interno foderato", "fully lined"],
     "photo_terms": ["fodera", "foderat*"],
     "guidance": "ha una fodera interna (anche in pile o pelliccia sintetica)."},
    # --- Stili: dalla foto. Sono un filtro: chi chiede sportivo vede i capi sportivi e quelli
    # di uno stile molto simile (simili), prima quelli dello stile esatto; se non ce n'e'
    # nessuno, alternative con un avviso.
    {"key": "elegante", "kind": "stile", "label": "elegante", "sources": ["foto"],
     "query_terms": ["elegant*", "matrimonio", "cerimoni*", "formale", "raffinat*", "di classe", "gala",
                     "cocktail", "sartorial*"],
     "photo_terms": ["elegant*", "formal*", "raffinat*", "sartorial*", "cerimoni*"],
     "opposites": ["sportivo", "streetwear", "outdoor"], "simili": []},
    {"key": "sportivo", "kind": "stile", "label": "sportivo", "sources": ["foto"],
     "query_terms": ["sportiv*", "palestra", "running", "corsa", "allenamento", "fitness", "sport"],
     "photo_terms": ["sportiv*", "sport", "athleisure", "running", "atletic*"],
     "opposites": ["elegante"], "simili": ["outdoor", "streetwear"]},
    {"key": "streetwear", "kind": "stile", "label": "streetwear", "sources": ["foto"],
     "query_terms": ["streetwear", "street style", "urban*"],
     "photo_terms": ["streetwear", "street*", "urban*"],
     "opposites": ["elegante"], "simili": ["sportivo"]},
    {"key": "outdoor", "kind": "stile", "label": "outdoor", "sources": ["foto"],
     "query_terms": ["outdoor", "trekking", "montagna", "escursion*", "hiking"],
     "photo_terms": ["outdoor", "trekking", "montagna", "hiking", "escursion*"],
     "opposites": ["elegante"], "simili": ["sportivo"]},
    # --- Stagioni: dalla foto. Sono caratteristiche, non stili: chi chiede "per l'estate"
    # vede solo i capi estivi (non anche quelli di mezza stagione), con le alternative se
    # non ce n'e' nessuno; "non estivo" li toglie.
    {"key": "estivo", "kind": "caratteristica", "label": "estivo", "sources": ["foto"],
     "query_terms": ["estat*", "estiv*", "al mare", "per il mare", "spiaggia", "per il caldo"],
     "photo_terms": ["estat*", "estiv*"]},
    {"key": "invernale", "kind": "caratteristica", "label": "invernale", "sources": ["foto"],
     # "per il freddo" e' la condizione (invernale, imbottito o termico), non solo l'etichetta.
     "query_terms": ["invern*", "sulla neve", "per la neve"],
     "photo_terms": ["invern*"]},
    {"key": "primaverile", "kind": "caratteristica", "label": "primaverile", "sources": ["foto"],
     "query_terms": ["primaver*"],
     "photo_terms": ["primaver*"]},
    {"key": "autunnale", "kind": "caratteristica", "label": "autunnale", "sources": ["foto"],
     "query_terms": ["autunn*"],
     "photo_terms": ["autunn*"]},
]
# Gruppi delle caratteristiche. In un gruppo "alternativo" le voci sono modi diversi di fare la
# stessa parte del capo (il collo, le maniche...): il sito propone l'una a chi chiede l'altra.
# Negli altri gruppi (prestazioni, dettagli, stagione) le voci si sommano, non si sostituiscono.
# "exclusive": un capo ha UNA sola voce del gruppo (una vestibilita', una lunghezza...); se ne
# risultano due, resta quella con la prova piu' forte (vedi resolve_exclusive_features).
DEFAULT_FEATURE_GROUPS: list[dict[str, Any]] = [
    {"gruppo": "collo", "label": "collo", "alternative": True, "exclusive": True},
    {"gruppo": "maniche", "label": "maniche", "alternative": True, "exclusive": True},
    {"gruppo": "chiusura", "label": "chiusura", "alternative": True, "exclusive": False},
    {"gruppo": "vestibilita", "label": "vestibilita'", "alternative": True, "exclusive": True},
    {"gruppo": "lunghezza", "label": "lunghezza", "alternative": True, "exclusive": True},
    {"gruppo": "fantasia", "label": "fantasia del tessuto", "alternative": True, "exclusive": False},
    # Decorazioni messe SOPRA il tessuto (stampe, ricami, loghi, toppe): stanno su qualsiasi tessuto,
    # anche a tinta unita, e tra loro si sommano. Gruppo separato dalla fantasia del tessuto.
    {"gruppo": "decorazioni", "label": "decorazioni sopra il tessuto", "alternative": False, "exclusive": False},
    # Lavorazione del tessuto (a coste, trapuntato...): il rilievo del tessuto, non il disegno.
    # Sta con la tinta unita (maglione nero a coste) e con le fantasie.
    {"gruppo": "lavorazione", "label": "lavorazione del tessuto", "alternative": False, "exclusive": False},
    # Grandezza del logo del marchio: chi chiede il logo piccolo puo' volere anche quello grande, e un
    # capo puo' averli tutti e due (piccolo sul petto, grande sulla schiena).
    {"gruppo": "logo", "label": "grandezza del logo", "alternative": True, "exclusive": False},
    {"gruppo": "vita", "label": "vita", "alternative": True, "exclusive": True},
    {"gruppo": "dettagli", "label": "dettagli", "alternative": False, "exclusive": False},
    {"gruppo": "prestazioni", "label": "prestazioni", "alternative": False, "exclusive": False},
    {"gruppo": "stagione", "label": "stagione", "alternative": False, "exclusive": False},
]
# Eccezioni per singola voce (colonna in_gruppo):
# - "si_somma": in un gruppo esclusivo convive con le altre (un cappotto ha cappuccio E collo alto),
#   ma solo se anche l'altra voce ha una prova forte (testo o Gemini), non solo i tag della foto;
# - "esclusiva": in un gruppo dove le voci si sommano esclude le altre (tinta unita contro le
#   fantasie del tessuto: righe, quadri, fiori...), tranne quelle che "si sommano";
# - una voce che "si somma" in un gruppo non esclusivo sta con tutte, anche con quella esclusiva.
# Stampe, ricami, loghi e toppe non sono qui: stanno nel gruppo "decorazioni", separato dalla
# fantasia del tessuto, quindi non entrano mai in contrasto con la tinta unita.
DEFAULT_IN_GROUP = {"cappuccio": "si_somma", "tinta unita": "esclusiva"}
# Chiavi rinominate: i dati gia' salvati passano alla chiave nuova.
RENAMED_KEYS = {"collo polo": "colletto"}
_GROUP_OF = {
    "prestazioni": ["impermeabile", "antivento", "termico", "traspirante", "antiscivolo", "elasticizzato",
                    "lavabile in lavatrice", "imbottito"],
    "collo": ["girocollo", "scollo a v", "colletto", "collo alto", "cappuccio"],
    "maniche": ["maniche corte", "maniche lunghe", "senza maniche", "maniche a tre quarti"],
    "chiusura": ["zip", "bottoni", "lacci", "strappo", "slip on"],
    "vestibilita": ["slim", "regular", "oversize"],
    "lunghezza": ["crop", "midi", "maxi"],
    "fantasia": ["tinta unita", "a righe", "a quadri", "a fiori", "a pois", "animalier", "mimetico", "jacquard"],
    "lavorazione": ["tessuto a coste", "trapuntato"],
    "logo": ["logo piccolo", "logo standard", "logo grande"],
    "decorazioni": ["con stampa", "ricamato", "con logo", "con applicazioni"],
    "vita": ["vita alta", "vita bassa"],
    "dettagli": ["tasche", "coulisse", "foderato"],
    "stagione": ["estivo", "invernale", "primaverile", "autunnale"],
}
for _entry in DEFAULT_VOCABULARY:
    _entry["gruppo"] = next((g for g, keys in _GROUP_OF.items() if _entry["key"] in keys), None)
    _entry["in_gruppo"] = DEFAULT_IN_GROUP.get(_entry["key"])
DEFAULT_KEYS = tuple(entry["key"] for entry in DEFAULT_VOCABULARY)


# ---------------------------------------------------------------------------
# Termini e testo confrontabile (stessa sintassi nel sito: web/src/lib/server/features.ts)

def comparable(value: Any) -> str:
    """Minuscolo, senza accenti, punteggiatura come spazio: "GORE-TEX" -> "gore tex"."""
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def term_regex(term: str) -> str:
    """"resistent* all'acqua" -> resistent[a-z0-9]* all acqua."""
    parts = []
    for token in str(term).split():
        wildcard = token.endswith("*")
        words = comparable(token.rstrip("*"))
        if words:
            parts.append(re.escape(words).replace(r"\ ", " ") + ("[a-z0-9]*" if wildcard else ""))
    return " ".join(parts)


_NEGATED = r"(?<!\bnon )(?<!\bnot )(?<!\bsenza )(?<!\bno )(?<!\bwithout )"


def terms_pattern(terms: Iterable[str], *, skip_negated: bool = True) -> re.Pattern | None:
    sources = [term_regex(term) for term in terms if term_regex(term)]
    if not sources:
        return None
    return re.compile(rf"(?<![a-z0-9]){_NEGATED if skip_negated else ''}(?:{'|'.join(sources)})(?![a-z0-9])")


@dataclass(frozen=True)
class Entry:
    key: str
    kind: str
    label: str
    sources: tuple[str, ...]
    text_terms: tuple[str, ...] = ()
    photo_terms: tuple[str, ...] = ()
    implied_by: tuple = ()
    guidance: str = ""
    text_pattern: re.Pattern | None = field(default=None, compare=False, repr=False)
    photo_pattern: re.Pattern | None = field(default=None, compare=False, repr=False)


def make_entry(row: Mapping[str, Any]) -> Entry:
    text_terms = tuple(row.get("text_terms") or ())
    photo_terms = tuple(row.get("photo_terms") or ())
    return Entry(
        key=row["key"], kind=row["kind"], label=row.get("label") or row["key"],
        sources=tuple(row.get("sources") or ()), text_terms=text_terms, photo_terms=photo_terms,
        implied_by=tuple(c for c in (row.get("implied_by") or ()) if isinstance(c, Mapping)),
        guidance=row.get("guidance") or "",
        text_pattern=terms_pattern(text_terms), photo_pattern=terms_pattern(photo_terms),
    )


def default_entries() -> list[Entry]:
    return [make_entry(row) for row in DEFAULT_VOCABULARY]


# Frasi che contengono la parola di una voce ma parlano d'altro: si tolgono dal testo prima di
# cercarla. "piccolo logo stampato" e' un logo, non una stampa o una grafica sul capo.
TEXT_NOT_THIS: dict[str, tuple[str, ...]] = {
    "con stampa": ("logo stampat*", "logo e stampat*", "stampa del logo", "stampa logo", "stampa con logo",
                   "stampa con il logo", "logo in stampa", "logo print", "printed logo", "logo printed",
                   "maxi stampa logo", "stampa del marchio", "marchio stampat*",
                   "etichetta stampat*", "stampat* all'interno", "stampat* sul collo interno", "label stampat*"),
    # Un'etichetta o un logo interni non si vedono addosso.
    "con logo": ("logo interno", "logo all'interno", "etichetta con logo", "logo sull'etichetta"),
}
_NOT_THIS_PATTERNS = {key: terms_pattern(terms, skip_negated=False) for key, terms in TEXT_NOT_THIS.items()}


def text_features(text: str, entries: Iterable[Entry]) -> list[str]:
    """Caratteristiche scritte in modo esplicito (o implicito sicuro) nel testo."""
    padded = f" {comparable(text)} "
    found = []
    for e in entries:
        if e.kind != "caratteristica" or "testo" not in e.sources or not e.text_pattern:
            continue
        not_this = _NOT_THIS_PATTERNS.get(e.key)
        own = not_this.sub(" ", padded) if not_this else padded
        if e.text_pattern.search(own):
            found.append(e.key)
    return found


def data_features(facts: Mapping[str, Any], entries: Iterable[Entry]) -> list[str]:
    """Voci provate dai dati del catalogo: ogni condizione deve valere tutta
    (es. materiale gomma E sottocategoria stivali)."""
    def values(name: str) -> set[str]:
        value = facts.get(name)
        items = value if isinstance(value, (list, tuple, set)) else [value]
        return {comparable(part) for item in items if item for part in str(item).split(",") if comparable(part)}

    def holds(condition: Mapping[str, Any]) -> bool:
        return bool(condition) and all(
            values(name) & {comparable(v) for v in (allowed if isinstance(allowed, (list, tuple)) else [allowed])}
            for name, allowed in condition.items())

    return [e.key for e in entries if any(holds(c) for c in e.implied_by)]


# Dettagli che indossando non si vedono: non sono caratteristiche del capo (un logo sulla soletta).
INTERIOR_PLACES = re.compile(r"etichett|intern|soletta|sottopiede|plantare|fodera|label|insole", re.IGNORECASE)


def photo_tag_strings(tags: Any) -> list[str]:
    """Tutti i tag di una foto che descrivono il prodotto (dettagli, finiture, forma...)."""
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            return []
    if not isinstance(tags, Mapping):
        return []
    values: list[str] = [str(tags.get("tipo_articolo") or ""), str(tags.get("fantasia") or "")]
    for name in ("finiture", "forma", "stile", "stagione"):
        values += [str(v) for v in tags.get(name) or [] if v]
    values += [str(d.get("tipo") or "") for d in tags.get("dettagli") or []
               if isinstance(d, Mapping) and not INTERIOR_PLACES.search(str(d.get("posizione") or ""))]
    return [v for v in values if v.strip()]


def photo_features(tags: Any, entries: Iterable[Entry]) -> list[str]:
    """Voci della tabella (caratteristiche e stili) riconosciute nei tag di una foto."""
    strings = [f" {comparable(value)} " for value in photo_tag_strings(tags)]

    def own(key: str, text: str) -> str:
        # Stesse frasi escluse del testo: un "logo stampato" in foto e' un logo, non una stampa.
        not_this = _NOT_THIS_PATTERNS.get(key)
        return not_this.sub(" ", text) if not_this else text

    return [e.key for e in entries
            if "foto" in e.sources and e.photo_pattern and any(e.photo_pattern.search(own(e.key, s)) for s in strings)]


# ---------------------------------------------------------------------------
# Database

# Nomi con cui gli utenti chiedono le categorie, per il sito anche senza Gemini (tabella
# category_vocabulary). Si parte dai nomi che la pipeline usa per classificare i prodotti
# (feed_cleaner._SUBCATEGORY_RULES); alcune parole indicano piu' di una categoria e una
# caratteristica: "piumino" sono giacche, gilet e cappotti imbottiti, non solo cappotti.
# Le voci con origin 'utente' non vengono mai sovrascritte.
_CATEGORY_TERM_OVERRIDES: tuple[dict[str, Any], ...] = (
    {"terms": ["piumino", "piumini", "puffer", "piumotto", "piumotti"],
     "product_type": "abbigliamento", "features": ["imbottito"]},
    {"terms": ["dolcevita", "lupetto", "lupetti", "turtleneck"], "sottocategoria": "maglioni", "features": ["collo alto"]},
    {"terms": ["giubbotto", "giubbotti", "giubbino", "giubbini", "giubbetto", "giubbetti", "giaccone", "giacconi"],
     "sottocategoria": "giacche"},
    {"terms": ["berretto", "berretti", "cuffia", "cuffie", "beanie", "cappellino", "cappellini"],
     "sottocategoria": "cappelli"},
    {"terms": ["pantofole", "pantofola", "slipper", "slippers"], "sottocategoria": "ciabatte"},
    {"terms": ["stivali di gomma", "stivale di gomma", "stivali da pioggia", "stivali per la pioggia",
               "rain boots", "galosce"], "sottocategoria": "stivali", "features": ["impermeabile"]},
    {"terms": ["scarpe da ginnastica", "scarpa da ginnastica"], "sottocategoria": "sneakers"},
    {"terms": ["trolley", "bagaglio a mano"], "sottocategoria": "valigie"},
    # Parola generica: tutte le scarpe, non solo la sottocategoria "scarpe".
    {"terms": ["scarpe", "scarpa", "calzature", "calzatura"], "product_type": "scarpe"},
)


def default_category_terms() -> list[dict[str, Any]]:
    """Una riga per nome: term, sottocategoria, product_type, features."""
    from .feed_cleaner import _SUBCATEGORY_PRODUCT_TYPES, _SUBCATEGORY_RULES

    rows: dict[str, dict[str, Any]] = {}
    for subcategory, *aliases in _SUBCATEGORY_RULES:
        for alias in [subcategory, *aliases]:
            term = comparable(alias)
            if term and term not in rows:
                rows[term] = {"term": term, "sottocategoria": subcategory,
                              "product_type": _SUBCATEGORY_PRODUCT_TYPES.get(subcategory, "abbigliamento"),
                              "features": []}
    for override in _CATEGORY_TERM_OVERRIDES:
        subcategory = override.get("sottocategoria")
        product_type = override.get("product_type") or _SUBCATEGORY_PRODUCT_TYPES.get(subcategory or "", "abbigliamento")
        for alias in override["terms"]:
            term = comparable(alias)
            rows[term] = {"term": term, "sottocategoria": subcategory, "product_type": product_type,
                          "features": list(override.get("features") or [])}
    return sorted(rows.values(), key=lambda row: row["term"])


def ensure_category_schema(conn) -> None:
    """Nomi delle categorie chiesti dagli utenti (li legge il sito), con i valori predefiniti."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS category_vocabulary (
            term TEXT PRIMARY KEY,
            sottocategoria TEXT,
            product_type TEXT,
            features TEXT[] NOT NULL DEFAULT '{}',
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (sottocategoria IS NOT NULL OR product_type IS NOT NULL)
        )
    """)
    for row in default_category_terms():
        conn.execute("""
            INSERT INTO category_vocabulary (term, sottocategoria, product_type, features, origin)
            VALUES (?, ?, ?, CAST(? AS TEXT[]), 'predefinita')
            ON CONFLICT (term) DO UPDATE SET
                sottocategoria = excluded.sottocategoria, product_type = excluded.product_type,
                features = excluded.features, updated_at = CURRENT_TIMESTAMP
            WHERE category_vocabulary.origin = 'predefinita'
        """, (row["term"], row["sottocategoria"], row["product_type"], row["features"]))


def _rename_keys(conn) -> None:
    """Voci rinominate (RENAMED_KEYS): prodotti, controlli e decisioni passano alla chiave nuova;
    la riga vecchia predefinita sparisce (quelle scritte a mano restano)."""
    for old, new in RENAMED_KEYS.items():
        conn.execute("""
            INSERT INTO catalog_product_features (product_id, feature, source, confidence)
            SELECT product_id, ?, source, confidence FROM catalog_product_features WHERE feature = ?
            ON CONFLICT DO NOTHING
        """, (new, old))
        conn.execute("DELETE FROM catalog_product_features WHERE feature = ?", (old,))
        conn.execute("""
            INSERT INTO catalog_feature_checks (product_id, feature, text_sha256)
            SELECT product_id, ?, text_sha256 FROM catalog_feature_checks WHERE feature = ?
            ON CONFLICT DO NOTHING
        """, (new, old))
        conn.execute("DELETE FROM catalog_feature_checks WHERE feature = ?", (old,))
        conn.execute("DELETE FROM feature_vocabulary WHERE key = ? AND origin = 'predefinita'", (old,))


# Parti del capo: un sinonimo che nomina una parte diversa da quella della voce non e' un
# sinonimo ("polsini a costine" non e' "tessuto a coste": riguarda solo i polsini).
GARMENT_PARTS = {
    "polsini": "polsini", "polsino": "polsini", "cuff": "polsini", "cuffs": "polsini",
    "colletto": "collo", "collo": "collo", "collar": "collo", "neck": "collo", "scollo": "collo",
    "manica": "maniche", "maniche": "maniche", "sleeve": "maniche", "sleeves": "maniche",
    "orlo": "orlo", "fondo": "orlo", "hem": "orlo",
    "suola": "suola", "sole": "suola", "tacco": "tacco", "heel": "tacco", "punta": "punta", "toe": "punta",
    "tasca": "tasche", "tasche": "tasche", "pocket": "tasche", "pockets": "tasche",
    "cappuccio": "cappuccio", "hood": "cappuccio",
    "vita": "vita", "waist": "vita", "cintura": "vita", "waistband": "vita",
    "spalle": "spalle", "spalla": "spalle", "shoulder": "spalle",
    "schiena": "schiena", "retro": "schiena", "back": "schiena",
    "tomaia": "tomaia", "upper": "tomaia", "gamba": "gamba", "leg": "gamba",
    "fodera": "fodera", "lining": "fodera",
}
# Parole che dicono "tutto il capo" (il tessuto, la lavorazione): un sinonimo che nomina una
# parte sola e' piu' ristretto.
WHOLE_GARMENT_WORDS = {"tessuto", "lavorazione", "trama", "fabric", "knit", "maglia"}


def _parts(text: str) -> set[str]:
    words = comparable(text).split()
    parts = {GARMENT_PARTS[w] for w in words if w in GARMENT_PARTS}
    if any(w in WHOLE_GARMENT_WORDS for w in words):
        parts.add("tutto")
    return parts


def same_part(name: str, synonym: str) -> bool:
    """Il sinonimo parla della stessa parte del capo della voce? Se la voce non nomina nessuna
    parte ("platform", "risvolto"), un sinonimo che ne nomina una la precisa ("suola platform",
    "orlo risvoltato") e va bene; se la voce nomina una parte (o tutto il tessuto), il sinonimo
    non deve nominarne un'altra."""
    name_parts = _parts(name)
    synonym_parts = _parts(synonym) - {"tutto"}
    if not name_parts or not synonym_parts:
        return True
    return synonym_parts <= name_parts


def clean_gemini_synonyms(conn) -> int:
    """Toglie dalle voci entrate da Gemini i sinonimi di un'altra parte del capo. Le voci scritte a
    mano (origin 'utente') non si toccano. Restituisce quanti sinonimi ha tolto."""
    removed = 0
    rows = conn.execute("""
        SELECT key, query_terms, text_terms, photo_terms FROM feature_vocabulary WHERE origin = 'gemini'
    """).fetchall()
    for key, *lists in rows:
        cleaned = [[t for t in (terms or []) if same_part(key, t.replace("*", ""))] for terms in lists]
        dropped = sum(len(terms or []) - len(kept) for terms, kept in zip(lists, cleaned))
        if dropped:
            removed += dropped
            conn.execute("""
                UPDATE feature_vocabulary SET query_terms = CAST(? AS TEXT[]), text_terms = CAST(? AS TEXT[]),
                       photo_terms = CAST(? AS TEXT[]), updated_at = CURRENT_TIMESTAMP
                WHERE key = ? AND origin = 'gemini'
            """, (*cleaned, key))
    return removed


# ---------------------------------------------------------------------------
# Voci che si escludono: in un gruppo esclusivo (una vestibilita', una lunghezza...) o con una
# voce "esclusiva" (tinta unita) resta la voce con la prova piu' forte.

# Forza della prova: testo e dati del negozio > lettura di Gemini > tag automatici della foto.
SOURCE_STRENGTH = {"testo": 3, "dati": 3, "gemini": 2, "foto": 1}


def _strength(sources: Iterable[tuple[str, str]]) -> tuple[int, int]:
    """(prova piu' forte, quante fonti diverse) per una voce di un prodotto."""
    ranks = [SOURCE_STRENGTH.get(source, 1) if confidence == "alta" else 1 for source, confidence in sources]
    return (max(ranks, default=0), len(set(source for source, _ in sources)))


def losing_features(found: Mapping[str, list[tuple[str, str]]], group_of: Mapping[str, str | None],
                    exclusive_groups: Iterable[str], in_group: Mapping[str, str | None]) -> set[str]:
    """Voci di un prodotto da togliere perche' in contrasto con una voce con prova piu' forte.

    ``found``: voce -> [(fonte, confidenza)]. A parita' di prova restano tutte e due (non si sa
    quale sia giusta)."""
    exclusive = set(exclusive_groups)
    strength = {key: _strength(sources) for key, sources in found.items()}
    losers: set[str] = set()
    keys = list(found)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            group = group_of.get(a)
            if not group or group != group_of.get(b):
                continue
            rule_a, rule_b = in_group.get(a), in_group.get(b)
            # Una voce che si somma, in un gruppo non esclusivo, sta con tutte (stampa + tinta unita).
            if group not in exclusive and "si_somma" in (rule_a, rule_b):
                continue
            hard = "esclusiva" in (rule_a, rule_b) or (group in exclusive and "si_somma" not in (rule_a, rule_b))
            soft = group in exclusive and not hard  # una delle due "si somma"
            if not (hard or soft) or strength[a] == strength[b]:
                continue
            winner, loser = (a, b) if strength[a] > strength[b] else (b, a)
            # Una voce che si somma convive con l'altra, se l'altra non e' solo un tag della foto.
            if soft and strength[loser][0] > SOURCE_STRENGTH["foto"]:
                continue
            losers.add(loser)
    return losers


def resolve_exclusive_features(conn) -> int:
    """Toglie le voci in contrasto (tutte le loro fonti) e restituisce quante ne ha tolte."""
    if not _has_column(conn, "feature_groups", "exclusive"):
        return 0
    exclusive = [r[0] for r in conn.execute("SELECT gruppo FROM feature_groups WHERE exclusive").fetchall()]
    vocab = conn.execute("SELECT key, gruppo, in_gruppo FROM feature_vocabulary").fetchall()
    group_of = {r[0]: r[1] for r in vocab}
    in_group = {r[0]: r[2] for r in vocab}
    by_product: dict[int, dict[str, list[tuple[str, str]]]] = {}
    for product_id, feature, source, confidence in conn.execute(
            "SELECT product_id, feature, source, confidence FROM catalog_product_features").fetchall():
        by_product.setdefault(int(product_id), {}).setdefault(feature, []).append((source, confidence or "alta"))
    removed = 0
    for product_id, found in by_product.items():
        for loser in losing_features(found, group_of, exclusive, in_group):
            conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND feature = ?",
                         (product_id, loser))
            removed += 1
    return removed


def _has_column(conn, table: str, column: str) -> bool:
    return bool(conn.execute("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?
    """, (table, column)).fetchone())


def guidance_sha(entry: Entry) -> str:
    """Impronta della spiegazione che Gemini riceve per una voce (vedi feature_prompt)."""
    return text_sha(entry.guidance or entry.label)


def _remember_checked_guidance(conn) -> None:
    """Colonna guidance_sha256 delle letture: con quale spiegazione Gemini ha controllato la voce.

    Quando la colonna arriva, le letture gia' fatte prendono la spiegazione di adesso (prima che la
    lista predefinita venga aggiornata): cosi' si rileggono solo le voci la cui spiegazione cambia
    da qui in avanti, non tutto il catalogo."""
    if not conn.execute("SELECT to_regclass(current_schema() || '.catalog_feature_checks') IS NOT NULL").fetchone()[0]:
        return
    if _has_column(conn, "catalog_feature_checks", "guidance_sha256"):
        return
    conn.execute("ALTER TABLE catalog_feature_checks ADD COLUMN guidance_sha256 TEXT")
    rows = conn.execute("SELECT key, kind, label, guidance FROM feature_vocabulary").fetchall()
    for key, kind, label, guidance in rows:
        sha = guidance_sha(make_entry({"key": key, "kind": kind, "label": label, "guidance": guidance}))
        conn.execute("UPDATE catalog_feature_checks SET guidance_sha256 = ? WHERE feature = ?", (sha, key))


def ensure_feature_schema(conn) -> None:
    """Tabelle della lista e delle caratteristiche dei prodotti, con i valori predefiniti."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS feature_vocabulary (
            key TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('caratteristica', 'stile', 'occasione')),
            label TEXT NOT NULL,
            sources TEXT[] NOT NULL DEFAULT '{}',
            query_terms TEXT[] NOT NULL DEFAULT '{}',
            text_terms TEXT[] NOT NULL DEFAULT '{}',
            photo_terms TEXT[] NOT NULL DEFAULT '{}',
            opposites TEXT[] NOT NULL DEFAULT '{}',
            simili TEXT[] NOT NULL DEFAULT '{}',
            implied_by JSONB NOT NULL DEFAULT '[]',
            guidance TEXT,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("ALTER TABLE feature_vocabulary ADD COLUMN IF NOT EXISTS implied_by JSONB NOT NULL DEFAULT '[]'")
    conn.execute("ALTER TABLE feature_vocabulary ADD COLUMN IF NOT EXISTS simili TEXT[] NOT NULL DEFAULT '{}'")
    # Gruppo della caratteristica (collo, maniche...): vedi DEFAULT_FEATURE_GROUPS.
    conn.execute("ALTER TABLE feature_vocabulary ADD COLUMN IF NOT EXISTS gruppo TEXT")
    conn.execute("ALTER TABLE feature_vocabulary ADD COLUMN IF NOT EXISTS in_gruppo TEXT")
    # Voci contenute (con logo -> logo piccolo, logo grande): la vista catalog_search da' la voce
    # che contiene a ogni prodotto che ha una di quelle contenute.
    conn.execute("ALTER TABLE feature_vocabulary ADD COLUMN IF NOT EXISTS contiene TEXT[] NOT NULL DEFAULT '{}'")
    _remember_checked_guidance(conn)
    for row in DEFAULT_VOCABULARY:
        conn.execute("""
            INSERT INTO feature_vocabulary (key, kind, label, sources, query_terms, text_terms, photo_terms,
                                            opposites, simili, implied_by, guidance, gruppo, in_gruppo, contiene,
                                            origin)
            VALUES (?, ?, ?, CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]),
                    CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS JSONB), ?, ?, ?, CAST(? AS TEXT[]), 'predefinita')
            ON CONFLICT (key) DO UPDATE SET
                kind = excluded.kind, label = excluded.label, sources = excluded.sources,
                query_terms = excluded.query_terms, text_terms = excluded.text_terms,
                photo_terms = excluded.photo_terms, opposites = excluded.opposites, simili = excluded.simili,
                implied_by = excluded.implied_by, guidance = excluded.guidance, gruppo = excluded.gruppo,
                in_gruppo = excluded.in_gruppo, contiene = excluded.contiene, origin = 'predefinita',
                updated_at = CURRENT_TIMESTAMP
            -- Una voce entrata da Gemini che diventa predefinita prende le regole nuove; quelle
            -- scritte a mano (origin 'utente') non si toccano.
            WHERE feature_vocabulary.origin IN ('predefinita', 'gemini')
        """, (row["key"], row["kind"], row["label"], list(row["sources"]), list(row.get("query_terms") or []),
              list(row.get("text_terms") or []), list(row.get("photo_terms") or []),
              list(row.get("opposites") or []), list(row.get("simili") or []),
              json.dumps(row.get("implied_by") or []), row.get("guidance"), row.get("gruppo"), row.get("in_gruppo"),
              list(row.get("contiene") or [])))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS feature_groups (
            gruppo TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            alternative BOOLEAN NOT NULL DEFAULT FALSE,
            origin TEXT NOT NULL DEFAULT 'utente',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("ALTER TABLE feature_groups ADD COLUMN IF NOT EXISTS exclusive BOOLEAN NOT NULL DEFAULT FALSE")
    for group in DEFAULT_FEATURE_GROUPS:
        conn.execute("""
            INSERT INTO feature_groups (gruppo, label, alternative, exclusive, origin) VALUES (?, ?, ?, ?, 'predefinita')
            ON CONFLICT (gruppo) DO UPDATE SET label = excluded.label, alternative = excluded.alternative,
                exclusive = excluded.exclusive, updated_at = CURRENT_TIMESTAMP
            WHERE feature_groups.origin = 'predefinita'
        """, (group["gruppo"], group["label"], group["alternative"], group["exclusive"]))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_product_features (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            feature TEXT NOT NULL,
            source TEXT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, feature, source)
        )
    """)
    # Fonti ammesse (anche nei database creati prima della fonte "dati").
    conn.execute("ALTER TABLE catalog_product_features DROP CONSTRAINT IF EXISTS catalog_product_features_source_check")
    conn.execute("ALTER TABLE catalog_product_features ADD CONSTRAINT catalog_product_features_source_check "
                 "CHECK (source IN ('testo', 'gemini', 'foto', 'dati', 'occasioni'))")
    conn.execute("CREATE INDEX IF NOT EXISTS catalog_product_features_feature_idx ON catalog_product_features(feature)")
    # Quanto e' sicura la voce: "alta" dal testo, dai materiali o dalla foto per cio' che si vede
    # (collo, maniche...); "buona" o "media" per le prestazioni (impermeabile...) viste SOLO in
    # foto, senza nulla nel feed del negozio. Il sito mostra prima i prodotti sicuri.
    conn.execute("ALTER TABLE catalog_product_features ADD COLUMN IF NOT EXISTS confidence TEXT NOT NULL DEFAULT 'alta'")
    conn.execute("ALTER TABLE catalog_product_features DROP CONSTRAINT IF EXISTS catalog_product_features_confidence_check")
    conn.execute("ALTER TABLE catalog_product_features ADD CONSTRAINT catalog_product_features_confidence_check "
                 "CHECK (confidence IN ('alta', 'buona', 'media', 'dal testo'))")
    # Voci gia' chieste a Gemini per un prodotto, con l'impronta del testo letto: se il
    # negozio cambia la descrizione, la voce viene richiesta di nuovo.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_feature_checks (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            feature TEXT NOT NULL,
            text_sha256 TEXT NOT NULL,
            guidance_sha256 TEXT,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, feature)
        )
    """)
    # Caratteristiche chieste dagli utenti che non sono nella lista: le piu' frequenti
    # sono le prossime da aggiungere (le registra il sito).
    conn.execute("""
        CREATE TABLE IF NOT EXISTS feature_requests (
            term TEXT PRIMARY KEY,
            times INTEGER NOT NULL DEFAULT 0,
            first_seen TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Caratteristiche nuove proposte da Gemini (una riga per prodotto, senza la frase di prova):
    # promote_proposals le aggiunge alla lista quando compaiono su abbastanza prodotti.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS feature_proposals (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            term TEXT NOT NULL,
            synonyms TEXT[] NOT NULL DEFAULT '{}',
            gruppo TEXT NOT NULL DEFAULT 'dettagli',
            seen_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, term)
        )
    """)
    # Voci del negozio smentite dalla foto: due letture di Gemini uguali (la prima e una seconda
    # solo sulla foto) contro il testo del negozio. Valgono finche' il testo non cambia (text_sha256
    # = impronta del solo testo del negozio); apply_feature_rules non le rimette.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_feature_photo_checks (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            feature TEXT NOT NULL,
            text_sha256 TEXT NOT NULL,
            verdict TEXT NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, feature)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_feature_overrides (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            feature TEXT NOT NULL,
            replaced_by TEXT NOT NULL,
            text_sha256 TEXT NOT NULL,
            decided_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, feature)
        )
    """)
    # Foto vera giudicata da Gemini: se non mostra il prodotto (solo una ruota, una suola) non si usa.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_photo_reviews (
            product_id BIGINT PRIMARY KEY REFERENCES catalog_products(id) ON DELETE CASCADE,
            utile BOOLEAN NOT NULL,
            reviewed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    _rename_keys(conn)
    clean_gemini_synonyms(conn)
    ensure_category_schema(conn)
    # Occasioni d'uso (trekking, palestra, matrimonio...): catalog_occasions.py.
    from trovai_pipeline.catalog_occasions import ensure_occasion_schema

    ensure_occasion_schema(conn)
    # Facce dei prodotti: formalita', estetica, condizioni (catalog_facets.py).
    from trovai_pipeline.catalog_facets import ensure_facet_schema

    ensure_facet_schema(conn)
    # Stampe e loro soggetti (catalog_prints.py).
    from trovai_pipeline.catalog_prints import ensure_print_schema

    ensure_print_schema(conn)
    # Elenchi chiusi per grafiche e stili (Fase 1.2): pronti, non ancora usati.
    from trovai_pipeline.tag_vocabularies import ensure_tag_vocabularies

    ensure_tag_vocabularies(conn)
    # Tipi di articolo in cui la grandezza del logo non conta (logo_sizes.py).
    from trovai_pipeline.logo_sizes import ensure_logo_size_schema

    ensure_logo_size_schema(conn)
    api_roles = [row[0] for row in conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall()]
    for table in ("feature_vocabulary", "catalog_product_features", "catalog_feature_checks", "feature_requests",
                  "category_vocabulary", "feature_groups", "feature_proposals", "catalog_feature_overrides",
                  "catalog_feature_photo_checks", "print_subject_vocabulary", "catalog_product_prints",
                  "catalog_print_subjects", "logo_size_types", "catalog_photo_reviews", "catalog_product_logos"):
        conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        for role in ["PUBLIC", *api_roles]:
            conn.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")


def load_entries(conn) -> list[Entry]:
    rows = conn.execute("""
        SELECT key, kind, label, sources, text_terms, photo_terms, guidance, implied_by
        FROM feature_vocabulary WHERE enabled AND kind IN ('caratteristica', 'stile') ORDER BY kind, key
    """).fetchall()
    return [make_entry({"key": r[0], "kind": r[1], "label": r[2], "sources": r[3], "text_terms": r[4],
                        "photo_terms": r[5], "guidance": r[6],
                        "implied_by": json.loads(r[7]) if isinstance(r[7], str) else r[7]}) for r in rows]


def _product_texts(conn) -> dict[int, str]:
    rows = conn.execute("""
        SELECT id, concat_ws(' . ', source_title, canonical_title, description) FROM catalog_products
    """).fetchall()
    return {int(r[0]): r[1] or "" for r in rows}


MATERIALS_PREFIX = "MATERIALI: "


def _product_materials(conn) -> dict[int, str]:
    """Materiali dichiarati dal negozio per le varianti del prodotto (tabella dei materiali).
    Mai quelli riempiti dalla foto (filled_fields): non sono una prova del negozio."""
    from_photo = "FALSE"
    if conn.execute("SELECT to_regclass(current_schema() || '.offer_visual_enrichments') IS NOT NULL").fetchone()[0]:
        from_photo = """EXISTS (
            SELECT 1 FROM merchant_offers AS offers
            JOIN offer_visual_enrichments AS enrich ON enrich.offer_id = offers.id
            WHERE offers.variant_id = variants.id
              AND COALESCE(jsonb_exists(enrich.filled_fields, 'material'), FALSE))"""
    rows = conn.execute(f"""
        SELECT variants.product_id, string_agg(DISTINCT variants.material, ', ' ORDER BY variants.material)
        FROM product_variants AS variants
        WHERE variants.material IS NOT NULL AND btrim(variants.material) <> '' AND NOT {from_photo}
        GROUP BY variants.product_id
    """).fetchall()
    return {int(r[0]): r[1] for r in rows if r[1]}


def _photo_rows(conn) -> list[tuple[int, Any]]:
    """(prodotto, tag della foto) per tutte le foto lette da Gemini."""
    if not conn.execute("SELECT to_regclass(current_schema() || '.offer_visual_enrichments') IS NOT NULL").fetchone()[0]:
        return []
    rows = conn.execute("""
        SELECT variants.product_id, assets.visual_tags_json
        FROM offer_visual_enrichments AS links
        JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
        JOIN merchant_offers AS offers ON offers.id = links.offer_id
        JOIN product_variants AS variants ON variants.id = offers.variant_id
        WHERE assets.visual_tags_json IS NOT NULL
        ORDER BY variants.product_id, assets.id
    """).fetchall()
    return [(int(r[0]), r[1]) for r in rows]


def photo_description(tag_lists: Iterable[Any]) -> str:
    """Descrizione breve delle foto di un prodotto (tipo, fantasia, forma, dettagli...),
    senza ripetizioni: e' la riga "FOTO" che Gemini legge insieme al testo del negozio."""
    seen: list[str] = []
    for tags in tag_lists:
        for value in photo_tag_strings(tags):
            clean = " ".join(str(value).split())
            if clean and clean.lower() not in {v.lower() for v in seen}:
                seen.append(clean)
    return "; ".join(seen)


def unusable_photo_products(conn) -> set[int]:
    """Prodotti la cui foto, per Gemini, non mostra il prodotto (solo una ruota, una suola, la scatola):
    per loro contano solo il testo del negozio e Gemini sul testo."""
    if not conn.execute("SELECT to_regclass(current_schema() || '.catalog_photo_reviews') IS NOT NULL").fetchone()[0]:
        return set()
    return {int(r[0]) for r in conn.execute("SELECT product_id FROM catalog_photo_reviews WHERE NOT utile").fetchall()}


def _photo_texts(conn) -> dict[int, str]:
    grouped: dict[int, list[Any]] = {}
    unusable = unusable_photo_products(conn)
    for product_id, tags in _photo_rows(conn):
        if product_id in unusable:
            continue
        grouped.setdefault(product_id, []).append(tags)
    return {pid: photo_description(tags) for pid, tags in grouped.items()}


def _replace_source(conn, source: str, found: dict[int, list[str]]) -> int:
    conn.execute("DELETE FROM catalog_product_features WHERE source = ?", (source,))
    rows = [(product_id, feature, source) for product_id, features in found.items() for feature in features]
    if rows:
        conn.executemany("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, ?, ?)"
                         " ON CONFLICT DO NOTHING", rows)
    return len(rows)


def apply_measured_logo_sizes(conn) -> int:
    """La grandezza misurata dei loghi (riquadro del logo rispetto al capo) vale piu' di quella detta da
    Gemini a occhio: per ogni prodotto con un logo misurato le grandezze di Gemini diventano quelle
    misurate; anche una grandezza scritta dal negozio (o da un tag della foto) che non coincide con
    nessun logo misurato si toglie. Gli articoli dove la grandezza non conta restano senza
    (logo_sizes.py). Senza misura vale la grandezza scritta dal negozio, non quella detta a occhio da
    Gemini. Infine le grandezze di Gemini rimaste senza "con logo" (logo tolto perche' non si vede) si
    tolgono."""
    from trovai_pipeline.logo_sizes import LOGO, SIZES, neutral_products

    if not conn.execute("SELECT to_regclass(current_schema() || '.catalog_product_logos') IS NOT NULL").fetchone()[0]:
        return 0
    from trovai_pipeline.catalog_prints import measured_logo_size

    # Soglie cambiate: la grandezza si ricalcola dalla larghezza gia' misurata (nessuna chiamata).
    for logo_id, ratio, size in conn.execute("""
        SELECT id, larghezza_relativa, grandezza_misurata FROM catalog_product_logos WHERE larghezza_relativa IS NOT NULL
    """).fetchall():
        if measured_logo_size(float(ratio)) != size:
            conn.execute("UPDATE catalog_product_logos SET grandezza_misurata = ? WHERE id = ?",
                         (measured_logo_size(float(ratio)), logo_id))
    measured: dict[int, set[str]] = {}
    for product_id, size in conn.execute("""
        SELECT product_id, grandezza_misurata FROM catalog_product_logos WHERE grandezza_misurata IS NOT NULL
    """).fetchall():
        measured.setdefault(int(product_id), set()).add(str(size))
    neutral = neutral_products(conn)
    changed = 0
    sizes_sql = ', '.join('?' for _ in SIZES)
    for product_id, sizes in measured.items():
        if product_id in neutral:
            continue
        wrong = [s for s in SIZES if s not in sizes]
        removed = conn.execute(
            f"DELETE FROM catalog_product_features WHERE product_id = ? AND source IN ('testo', 'foto') "
            f"AND feature IN ({', '.join('?' for _ in wrong)})", (product_id, *wrong)).rowcount if wrong else 0
        current = {r[0] for r in conn.execute(
            f"SELECT feature FROM catalog_product_features WHERE product_id = ? AND source = 'gemini' "
            f"AND feature IN ({', '.join('?' for _ in SIZES)})", (product_id, *SIZES)).fetchall()}
        if current == sizes:
            changed += 1 if removed else 0
            continue
        conn.execute(f"DELETE FROM catalog_product_features WHERE product_id = ? AND source = 'gemini' "
                     f"AND feature IN ({sizes_sql})", (product_id, *SIZES))
        conn.executemany("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, ?, 'gemini') "
                         "ON CONFLICT DO NOTHING", [(product_id, size) for size in sorted(sizes | {LOGO})])
        changed += 1
    # Logo non misurato: la grandezza scritta dal negozio vale piu' di quella detta a occhio da Gemini.
    changed += conn.execute(f"""
        DELETE FROM catalog_product_features AS f
        WHERE f.source = 'gemini' AND f.feature IN ({sizes_sql})
          AND NOT EXISTS (SELECT 1 FROM catalog_product_logos AS l
                          WHERE l.product_id = f.product_id AND l.grandezza_misurata IS NOT NULL)
          AND EXISTS (SELECT 1 FROM catalog_product_features AS t
                      WHERE t.product_id = f.product_id AND t.source = 'testo' AND t.feature IN ({sizes_sql}))
          AND NOT EXISTS (SELECT 1 FROM catalog_product_features AS t
                          WHERE t.product_id = f.product_id AND t.source = 'testo' AND t.feature = f.feature)
    """, (*SIZES, *SIZES)).rowcount or 0
    changed += conn.execute(f"""
        DELETE FROM catalog_product_features AS f
        WHERE f.source = 'gemini' AND f.feature IN ({sizes_sql})
          AND NOT EXISTS (SELECT 1 FROM catalog_product_features AS l WHERE l.product_id = f.product_id AND l.feature = ?)
    """, (*SIZES, LOGO)).rowcount or 0
    return changed


def drop_denied_photo_voices(conn) -> int:
    """I tag vecchi delle foto perdono contro Gemini: una voce "si vede" che Gemini ha controllato
    (lettura registrata) e non ha dato a quel prodotto, o ha dato solo per il testo del negozio ("dal
    testo": nella foto non la vede), non resta solo per un tag della foto."""
    return conn.execute("""
        DELETE FROM catalog_product_features AS f
        WHERE f.source = 'foto'
          AND EXISTS (SELECT 1 FROM catalog_feature_checks AS c
                      WHERE c.product_id = f.product_id AND c.feature = f.feature)
          AND NOT EXISTS (SELECT 1 FROM catalog_product_features AS g
                          WHERE g.product_id = f.product_id AND g.feature = f.feature AND g.source = 'gemini'
                            AND g.confidence IS DISTINCT FROM 'dal testo')
          AND EXISTS (SELECT 1 FROM feature_vocabulary AS v
                      WHERE v.key = f.feature AND 'testo' = ANY(v.sources) AND 'foto' = ANY(v.sources))
    """).rowcount or 0


def apply_feature_rules(conn) -> dict[str, int]:
    """Caratteristiche dal testo (termini sicuri) e dalle foto (tag gia' salvati): nessun costo."""
    entries = load_entries(conn)
    texts = _product_texts(conn)
    from_text = {pid: text_features(text, entries) for pid, text in texts.items()}
    # Voci del negozio smentite da due letture uguali della foto (finche' il testo e' lo stesso).
    for product_id, feature, sha in conn.execute(
            "SELECT product_id, feature, text_sha256 FROM catalog_feature_overrides").fetchall():
        product_id = int(product_id)
        if product_id in texts and text_sha(texts[product_id]) == sha and feature in from_text.get(product_id, []):
            from_text[product_id] = [f for f in from_text[product_id] if f != feature]
    from_photo: dict[int, list[str]] = {}
    unusable = unusable_photo_products(conn)
    for product_id, tags in _photo_rows(conn):
        if product_id in unusable:
            continue
        found = from_photo.setdefault(product_id, [])
        found.extend(f for f in photo_features(tags, entries) if f not in found)
    facts = conn.execute("""
        SELECT products.id, products.sottocategoria, products.product_type, array_agg(DISTINCT variants.material)
        FROM catalog_products AS products
        LEFT JOIN product_variants AS variants ON variants.product_id = products.id
        GROUP BY products.id, products.sottocategoria, products.product_type
    """).fetchall()
    from_data = {int(r[0]): data_features({"sottocategoria": r[1], "product_type": r[2], "material": r[3] or []}, entries)
                 for r in facts}
    # Voci tolte dalla lista: niente piu' caratteristiche da Gemini con quel nome.
    conn.execute("DELETE FROM catalog_product_features WHERE source = 'gemini' AND feature NOT IN "
                 "(SELECT key FROM feature_vocabulary WHERE enabled)")
    result = {
        "prodotti": len(texts),
        "caratteristiche_dal_testo": _replace_source(conn, "testo", from_text),
        "caratteristiche_dalle_foto": _replace_source(conn, "foto", from_photo),
        "caratteristiche_dai_dati": _replace_source(conn, "dati", from_data),
    }
    result["grandezze_logo_misurate"] = apply_measured_logo_sizes(conn)
    result["tag_foto_smentiti"] = drop_denied_photo_voices(conn)
    # Voci che si escludono (oversize e regular...): resta quella con la prova piu' forte.
    result["voci_in_contrasto_tolte"] = resolve_exclusive_features(conn)
    # Articoli in cui la grandezza del logo non conta (scarpe, occhiali...): resta "con logo".
    from trovai_pipeline.logo_sizes import classify_new_types, drop_sizes_on_neutral

    classify_new_types(conn, None)  # abbigliamento: grandezza; gli altri tipi nuovi li classifica Gemini
    result["grandezze_logo_tolte"] = drop_sizes_on_neutral(conn)
    return result


# ---------------------------------------------------------------------------
# Gemini: legge le descrizioni solo per le voci non ancora controllate

FEATURE_BATCH_SIZE = 10
MAX_FAILED_BATCHES_IN_A_ROW = 3


def text_sha(text: str) -> str:
    return hashlib.sha256(comparable(text).encode("utf-8")).hexdigest()


PHOTO_PREFIX = "FOTO: "


def feature_prompt(products: list[tuple[int, str]], entries: list[Entry],
                   groups: Mapping[str, str] | None = None, with_photo: Iterable[int] = (),
                   print_tree: Mapping[str, tuple[str | None, list[str]]] | None = None,
                   brand_notes: Mapping[int, str] | None = None) -> str:
    """Testo del negozio (e riga FOTO con quello che si vede nelle foto) -> caratteristiche.

    ``groups`` (gruppo -> nome) serve per le caratteristiche nuove che Gemini propone.
    ``with_photo``: prodotti di cui Gemini riceve anche la foto vera.
    ``print_tree``: albero dei soggetti delle stampe; si chiedono le stampe se tra le voci c'e' "con stampa".
    """
    from trovai_pipeline.catalog_prints import GRAPHIC_FEATURES, LOGO_FEATURES, prints_prompt
    from trovai_pipeline.logo_sizes import SIZES

    asks_prints = print_tree is not None and any(e.key in GRAPHIC_FEATURES + LOGO_FEATURES for e in entries)
    print_rule = prints_prompt(print_tree) if asks_prints and print_tree is not None else ""
    print_field = ', "stampe": [{"tecnica": ..., "del_marchio": true/false, "etichetta": true/false, "posizione": ..., "grandezza": ..., ' \
        '"tipo": ..., "stile": ..., "testo": ..., "scena": ..., "descrizione": ..., "colori": [...], ' \
        '"foto": 1, "riquadro": [ymin, xmin, ymax, xmax], ' \
        '"soggetti": [{"nome": ..., "sinonimi": [...], "sopra": ..., "di": ..., "riquadro": [ymin, xmin, ymax, xmax]}]}]' \
        if print_rule else ""
    asks_sizes = any(e.key in SIZES for e in entries)
    size_rule = """
GRANDEZZA DEL LOGO: se dai "logo piccolo", "logo standard" o "logo grande", scrivi in "logo_confidenza"
(da 0 a 100) quanto sei sicuro della grandezza. Sotto 85 resta solo "con logo". Se il logo si vede in una
foto, la grandezza la misura il riquadro (sezione GRAFICHE).
""" if asks_sizes else ""
    size_field = ', "logo_confidenza": 0-100' if asks_sizes else ""
    def line(e: Entry) -> str:
        where = "si vede: testo o FOTO" if "foto" in e.sources else "prestazione: testo, MATERIALI, al limite foto"
        return f"- {e.key} ({where}): {e.guidance or e.label}"

    guide = "\n".join(line(e) for e in entries)
    payload = [{"id": str(pid), "testo": text[:3500],
                **({"logo_della_marca": brand_notes[pid]} if print_rule and brand_notes and pid in brand_notes else {})}
               for pid, text in products]
    if print_rule and brand_notes and any(pid in brand_notes for pid, _ in products):
        print_rule += """
LOGO DELLA MARCA: "logo_della_marca" dice, dal web, cosa raffigura il logo della marca del prodotto. NON e'
una prova che il logo sia sul capo (quella e' la foto o il testo). Serve a decidere del_marchio: una figura
uguale a quella del logo della marca (il coccodrillo su un prodotto Lacoste) e' il logo, del_marchio true;
su un prodotto di una marca il cui logo non ha figure, una figura e' un disegno, salvo che la foto mostri
chiaramente un altro logo.
"""
    group_names = ", ".join(sorted(groups or {})) or "dettagli"
    photo_ids = [str(pid) for pid in with_photo]
    photo_rule = f"""
FOTO VERA: dei prodotti con id {", ".join(photo_ids)} ricevi anche le foto, numerate (Foto 1 e' la
principale, le altre mostrano retro e dettagli). Guardale tutte: le caratteristiche
"testo o FOTO" (collo, maniche, chiusura, vestibilita', lunghezza, fantasia, vita, dettagli) puoi
prenderle direttamente dalla foto. Per ogni caratteristica scrivi in "fonte" da dove la prendi:
"testo" (parole del negozio o della riga FOTO) oppure "foto" (la vedi nella foto vera; in "evidence"
scrivi in breve cosa vedi). Dalla foto certainty "alta" solo se si vede con chiarezza.
Le PRESTAZIONI (impermeabile, termico...) prendile dalla foto SOLO se testo e materiali non dicono
niente e la foto le mostra in modo convincente (stivale interamente in gomma, giacca cerata, piumino
imbottito): fonte "foto", certainty "alta" se ne sei sicuro, "media" se e' solo probabile.
FOTO UTILE: per ogni prodotto con foto scrivi "foto_utile": false se NESSUNA foto mostra il prodotto
(solo un dettaglio come una ruota, una suola o una cerniera, la confezione, un altro oggetto); allora
non prendere niente dalle foto e usa solo il testo. Altrimenti "foto_utile": true.
CAPO: per ogni foto in cui si vede il prodotto intero scrivi in "capo" il suo riquadro,
[{{"foto": 1, "riquadro": [ymin, xmin, ymax, xmax]}}] da 0 a 1000: serve a misurare i loghi.
""" if photo_ids else ""
    photo_field = ', "foto_utile": true/false, "capo": [{"foto": 1, "riquadro": [...]}]' if photo_ids else ""
    return f"""Sei un catalogatore di prodotti moda. Per ogni prodotto leggi il testo del negozio
(titolo e descrizione), la riga "{MATERIALS_PREFIX.strip()}" (i materiali dichiarati dal negozio) e la riga
"{PHOTO_PREFIX.strip()}" (quello che si vede nelle foto del prodotto), quando ci sono. Indica TUTTE le
caratteristiche della lista che valgono per l'articolo: collo, maniche, chiusura, vestibilita',
lunghezza, fantasia, dettagli, prestazioni.

Caratteristiche da controllare (usa esattamente questi valori). Tra parentesi dove puo' stare la
prova: "si vede" (girocollo, maniche corte, a righe...) basta la riga FOTO; "prestazione"
(impermeabile, termico...) la prova migliore e' il testo o un MATERIALE che la da' (gomma o PVC ->
impermeabile, Gore-Tex -> impermeabile, piuma o Thinsulate -> termico), anche se la parola non c'e'.
{guide}
{photo_rule}
REGOLA DELLA PROVA: per ogni caratteristica scrivi in "evidence" le parole ESATTE copiate dal
testo (o dalla riga MATERIALI o FOTO) che la dimostrano, e certainty "alta" solo se una persona esperta,
leggendo quelle parole, arriverebbe senza dubbi alla stessa conclusione. Usa i sinonimi: "crew
neck" o "collo tondo" dimostrano girocollo, "smanicato" dimostra senza maniche. Puoi dedurre da un
nome tecnico sicuro (Gore-Tex -> impermeabile, Thinsulate -> termico), mai da stile, stagione o
prezzo. Se non c'e' una prova, non indicare la caratteristica.

CARATTERISTICHE NUOVE: se l'articolo ha una caratteristica utile per cercarlo che NON e' nella
lista e nemmeno un suo sinonimo (es. "spacco laterale", "polsini a costine", "colletto alla
coreana"), mettila in "nuove" con: "nome" (italiano, minuscolo, breve), "sinonimi" (altri modi
di dirla, anche in inglese, sempre della STESSA parte del capo), "gruppo" (uno tra: {group_names}) ed
"evidence" (parole esatte del testo o della riga FOTO). Gruppo "fantasia" solo per il disegno del
TESSUTO stesso (righe, quadri, jacquard...); "lavorazione" per il rilievo del tessuto (a coste,
trapuntato, bouclé...); "decorazioni" per cio' che e' messo SOPRA il tessuto (stampe, ricami, loghi,
toppe, scritte). Lavorazioni e decorazioni possono stare anche su un tessuto a tinta unita. Il nome deve valere per ogni tipo di capo che
puo' averla (es. "con colletto", non "colletto da camicia"). Niente colori, materiali comuni, marche,
taglie, prezzi o categorie.
{print_rule}{size_rule}
Restituisci SOLO JSON: [{{"id": "...", "features": [{{"value": ..., "fonte": "testo", "evidence": ..., "certainty": ...}}],
"nuove": [{{"nome": ..., "sinonimi": [...], "gruppo": ..., "evidence": ...}}]{print_field}{size_field}{photo_field}}}]

{json.dumps(payload, ensure_ascii=False)}"""


def _split_photo(text: str) -> tuple[str, str]:
    """Testo del negozio e riga FOTO (aggiunta da enrich_features_with_gemini)."""
    marker = "\n" + PHOTO_PREFIX
    if marker in text:
        shop, photo = text.split(marker, 1)
        return shop, photo
    return text, ""


def verified_features(answer: Any, text: str, allowed: set[str], photo_allowed: set[str] | None = None,
                      *, photo_seen: bool = False) -> list[str]:
    """Solo valori della lista, con certezza alta e una prova presente nel testo.

    La prova puo' stare nella riga FOTO solo per le voci in ``photo_allowed`` (quelle che si
    vedono in foto: collo, maniche, fantasia...). Le altre (impermeabile...) vogliono il testo
    del negozio. Con ``photo_seen`` (Gemini ha ricevuto la foto vera) le voci di ``photo_allowed``
    con fonte "foto" e certezza alta valgono anche senza parole da ritrovare nel testo.
    """
    return [value for value, _ in verified_with_source(answer, text, allowed, photo_allowed, photo_seen=photo_seen)]


def verified_with_source(answer: Any, text: str, allowed: set[str], photo_allowed: set[str] | None = None,
                         *, photo_seen: bool = False) -> list[tuple[str, str]]:
    """Come verified_features, con la fonte: "testo" (parole ritrovate) o "foto" (foto vera)."""
    if not isinstance(answer, list):
        return []
    shop, photo = _split_photo(text)
    shop_hay = f" {comparable(shop)} "
    photo_hay = f" {comparable(photo)} " if photo else ""
    found: list[tuple[str, str]] = []
    for item in answer:
        if not isinstance(item, Mapping) or item.get("value") not in allowed:
            continue
        value = item["value"]
        evidence = comparable(item.get("evidence"))
        if str(item.get("certainty") or "").strip().lower() not in {"alta", "high"} or not evidence:
            continue
        if any(v == value for v, _ in found):
            continue
        in_shop = f" {evidence} " in shop_hay
        in_photo = bool(photo_hay) and value in (photo_allowed or set()) and f" {evidence} " in photo_hay
        from_photo = photo_seen and str(item.get("fonte") or "").strip().lower() == "foto"
        if in_shop or in_photo:
            found.append((value, "testo"))
        elif from_photo and value in (photo_allowed or set()):
            found.append((value, "foto"))
    return found


def photo_only_performances(answer: Any, allowed: set[str], visible: set[str], already: Iterable[str]) -> list[tuple[str, str]]:
    """Prestazioni (impermeabile, termico...) che Gemini vede SOLO nella foto vera: confidenza
    "buona" se e' sicuro, "media" se e' probabile. Mai per le voci gia' provate dal feed."""
    have = set(already)
    found: list[tuple[str, str]] = []
    for item in answer if isinstance(answer, list) else []:
        if not isinstance(item, Mapping):
            continue
        value = item.get("value")
        if value not in allowed or value in visible or value in have or any(v == value for v, _ in found):
            continue
        if str(item.get("fonte") or "").strip().lower() != "foto" or not comparable(item.get("evidence")):
            continue
        certainty = str(item.get("certainty") or "").strip().lower()
        if certainty in {"alta", "high"}:
            found.append((value, "buona"))
        elif certainty in {"media", "medium"}:
            found.append((value, "media"))
    return found


# ---------------------------------------------------------------------------
# Foto contro negozio: se la foto vera mostra una voce e il negozio ne scrive un'altra dello stesso
# gruppo alternativo (cappuccio / girocollo), Gemini riguarda SOLO la foto in una seconda chiamata.
# Due letture uguali valgono piu' del testo del negozio (che puo' essere sbagliato nel feed).


def photo_conflicts(photo_found: Iterable[str], shop_found: Iterable[str],
                    group_of: Mapping[str, str | None], alternative_groups: Iterable[str]) -> list[tuple[str, str]]:
    """(voce vista in foto, voce del negozio) dello stesso gruppo alternativo, diverse tra loro."""
    alternative = set(alternative_groups)
    shop = list(shop_found)
    conflicts = []
    for seen in photo_found:
        group = group_of.get(seen)
        if not group or group not in alternative or seen in shop:
            continue
        conflicts.extend((seen, said) for said in shop if said != seen and group_of.get(said) == group)
    return conflicts


def conflict_prompt(product_id: int, values: Iterable[Entry]) -> str:
    lines = "\n".join(f"- {e.key}: {e.guidance or e.label}" for e in values)
    return f"""Guarda SOLO la foto del prodotto id {product_id} (non hai il testo del negozio).
Per ognuna di queste caratteristiche di' se l'articolo nella foto ce l'ha ("presente": true o false)
e quanto ne sei sicuro, da 0 a 100 ("confidenza": 85 o piu' solo se si vede con chiarezza; se la foto
non puo' mostrarla, per esempio una parte nascosta o l'interno, sotto 50):
{lines}

Restituisci SOLO JSON: [{{"value": "...", "presente": true, "confidenza": 90}}]"""


# La seconda lettura della foto vince sul negozio solo da questa confidenza in su (come per i colori).
MIN_PHOTO_CHECK_CONFIDENCE = 85


def _sure(item: Mapping[str, Any]) -> bool:
    """Confidenza di Gemini almeno MIN_PHOTO_CHECK_CONFIDENCE (o "alta" nelle risposte vecchie)."""
    value = item.get("confidenza")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value >= MIN_PHOTO_CHECK_CONFIDENCE
    return str(item.get("certainty") or "").strip().lower() in {"alta", "high"}


def conflict_verdict(answer: Any, seen: str, said: str) -> str:
    """"gemini" se la seconda lettura conferma la foto ed esclude la voce del negozio (confidenza
    85 o piu'), "entrambe" se le vede tutte e due, altrimenti "negozio" (sotto 85 vince il negozio)."""
    found: dict[str, tuple[bool, bool]] = {}
    for item in answer if isinstance(answer, list) else []:
        if isinstance(item, Mapping) and item.get("value") in (seen, said):
            found[item["value"]] = (item.get("presente") is True, _sure(item))
    seen_ok, said_state = found.get(seen), found.get(said)
    if not seen_ok or not seen_ok[0] or not seen_ok[1]:
        return "negozio"
    if said_state and said_state[0]:
        return "entrambe"
    return "gemini" if said_state and said_state[1] else "negozio"


# Gruppi che una foto non puo' vedere (prestazioni, stagione): il negozio non si smentisce con la foto.
NOT_VISIBLE_GROUPS = {"prestazioni", "stagione"}


def text_photo_doubts(text_found: Iterable[str], photo_found: Iterable[str], group_of: Mapping[str, str | None],
                      alternative_groups: Iterable[str], photo_allowed: Iterable[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """Il testo del negozio contro i tag della foto (nessuna chiamata).

    Contrasti: la foto mostra una voce di un gruppo alternativo e il testo ne dice un'altra dello
    stesso gruppo (foto girocollo, testo cappuccio), anche se il testo dice tutte e due. Solo se c'e'
    un contrasto (la descrizione puo' essere di un altro capo), anche le altre voci del testo che una
    foto vedrebbe e che questa non mostra (tasche) sono da ricontrollare nella stessa chiamata."""
    alternative = set(alternative_groups)
    text = list(dict.fromkeys(text_found))
    photo = set(photo_found)
    pairs = [(seen, said) for seen in photo if group_of.get(seen) in alternative
             for said in text if said != seen and group_of.get(said) == group_of.get(seen) and said not in photo]
    if not pairs:
        return [], []
    said = {s for _, s in pairs}
    visible = set(photo_allowed)
    doubts = [f for f in text if f not in said and f not in photo and f in visible
              and group_of.get(f) not in NOT_VISIBLE_GROUPS]
    return pairs, doubts


def photo_absent(answer: Any, value: str) -> bool:
    """La lettura della sola foto dice che la voce non c'e', con confidenza 85 o piu'."""
    for item in answer if isinstance(answer, list) else []:
        if isinstance(item, Mapping) and item.get("value") == value:
            return item.get("presente") is False and _sure(item)
    return False


def graphic_voices_denied(conn) -> dict[int, set[str]]:
    """Voci delle grafiche (con stampa, ricamato, con applicazioni, con logo) che vengono dal testo del
    negozio, che Gemini ha controllato con la foto e non ha dato: vanno ricontrollate sulla foto."""
    from trovai_pipeline.catalog_prints import GRAPHIC_FEATURES

    keys = ("con logo", *GRAPHIC_FEATURES)
    out: dict[int, set[str]] = {}
    for product_id, feature in conn.execute(f"""
        SELECT f.product_id, f.feature FROM catalog_product_features AS f
        WHERE f.source = 'testo' AND f.feature IN ({', '.join('?' for _ in keys)})
          AND EXISTS (SELECT 1 FROM catalog_feature_checks AS c WHERE c.product_id = f.product_id AND c.feature = f.feature)
          AND NOT EXISTS (SELECT 1 FROM catalog_product_features AS g
                          WHERE g.product_id = f.product_id AND g.feature = f.feature AND g.source = 'gemini')
    """, keys).fetchall():
        out.setdefault(int(product_id), set()).add(str(feature))
    return out


def check_shop_against_photo(conn, check_generate: Callable[..., str],
                             download: Callable[[str], tuple[bytes, str]]) -> dict[str, int]:
    """Voci del testo del negozio smentite dalla foto, per tutti i prodotti (anche gia' letti).

    Senza chiamate si trovano i contrasti tra testo e tag della foto; solo per quei prodotti una
    seconda lettura della sola foto. Se conferma la foto con certezza alta, la voce del negozio si
    toglie ("due letture di Gemini uguali valgono piu' della descrizione del negozio"). Ogni
    decisione si ricorda finche' non cambiano il testo del negozio o la spiegazione della voce:
    nessuna chiamata ripetuta."""
    from trovai_pipeline.catalog_facets import download_photo, product_photos

    stats = {"contrasti_testo_foto": 0, "voci_del_negozio_tolte": 0, "controlli_sulla_foto": 0}
    if not conn.execute("SELECT to_regclass(current_schema() || '.offer_visual_enrichments') IS NOT NULL").fetchone()[0]:
        return stats  # nessuna foto letta: niente da confrontare
    entries = load_entries(conn)
    by_key = {e.key: e for e in entries}
    group_of = dict(conn.execute("SELECT key, gruppo FROM feature_vocabulary").fetchall())
    alternative_groups = [r[0] for r in conn.execute("SELECT gruppo FROM feature_groups WHERE alternative").fetchall()]
    photo_allowed = [e.key for e in entries if "foto" in e.sources]
    texts = _product_texts(conn)
    photo_found: dict[int, list[str]] = {}
    for product_id, tags in _photo_rows(conn):
        photo_found.setdefault(product_id, []).extend(photo_features(tags, entries))
    decided = {(int(pid), feature): sha for pid, feature, sha in conn.execute(
        "SELECT product_id, feature, text_sha256 FROM catalog_feature_photo_checks").fetchall()}
    photos = product_photos(conn)
    denied = graphic_voices_denied(conn)
    for product_id, text in sorted(texts.items()):
        if product_id not in photo_found or product_id not in photos:
            continue
        sha = text_sha(text)
        pairs, doubts = text_photo_doubts(text_features(text, entries), photo_found[product_id], group_of,
                                          alternative_groups, photo_allowed)
        # Stampa, ricamo, toppe o logo scritti dal negozio che Gemini, guardando la foto, non ha dato.
        to_check = [said for _, said in pairs] + doubts + sorted(denied.get(product_id, ()))

        def decision_sha(feature: str, text: str = text) -> str:
            # La decisione vale finche' non cambiano il testo del negozio e la spiegazione della voce.
            return text_sha(f"{text}\n{guidance_sha(by_key[feature])}") if feature in by_key else text_sha(text)

        to_check = [f for f in dict.fromkeys(to_check) if decided.get((product_id, f)) != decision_sha(f)]
        if not to_check:
            continue
        stats["contrasti_testo_foto"] += len(pairs)
        seen = [s for s, said in pairs if said in to_check]
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        try:
            data, mime, _ = download_photo(photos[product_id][0], download)
            values = [by_key[k] for k in dict.fromkeys(seen + to_check) if k in by_key]
            answer = json.loads(check_generate(conflict_prompt(product_id, values), [(product_id, data, mime)]))
        except Exception as exc:  # senza seconda lettura resta il negozio; si riprova la prossima volta
            print(f"Controllo sulla foto non riuscito per il prodotto {product_id}: {str(exc)[:120]}")
            continue
        stats["controlli_sulla_foto"] += 1
        for feature in to_check:
            rival = next((s for s, said in pairs if said == feature), None)
            verdict = conflict_verdict(answer, rival, feature) if rival else (
                "gemini" if photo_absent(answer, feature) else "negozio")
            if verdict == "gemini":
                stats["voci_del_negozio_tolte"] += 1
                conn.execute("""
                    INSERT INTO catalog_feature_overrides (product_id, feature, replaced_by, text_sha256)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT (product_id, feature) DO UPDATE SET replaced_by = excluded.replaced_by,
                        text_sha256 = excluded.text_sha256, decided_at = CURRENT_TIMESTAMP
                """, (product_id, feature, rival or "foto", sha))
                conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND feature = ?",
                             (product_id, feature))
            conn.execute("""
                INSERT INTO catalog_feature_photo_checks (product_id, feature, text_sha256, verdict)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (product_id, feature) DO UPDATE SET text_sha256 = excluded.text_sha256,
                    verdict = excluded.verdict, checked_at = CURRENT_TIMESTAMP
            """, (product_id, feature, decision_sha(feature), verdict))
        conn.commit()
    return stats


# ---------------------------------------------------------------------------
# Caratteristiche nuove proposte da Gemini: entrano da sole nella lista quando Gemini le
# trova su almeno PROMOTE_MIN_PRODUCTS prodotti diversi (si possono poi correggere a mano).

PROMOTE_MIN_PRODUCTS = 3
_BANNED_PROPOSAL_WORDS = {"colore", "nero", "bianco", "rosso", "blu", "verde", "taglia", "marca", "prezzo", "logo"}


def proposed_features(answer: Any, text: str, groups: Iterable[str]) -> list[dict[str, Any]]:
    """Proposte valide: nome breve, gruppo esistente (altrimenti "dettagli") e prova nel testo."""
    if not isinstance(answer, list):
        return []
    hay = f" {comparable(text)} "
    known_groups = set(groups)
    found: list[dict[str, Any]] = []
    for item in answer:
        if not isinstance(item, Mapping):
            continue
        name = comparable(item.get("nome"))
        evidence = comparable(item.get("evidence"))
        if not name or len(name) > 40 or len(name.split()) > 4 or not evidence or f" {evidence} " not in hay:
            continue
        if set(name.split()) & _BANNED_PROPOSAL_WORDS:
            continue
        synonyms = []
        for value in item.get("sinonimi") or []:
            clean = comparable(value)
            # Un sinonimo di un'altra parte del capo non e' un sinonimo ("polsini a costine").
            if clean and clean != name and len(clean) <= 40 and clean not in synonyms and same_part(name, clean):
                synonyms.append(clean)
        group = comparable(item.get("gruppo")).replace(" ", "")
        found.append({"name": name, "synonyms": synonyms[:8],
                      "gruppo": group if group in known_groups else "dettagli"})
        if any(p["name"] == name for p in found[:-1]):
            found.pop()
    return found


_LEADING_WORDS = ("con ", "a ", "in ", "da ", "di ", "with ")


def bare(term: str) -> str:
    """Termine senza preposizioni iniziali: "con cappuccio" e "cappuccio" sono la stessa voce."""
    clean = comparable(str(term).replace("*", ""))
    changed = True
    while changed:
        changed = False
        for word in _LEADING_WORDS:
            if clean.startswith(word) and len(clean) > len(word):
                clean, changed = clean[len(word):], True
    return clean


def known_terms(conn) -> dict[str, set[str]]:
    """Nomi e sinonimi gia' nella lista (senza preposizioni iniziali) -> voci che li usano."""
    index: dict[str, set[str]] = {}
    for row in conn.execute("SELECT key, label, query_terms, text_terms, photo_terms FROM feature_vocabulary").fetchall():
        for value in [row[0], row[1], *(row[2] or []), *(row[3] or []), *(row[4] or [])]:
            clean = bare(value)
            if clean:
                index.setdefault(clean, set()).add(row[0])
    return index


def known_voice(name: str, synonyms: Iterable[str], index: Mapping[str, set[str]]) -> str | None:
    """La voce della lista che la proposta ripete, se c'e'.

    Doppione se il nome e' gia' un termine della lista ("con cappuccio" = cappuccio), oppure se un
    suo sinonimo lo e' E riguarda la stessa parte del capo: "polsini a costine" (sinonimo "costine")
    NON ripete "tessuto a coste", che riguarda tutto il tessuto."""
    if bare(name) in index:
        return sorted(index[bare(name)])[0]
    for synonym in synonyms:
        for key in sorted(index.get(bare(synonym), ())):
            if same_part(key, name) and same_part(name, key):
                return key
    return None


def _is_known(name: str, synonyms: Iterable[str], terms: Mapping[str, set[str]]) -> bool:
    return known_voice(name, synonyms, terms) is not None


def merge_proposals(rows: Iterable[tuple[int, str, list[str], str]]) -> list[dict[str, Any]]:
    """Unisce le proposte che sono la stessa cosa (un nome e' sinonimo dell'altro).

    ``rows``: (prodotto, nome, sinonimi, gruppo). Restituisce un gruppo per caratteristica con
    il nome piu' usato, tutti i sinonimi, il gruppo piu' usato e i prodotti.
    """
    rows = list(rows)
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for _, name, synonyms, _ in rows:
        for synonym in synonyms or []:
            if same_part(name, synonym):  # mai unire parti diverse del capo
                parent[find(synonym)] = find(name)
        find(name)
    clusters: dict[str, dict[str, Any]] = {}
    for product_id, name, synonyms, group in rows:
        cluster = clusters.setdefault(find(name), {"names": {}, "synonyms": set(), "groups": {}, "products": set()})
        cluster["names"][name] = cluster["names"].get(name, 0) + 1
        cluster["synonyms"].update(synonyms or [])
        cluster["groups"][group] = cluster["groups"].get(group, 0) + 1
        cluster["products"].add(int(product_id))
    merged = []
    for cluster in clusters.values():
        name = sorted(cluster["names"].items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[0][0]
        group = sorted(cluster["groups"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        synonyms = sorted(t for t in (set(cluster["names"]) | cluster["synonyms"]) - {name} if same_part(name, t))
        merged.append({"name": name, "synonyms": synonyms, "gruppo": group, "products": sorted(cluster["products"])})
    return sorted(merged, key=lambda m: (-len(m["products"]), m["name"]))


def promote_proposals(conn, *, min_products: int = PROMOTE_MIN_PRODUCTS) -> list[str]:
    """Le proposte viste su almeno ``min_products`` prodotti entrano nella lista (origine
    'gemini') e quei prodotti ricevono la caratteristica. Restituisce i nomi aggiunti."""
    rows = conn.execute("SELECT product_id, term, synonyms, gruppo FROM feature_proposals").fetchall()
    terms = known_terms(conn)
    added = []
    for proposal in merge_proposals((int(r[0]), r[1], list(r[2] or []), r[3]) for r in rows):
        if len(proposal["products"]) < min_products or _is_known(proposal["name"], proposal["synonyms"], terms):
            continue
        words = [proposal["name"], *proposal["synonyms"]]
        conn.execute("""
            INSERT INTO feature_vocabulary (key, kind, label, sources, query_terms, text_terms, photo_terms,
                                            guidance, gruppo, origin)
            VALUES (?, 'caratteristica', ?, CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]),
                    CAST(? AS TEXT[]), ?, ?, 'gemini')
            ON CONFLICT (key) DO NOTHING
        """, (proposal["name"], proposal["name"], ["testo", "foto"], words, words, words,
              f"{proposal['name']} (anche detto: {', '.join(proposal['synonyms'])})" if proposal["synonyms"]
              else proposal["name"], proposal["gruppo"]))
        conn.executemany("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, ?, 'gemini')"
                         " ON CONFLICT DO NOTHING", [(pid, proposal["name"]) for pid in proposal["products"]])
        for word in words:
            terms.setdefault(bare(word), set()).add(proposal["name"])
        added.append(proposal["name"])
    return added


def mark_gemini_voices_checked(conn) -> int:
    """Le voci entrate dalle proposte di Gemini non fanno rileggere il catalogo.

    Gemini ha gia' letto ogni prodotto con la richiesta di proporre caratteristiche nuove: chi
    ha la voce l'ha proposta (e la riceve alla promozione), gli altri no. Per i prodotti gia'
    letti la voce si segna come controllata sulla stessa lettura (stessa impronta del testo):
    nessuna chiamata in piu'. Testo e foto la trovano comunque con le regole (termini e tag).
    I prodotti nuovi o cambiati si leggono come sempre, voce compresa. Restituisce le righe
    segnate."""
    before = conn.execute("SELECT COUNT(*) FROM catalog_feature_checks").fetchone()[0]
    conn.execute("""
        INSERT INTO catalog_feature_checks (product_id, feature, text_sha256)
        SELECT read.product_id, vocabulary.key, read.text_sha256
        FROM (SELECT DISTINCT product_id, text_sha256 FROM catalog_feature_checks) AS read
        CROSS JOIN feature_vocabulary AS vocabulary
        WHERE vocabulary.origin = 'gemini' AND vocabulary.kind = 'caratteristica'
        ON CONFLICT (product_id, feature) DO NOTHING
    """)
    return conn.execute("SELECT COUNT(*) FROM catalog_feature_checks").fetchone()[0] - before


@dataclass
class GeminiFeatureStats:
    prodotti_controllati: int = 0
    voci_controllate: int = 0
    caratteristiche_trovate: int = 0
    blocchi_falliti: int = 0
    gia_controllati: int = 0
    proposte_nuove: int = 0
    voci_aggiunte: int = 0
    foto_inviate: int = 0
    foto_non_scaricate: int = 0
    foto_ridotte: int = 0
    foto_in_miniatura: int = 0
    prestazioni_solo_dalla_foto: int = 0
    voci_in_contrasto_tolte: int = 0
    contrasti_col_negozio: int = 0
    vince_gemini: int = 0
    vince_negozio: int = 0
    voci_di_gemini_senza_rilettura: int = 0
    stampe_salvate: int = 0
    foto_non_utili: int = 0
    grandezze_logo_misurate: int = 0
    tag_foto_smentiti: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


SURE_LOGO_SIZE = 85


def _sure_size(confidence: Any) -> bool:
    return isinstance(confidence, (int, float)) and not isinstance(confidence, bool) and confidence >= SURE_LOGO_SIZE


def sure_logo_sizes(found: Iterable[str], confidence: Any) -> list[str]:
    """Grandezza del logo detta con sicurezza sotto 85 (o non detta): resta solo "con logo"."""
    from trovai_pipeline.logo_sizes import LOGO, SIZES

    values = list(found)
    if _sure_size(confidence) or not any(v in SIZES for v in values):
        return values
    kept = [v for v in values if v not in SIZES]
    return kept if LOGO in kept else [*kept, LOGO]


# Voce di Gemini tenuta solo per il testo del negozio: nella foto non si vede.
FROM_TEXT = "dal testo"


def unseen_graphic_voices(found: Iterable[str], graphics: Mapping[str, Any]) -> set[str]:
    """Stampa, ricamo, toppe o logo che Gemini da' ma che nelle grafiche descritte non c'e' (tenuti
    solo perche' li scrive il negozio)."""
    from trovai_pipeline.catalog_prints import TECHNIQUE_FEATURES
    from trovai_pipeline.logo_sizes import LOGO

    seen = {TECHNIQUE_FEATURES[t] for t in (graphics.get("tecniche") or set()) | (graphics.get("tecniche_logo") or set())
            if t in TECHNIQUE_FEATURES}
    if graphics.get("loghi"):
        seen.add(LOGO)
    return {v for v in found if v in (LOGO, *TECHNIQUE_FEATURES.values()) and v not in seen}


def graphic_voices(found: Iterable[str], graphics: Mapping[str, Any], allowed: Iterable[str], neutral: bool,
                   size_confidence: Any = None, *, photo: bool = False,
                   said_in_text: Iterable[str] = ()) -> list[str]:
    """Voci del capo decise dalle grafiche (save_prints).

    - "con stampa" se resta almeno una grafica stampata che non e' il logo (con grafiche descritte;
      senza, vale quello che ha detto Gemini);
    - "ricamato" / "con applicazioni" si aggiungono con una grafica ricamata / applicata, anche il logo
      (non si tolgono: borchie e paillettes non sono grafiche);
    - una grafica che e' solo il logo da' "con logo" e, se il tipo di articolo la prevede e Gemini e'
      sicuro, la sua grandezza;
    - con la foto vera (photo): "con logo" e la grandezza dette guardando la foto restano solo se Gemini
      descrive un logo in vista, e "con stampa" solo se descrive una grafica (quelle provate dal testo
      del negozio, said_in_text, restano sempre); una
      grandezza del prodotto diversa da quella scritta sul logo non e' sicura: resta solo "con logo"."""
    from trovai_pipeline.catalog_prints import TECHNIQUE_FEATURES
    from trovai_pipeline.logo_sizes import LOGO, SIZES

    allowed = set(allowed)
    values = list(found)

    def add(value: str) -> None:
        if value not in values:
            values.append(value)

    described = bool(graphics.get("salvate") or graphics.get("loghi") or graphics.get("tecniche_logo"))
    if (graphics.get("interni") or graphics.get("etichette")) and not graphics.get("loghi") and LOGO in allowed:
        # Gemini ha descritto solo loghi interni (soletta) o etichette: nessun logo in vista.
        values = [v for v in values if v != LOGO and (v not in SIZES or v not in allowed)]
    own = set(graphics.get("tecniche") or ())
    every = own | set(graphics.get("tecniche_logo") or ())
    printed = TECHNIQUE_FEATURES["stampata"]
    text = set(said_in_text)
    if photo and not described and printed in allowed and printed not in text:
        # "Con stampa" detto guardando la foto ma nessuna stampa descritta: non si vede, non si da'.
        values = [v for v in values if v != printed]
    if described and printed in allowed:
        if "stampata" in own:
            add(printed)
        elif "?" not in own:  # una grafica senza tecnica detta: resta quello che ha detto Gemini
            values = [v for v in values if v != printed]
    for technique in ("ricamata", "applicata"):
        if technique in every and TECHNIQUE_FEATURES[technique] in allowed:
            add(TECHNIQUE_FEATURES[technique])
    # Grafiche lavorate nella maglia (jacquard) o impresse (in rilievo) e nessun ricamo: il capo non e'
    # "ricamato".
    embroidered = TECHNIQUE_FEATURES["ricamata"]
    if every & {"tessuta", "impressa"} and "ricamata" not in every and embroidered in allowed:
        values = [v for v in values if v != embroidered]
    logos = list(graphics.get("loghi") or [])
    measured = [s for s in graphics.get("loghi_misurati") or [] if s in SIZES]
    if text & set(SIZES):
        text.add(LOGO)  # una grandezza scritta dal negozio dice anche che il logo c'e'
    if photo and not logos and LOGO in allowed:
        # Logo detto guardando la foto ma nessun logo descritto in vista: non si vede, non si da'.
        values = [v for v in values if v in text or (v != LOGO and v not in SIZES)]
    if logos and allowed & {LOGO, *SIZES}:
        add(LOGO)
    if measured and allowed & {LOGO, *SIZES}:
        # Grandezza misurata (logo rispetto al capo nella stessa foto): vale lei, non quella detta a occhio.
        add(LOGO)
        values = [v for v in values if v not in SIZES or v not in allowed]
        if not neutral:
            for size in measured:
                if size in allowed:
                    add(size)
    elif logos and allowed & {LOGO, *SIZES} and not neutral and _sure_size(size_confidence):
        on_logos = {s for s in logos if s in SIZES}
        said = {v for v in values if v in SIZES and v not in text}
        if said and on_logos and not said <= on_logos:
            # Gemini dice una grandezza per il prodotto e un'altra sul logo: non e' sicuro.
            values = [v for v in values if v not in said]
        else:
            for size in logos:
                if size in SIZES and size in allowed:
                    add(size)
    return values


def enrich_features_with_gemini(conn, generate: Callable[..., str], *, limit: int = 0,
                                batch_size: int = FEATURE_BATCH_SIZE,
                                download: Callable[[str], tuple[bytes, str]] | None = None,
                                check_generate: Callable[..., str] | None = None) -> GeminiFeatureStats:
    """Chiede a Gemini solo le voci "testo" non ancora controllate sul testo attuale.

    ``generate(prompt[, images])`` restituisce il JSON di Gemini. Con ``download`` Gemini riceve
    anche la foto vera di ogni prodotto; con ``check_generate`` (stessa forma) i contrasti tra foto
    e negozio si ricontrollano con una seconda lettura della sola foto, altrimenti vince il negozio.
    Si salva blocco per blocco: un errore a meta' non fa perdere (e ripagare) il lavoro gia' fatto.
    """
    from trovai_pipeline.catalog_facets import _batches, product_photos

    stats = GeminiFeatureStats()
    entries = [e for e in load_entries(conn) if e.kind == "caratteristica" and "testo" in e.sources]
    if not entries:
        return stats
    # Voci promosse dalle proposte: nessuna rilettura dei prodotti gia' letti.
    stats.voci_di_gemini_senza_rilettura = mark_gemini_voices_checked(conn)
    checks: dict[int, dict[str, str]] = {}
    # Spiegazione con cui la voce e' stata letta: se oggi e' diversa, la voce si rilegge (solo lei).
    read_with: dict[tuple[int, str], str | None] = {}
    for product_id, feature, sha, guidance in conn.execute(
            "SELECT product_id, feature, text_sha256, guidance_sha256 FROM catalog_feature_checks").fetchall():
        checks.setdefault(int(product_id), {})[feature] = sha
        read_with[(int(product_id), feature)] = guidance
    photo_allowed = {e.key for e in entries if "foto" in e.sources}
    by_key = {e.key: e for e in entries}
    groups = {r[0]: r[1] for r in conn.execute("SELECT gruppo, label FROM feature_groups").fetchall()}
    alternative_groups = [r[0] for r in conn.execute("SELECT gruppo FROM feature_groups WHERE alternative").fetchall()]
    group_of = dict(conn.execute("SELECT key, gruppo FROM feature_vocabulary").fetchall())
    all_entries = load_entries(conn)
    photos = _photo_texts(conn)
    known = known_terms(conn)
    has_photos = conn.execute(
        "SELECT to_regclass(current_schema() || '.offer_visual_enrichments') IS NOT NULL").fetchone()[0]
    real_photos = product_photos(conn) if download is not None and has_photos else {}
    shop_texts = _product_texts(conn)
    materials = _product_materials(conn)
    from trovai_pipeline.catalog_prints import (
        GRAPHIC_FEATURES,
        LOGO_FEATURES,
        garment_boxes,
        pixel_garment_box,
        has_graphic_voice,
        load_tree,
        save_prints,
        subject_index,
    )

    brands: dict[int, Any] = {}
    pairs_of: set[int] = set()  # scarpe: la foto mostra un paio
    for pid, brand, kind in conn.execute("SELECT id, brand, product_type FROM catalog_products").fetchall():
        brands[int(pid)] = brand
        if comparable(kind) == "scarpe":
            pairs_of.add(int(pid))

    print_tree = load_tree(conn)
    print_index = subject_index(print_tree)
    # Cosa raffigura il logo di ogni marca (dal web, brand_symbols): aiuta a decidere del_marchio.
    from trovai_pipeline.brand_symbols import brand_key, brand_symbol_notes

    by_brand = brand_symbol_notes(conn)
    brand_notes = {pid: by_brand[brand_key(b)] for pid, b in brands.items() if brand_key(b) in by_brand}
    from trovai_pipeline.logo_sizes import SIZES, neutral_products

    neutral = neutral_products(conn)  # qui la grandezza del logo non si chiede
    graphic_keys = set(GRAPHIC_FEATURES) | set(LOGO_FEATURES)
    overridden = {(int(pid), feature): sha for pid, feature, sha in conn.execute(
        "SELECT product_id, feature, text_sha256 FROM catalog_feature_overrides").fetchall()}
    from trovai_pipeline.pipeline_state import step_state

    # Stato per prodotto (fatto / fallito / da rivedere): i "da rivedere" si saltano, con
    # --solo-falliti si trattano solo i falliti.
    state = step_state(conn, "caratteristiche")
    todo: list[tuple[int, str, str, list[Entry]]] = []
    for product_id, shop_text in sorted(shop_texts.items()):
        if not state.selects(product_id):
            continue
        # Gemini legge anche i materiali dichiarati e quello che si vede nelle foto: se cambiano,
        # si rilegge. I materiali sono dati del negozio (prova come il testo).
        text = shop_text + (f"\n{MATERIALS_PREFIX}{materials[product_id]}" if materials.get(product_id) else "")
        text += f"\n{PHOTO_PREFIX}{photos[product_id]}" if photos.get(product_id) else ""
        # Con la foto vera, anche la foto (la sua impronta) fa parte di cio' che Gemini legge.
        sha = text_sha(text + (f"\nFOTO VERA: {real_photos[product_id][1]}" if product_id in real_photos else "")
                       + (f"\nLOGO DELLA MARCA: {brand_notes[product_id]}" if product_id in brand_notes else ""))
        done = checks.get(product_id, {})
        if any(old != sha for old in done.values()):
            # Il negozio ha cambiato il testo: le letture precedenti non valgono piu'.
            conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND source = 'gemini'", (product_id,))
            conn.execute("DELETE FROM catalog_feature_checks WHERE product_id = ?", (product_id,))
            done = {}
        needed = [e for e in entries if (e.key not in done
                  or read_with.get((product_id, e.key)) not in (None, guidance_sha(e)))
                  and not (product_id in neutral and e.key in SIZES)]
        if any(e.key in graphic_keys for e in needed):
            # Stampa, ricamo, toppe, logo e grandezze si decidono insieme dalle grafiche: se se ne
            # rilegge una si rileggono tutte, cosi' nessuna resta com'era in una lettura vecchia.
            have = {e.key for e in needed}
            needed += [e for e in entries if e.key in graphic_keys and e.key not in have
                       and not (product_id in neutral and e.key in SIZES)]
        if not needed or not comparable(text):
            stats.gia_controllati += 1
            state.done([product_id])
            continue
        todo.append((product_id, text, sha, needed))
    if limit > 0:
        todo = todo[:limit]
    conn.commit()
    failed_in_a_row = 0
    for start, batch, images, missing in _batches(todo, batch_size, real_photos, download, stats):
        asked = {e.key: e for item in batch for e in item[3]}
        with_photo = [pid for pid, _, _ in images]
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        try:
            prompt = feature_prompt([(pid, text) for pid, text, _, _ in batch], list(asked.values()), groups, with_photo,
                                    print_tree, brand_notes)
            reply = json.loads(generate(prompt, images) if images else generate(prompt))
        except Exception as exc:  # errore registrato e conteggiato: i prodotti verranno ripresi
            stats.blocchi_falliti += 1
            failed_in_a_row += 1
            state.failed([item[0] for item in batch], exc)
            from trovai_pipeline.gemini import is_temporary_error

            if is_temporary_error(exc):  # Gemini occupato o internet assente: non e' un errore del catalogo
                print(f"SALTO per ora i prodotti {start + 1}-{start + len(batch)} (Gemini occupato o internet "
                      "assente): li riprendo alla fine.")
            else:
                print(f"ERRORE Gemini caratteristiche {start + 1}-{start + len(batch)}: {type(exc).__name__}: "
                      f"{str(exc)[:200]}")
            conn.commit()  # lo stato dei falliti resta salvato anche se ci si ferma qui
            if failed_in_a_row >= MAX_FAILED_BATCHES_IN_A_ROW:
                raise RuntimeError("Gemini o internet non rispondono da alcuni minuti: caratteristiche interrotte, "
                                   "il lavoro fatto e' salvato.") from exc
            continue
        failed_in_a_row = 0
        items = {str(item.get("id")): item for item in reply if isinstance(item, Mapping)} \
            if isinstance(reply, list) else {}
        image_of: dict[int, list[tuple[int, bytes, str]]] = {}
        for pid, data, mime in images:
            image_of.setdefault(pid, []).append((pid, data, mime))
        for product_id, text, sha, needed in batch:
            if str(product_id) not in items:
                state.failed([product_id], "nessuna risposta per questo prodotto")
                continue  # senza risposta: verra' ripreso
            allowed = {e.key for e in needed}
            answer = items[str(product_id)]
            # Foto che non mostra il prodotto (solo una ruota, una suola): si usa solo il testo.
            photo_ok = product_id in image_of and answer.get("foto_utile") is not False
            photo_review = (answer.get("foto_utile") is not False) if product_id in image_of else None
            sourced = verified_with_source(answer.get("features"), text, allowed, photo_allowed, photo_seen=photo_ok)
            found = sure_logo_sizes([value for value, _ in sourced], answer.get("logo_confidenza"))
            said_in_text = {value for value, source in sourced if source == "testo"}
            # Prestazioni viste solo nella foto vera: entrano con confidenza buona o media.
            probable = photo_only_performances(answer.get("features"), allowed, photo_allowed, found) \
                if photo_ok else []
            shop_text = shop_texts[product_id]
            conflicts = photo_conflicts([v for v, source in sourced if source == "foto"],
                                        text_features(shop_text, all_entries), group_of, alternative_groups)
            overrides: list[tuple[str, str]] = []  # (voce del negozio smentita, voce vista nella foto)
            for seen, said in conflicts:
                stats.contrasti_col_negozio += 1
                verdict = "negozio"
                if check_generate is not None and photo_ok:
                    conn.commit()  # nessuna transazione aperta durante la seconda chiamata
                    try:
                        values = [by_key.get(seen), by_key.get(said)]
                        reply_check = json.loads(check_generate(conflict_prompt(product_id, [v for v in values if v]),
                                                                image_of[product_id]))
                        verdict = conflict_verdict(reply_check, seen, said)
                    except Exception as exc:  # senza seconda lettura vince il negozio
                        print(f"Seconda lettura non riuscita per il prodotto {product_id}: {str(exc)[:120]}")
                if verdict == "gemini":
                    stats.vince_gemini += 1
                    found = [f for f in found if f != said]
                    overrides.append((said, seen))
                elif verdict == "negozio":
                    stats.vince_negozio += 1
                    found = [f for f in found if f != seen]
            # Voci del negozio gia' smentite dalla foto (stesso testo): Gemini non le rimette.
            found = [f for f in found if overridden.get((product_id, f)) != text_sha(shop_text)]
            # Proposte che ripetono una voce della lista ("con cappuccio"): non si salvano.
            proposals = [p for p in proposed_features(items[str(product_id)].get("nuove"), text, groups)
                         if not _is_known(p["name"], p["synonyms"], known)]
            printed_reply = answer.get("stampe")
            size_confidence = answer.get("logo_confidenza")
            garments = garment_boxes(answer.get("capo")) if photo_ok else {}
            if photo_ok:
                # Gemini non ha dato il riquadro del capo in una foto: se e' il prodotto su sfondo
                # uniforme si trova nei pixel (con un modello vale solo quello di Gemini, che sa cos'e' il capo).
                for number, (_, data, _) in enumerate(image_of.get(product_id, []), start=1):
                    if number not in garments and (pixel_box := pixel_garment_box(data)):
                        garments[number] = pixel_box

            def write(product_id=product_id, sha=sha, allowed=allowed, found=found, probable=probable,
                      overrides=overrides, proposals=proposals, printed_reply=printed_reply,
                      shop_text=shop_text, photo_review=photo_review, size_confidence=size_confidence,
                      photo_ok=photo_ok, garments=garments, said_in_text=said_in_text) -> tuple[int, int]:
                """Solo scritture: se la connessione cade a meta' si rifanno da capo (write_with_reconnect)."""
                if photo_review is not None:
                    conn.execute("""
                        INSERT INTO catalog_photo_reviews (product_id, utile) VALUES (?, ?)
                        ON CONFLICT (product_id) DO UPDATE SET utile = excluded.utile, reviewed_at = CURRENT_TIMESTAMP
                    """, (product_id, photo_review))
                    if not photo_review:  # i tag di quella foto non valgono piu'
                        conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND source = 'foto'",
                                     (product_id,))
                for said, seen in overrides:
                    conn.execute("""
                        INSERT INTO catalog_feature_overrides (product_id, feature, replaced_by, text_sha256)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT (product_id, feature) DO UPDATE SET replaced_by = excluded.replaced_by,
                            text_sha256 = excluded.text_sha256, decided_at = CURRENT_TIMESTAMP
                    """, (product_id, said, seen, text_sha(shop_text)))
                    conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND feature = ?",
                                 (product_id, said))
                conn.execute("DELETE FROM feature_proposals WHERE product_id = ?", (product_id,))
                conn.executemany("INSERT INTO feature_proposals (product_id, term, synonyms, gruppo) "
                                 "VALUES (?, ?, CAST(? AS TEXT[]), ?) ON CONFLICT DO NOTHING",
                                 [(product_id, p["name"], p["synonyms"], p["gruppo"]) for p in proposals])
                # Le voci chieste adesso valgono come le dice questa lettura (una voce riletta perche'
                # la sua spiegazione e' cambiata puo' sparire).
                conn.executemany("DELETE FROM catalog_product_features WHERE product_id = ? AND feature = ? "
                                 "AND source = 'gemini'", [(product_id, key) for key in allowed])
                saved_prints = 0
                if allowed & set(GRAPHIC_FEATURES + LOGO_FEATURES):
                    # Grafiche lette insieme alle voci di stampa, ricamo, toppe e logo: si tengono solo se
                    # il prodotto ne ha una; poi decidono loro stampa, ricamo, toppe e logo.
                    printed = printed_reply if has_graphic_voice(conn, product_id, found) else []
                    graphics = save_prints(conn, product_id, printed, print_tree, print_index, brands.get(product_id),
                                           photo=photo_ok, garments=garments, pair=product_id in pairs_of,
                                           photos=len(image_of.get(product_id, [])) or None)
                    saved_prints = graphics["salvate"]
                    found = graphic_voices(found, graphics, allowed, product_id in neutral, size_confidence,
                                           photo=photo_ok, said_in_text=said_in_text)
                    unseen = unseen_graphic_voices(found, graphics) if photo_ok else set()
                else:
                    unseen = set()
                # Grafica tenuta solo perche' la scrive il negozio (nella foto non si vede): "dal testo",
                # sul sito esce dopo le grafiche che si vedono.
                conn.executemany("INSERT INTO catalog_product_features (product_id, feature, source, confidence) "
                                 "VALUES (?, ?, 'gemini', ?) ON CONFLICT (product_id, feature, source) "
                                 "DO UPDATE SET confidence = excluded.confidence",
                                 [(product_id, f, FROM_TEXT if f in unseen else "alta") for f in found])
                conn.executemany("INSERT INTO catalog_product_features (product_id, feature, source, confidence) "
                                 "VALUES (?, ?, 'gemini', ?) ON CONFLICT DO NOTHING",
                                 [(product_id, value, confidence) for value, confidence in probable])
                if product_id not in missing:  # foto non scaricata: si rilegge al prossimo passaggio
                    conn.executemany("""
                        INSERT INTO catalog_feature_checks (product_id, feature, text_sha256, guidance_sha256)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT (product_id, feature) DO UPDATE SET text_sha256 = excluded.text_sha256,
                            guidance_sha256 = excluded.guidance_sha256, checked_at = CURRENT_TIMESTAMP
                    """, [(product_id, key, sha, guidance_sha(asked[key])) for key in allowed])
                return saved_prints, len(found)

            saved, found_count = write_with_reconnect(conn, write)
            stats.stampe_salvate += saved
            stats.foto_non_utili += int(photo_review is False)
            stats.proposte_nuove += len(proposals)
            stats.caratteristiche_trovate += found_count
            stats.prestazioni_solo_dalla_foto += len(probable)
            if product_id in missing:
                continue
            stats.prodotti_controllati += 1
            stats.voci_controllate += len(allowed)
            state.done([product_id])
    stats.voci_aggiunte = len(promote_proposals(conn))
    stats.voci_di_gemini_senza_rilettura += mark_gemini_voices_checked(conn)
    stats.voci_in_contrasto_tolte = resolve_exclusive_features(conn)
    stats.grandezze_logo_misurate = apply_measured_logo_sizes(conn)
    stats.tag_foto_smentiti = drop_denied_photo_voices(conn)
    # Triage (passo 2.2): quali prodotti hanno grafiche da mandare all'analisi profonda.
    from trovai_pipeline.deep_analysis import decide_deep_analysis

    decide_deep_analysis(conn)
    conn.commit()
    return stats


def gemini_generate(api_key: str, model: str) -> Callable[[str], str]:
    """Chiamata a Gemini con risposta JSON a schema fisso e nuovi tentativi sugli errori temporanei."""
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client
    from trovai_pipeline.catalog_prints import RENDERINGS, TEXT_SIGNALS

    client = ai_client("caratteristiche", api_key)
    schema = types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["id"], properties={
            "id": types.Schema(type=types.Type.STRING),
            "features": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.OBJECT, properties={
                "value": types.Schema(type=types.Type.STRING),
                "fonte": types.Schema(type=types.Type.STRING, enum=["testo", "foto"]),
                "evidence": types.Schema(type=types.Type.STRING),
                "certainty": types.Schema(type=types.Type.STRING, enum=["alta", "media", "bassa"]),
            })),
            "nuove": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.OBJECT, properties={
                "nome": types.Schema(type=types.Type.STRING),
                "sinonimi": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
                "gruppo": types.Schema(type=types.Type.STRING),
                "evidence": types.Schema(type=types.Type.STRING),
            })),
            # Foto vera che non mostra il prodotto: non si usa. Sicurezza sulla grandezza del logo.
            "foto_utile": types.Schema(type=types.Type.BOOLEAN),
            "capo": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                type=types.Type.OBJECT, required=["foto", "riquadro"], properties={
                "foto": types.Schema(type=types.Type.INTEGER),
                "riquadro": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER)),
            })),
            "logo_confidenza": types.Schema(type=types.Type.INTEGER),
            # Grafiche (stampe, ricami, toppe, loghi): cosa raffigurano, per cercarle per soggetto.
            "stampe": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.OBJECT, required=[
                "tecnica", "del_marchio", "etichetta", "posizione", "grandezza", "descrizione", "colori", "foto", "riquadro", "soggetti",
            ], properties={
                "tecnica": types.Schema(type=types.Type.STRING,
                                        enum=["stampata", "ricamata", "applicata", "tessuta", "impressa"]),
                "colori": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
                "riquadro": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER)),
                "foto": types.Schema(type=types.Type.INTEGER),
                "del_marchio": types.Schema(type=types.Type.BOOLEAN),
                "etichetta": types.Schema(type=types.Type.BOOLEAN),
                # Fatti per il triage (passo 2.2): con questi il codice decide se serve l'analisi profonda.
                "personaggio": types.Schema(type=types.Type.BOOLEAN),
                "logo_modificato": types.Schema(type=types.Type.BOOLEAN),
                "resa": types.Schema(type=types.Type.STRING, enum=list(RENDERINGS)),
                "piu_elementi": types.Schema(type=types.Type.BOOLEAN),
                "confidenza_colori": types.Schema(type=types.Type.INTEGER),
                "scritta_difficile": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                    type=types.Type.STRING, enum=list(TEXT_SIGNALS))),
                **{name: types.Schema(type=types.Type.STRING) for name in
                   ("posizione", "grandezza", "tipo", "stile", "testo", "scena", "descrizione")},
                "soggetti": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                    type=types.Type.OBJECT, required=["nome", "riquadro"], properties={
                    "nome": types.Schema(type=types.Type.STRING),
                    "sinonimi": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING)),
                    "sopra": types.Schema(type=types.Type.STRING),
                    # Gruppo: il tipo dei soggetti ("stormo" di "gabbiano").
                    "di": types.Schema(type=types.Type.STRING),
                    # Dove sta questo soggetto nella foto della grafica: la capra dentro il paesaggio.
                    "riquadro": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER)),
                })),
            })),
        }))
    return _json_generator(client, model, schema)


def _json_generator(client: Any, model: str, schema: Any) -> Callable[..., str]:
    """generate(prompt, images=()): risposta JSON a schema fisso; le foto vanno dopo il testo.
    ``client`` e' un client unico (ai_client): ritmo, tempo massimo, nuovi tentativi e controllo
    dello schema sono li'."""
    from google.genai import types

    config = types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0)

    def generate(prompt: str, images: Iterable[tuple[int, bytes, str]] = ()) -> str:
        contents: list[Any] = [prompt]
        from trovai_pipeline.catalog_facets import photo_parts

        contents += photo_parts(images, types)
        response = client.models.generate_content(model=model, contents=contents, config=config)
        return response.text or "[]"

    return generate


def gemini_generate_feature_check(api_key: str, model: str) -> Callable[..., str]:
    """Seconda lettura della sola foto quando foto e negozio non sono d'accordo."""
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client

    schema = types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["value", "presente", "confidenza"], properties={
            "value": types.Schema(type=types.Type.STRING),
            "presente": types.Schema(type=types.Type.BOOLEAN),
            "confidenza": types.Schema(type=types.Type.INTEGER, minimum=0, maximum=100),
        }))
    return _json_generator(ai_client("controllo_caratteristica", api_key), model, schema)


def gemini_generate_boxes(api_key: str, model: str) -> Callable[..., str]:
    """Seconda domanda per i soli riquadri che mancano (grafica e capo), con le foto dei prodotti."""
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client

    box = types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.INTEGER))
    schema = types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["id"], properties={
            "id": types.Schema(type=types.Type.STRING),
            "capo": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                type=types.Type.OBJECT, required=["foto", "riquadro"], properties={
                    "foto": types.Schema(type=types.Type.INTEGER), "riquadro": box})),
            "grafiche": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                type=types.Type.OBJECT, required=["id", "foto", "riquadro"], properties={
                    "id": types.Schema(type=types.Type.STRING), "foto": types.Schema(type=types.Type.INTEGER),
                    "riquadro": box,
                    "soggetti": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                        type=types.Type.OBJECT, required=["nome", "riquadro"], properties={
                            "nome": types.Schema(type=types.Type.STRING), "riquadro": box}))})),
        }))
    return _json_generator(ai_client("riquadri", api_key), model, schema)


def gemini_logo_color_reread(api_key: str, model: str) -> Callable[[str, bytes, str], str]:
    """Seconda lettura del solo ritaglio del logo quando pixel e Gemini non danno lo stesso colore."""
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client

    schema = types.Schema(type=types.Type.OBJECT, properties={
        "colori": types.Schema(type=types.Type.ARRAY, items=types.Schema(type=types.Type.STRING))})
    generate = _json_generator(ai_client("colore_logo", api_key), model, schema)
    return lambda prompt, data, mime: generate(prompt, [(0, data, mime)])


def with_second_pass(run: Callable[[], dict[str, int]]) -> dict[str, int]:
    """Passaggio di Gemini; se qualche blocco e' saltato (Gemini occupato, internet caduto) si
    riprendono subito i prodotti non letti, invece di aspettare il prossimo comando. I conteggi si
    sommano; i blocchi falliti sono quelli della seconda passata."""
    first = run()
    if not first.get("blocchi_falliti"):
        return first
    print("RIPRENDO i prodotti saltati (seconda passata).")
    second = run()
    return {**{key: value + second.get(key, 0) for key, value in first.items()},
            "blocchi_falliti": second.get("blocchi_falliti", 0)}


def forget_graphic_readings(conn) -> int:
    """Le voci delle grafiche (stampa, ricamo, toppe, logo, grandezze) si considerano non lette: al
    prossimo passaggio Gemini le rilegge per tutti i prodotti. Le voci gia' salvate restano finche' la
    nuova lettura non le sostituisce."""
    from trovai_pipeline.catalog_prints import GRAPHIC_FEATURES, LOGO_FEATURES

    keys = (*GRAPHIC_FEATURES, *LOGO_FEATURES)
    return conn.execute(f"DELETE FROM catalog_feature_checks WHERE feature IN ({', '.join('?' for _ in keys)})",
                        keys).rowcount or 0


def enrich_features(*, apply: bool, limit: int = 0, use_gemini: bool = True,
                    reread_graphics: bool = False, reread_brands: bool = False) -> dict[str, int]:
    """Passaggio completo: regole su testo e foto, poi Gemini per le voci nuove (reread_graphics: anche
    le grafiche di tutti i prodotti, per applicare regole nuove del codice)."""
    from trovai_pipeline.awin_sync import feed_enrichment_settings
    from trovai_pipeline.config import load_secrets, project_root
    from trovai_pipeline.database import connect_database, database_settings

    secrets = load_secrets()
    settings = database_settings(project_root(), secrets)
    if settings.backend != "postgres":
        raise RuntimeError("Configura PostgreSQL prima delle caratteristiche.")
    if not apply:
        return {"prodotti": 0}
    with connect_database(settings) as conn:
        from trovai_pipeline.normalized_catalog import ensure_normalized_schema

        prepare_schema(conn, ensure_normalized_schema)  # crea le tabelle e la vista con features e styles
        result = apply_feature_rules(conn)
        if reread_graphics and use_gemini:
            result["grafiche_da_rileggere"] = forget_graphic_readings(conn)
        conn.commit()
        from trovai_pipeline.catalog_facets import (
            enrich_facets,
            gemini_generate_facets,
            gemini_generate_similar_styles,
        )

        if not use_gemini:
            # Facce senza Gemini: condizioni dalle caratteristiche e vecchi stili convertiti.
            result.update(enrich_facets(conn, None))
        if use_gemini:
            api_key, model = feed_enrichment_settings(secrets)
            if not api_key:
                raise RuntimeError("Serve GEMINI_API_KEY per leggere le descrizioni (oppure --senza-gemini).")
            # Gemini riceve anche la foto vera; i contrasti con il negozio si ricontrollano sulla foto.
            from trovai_pipeline.image_embeddings import download_image

            check = gemini_generate_feature_check(api_key, model)
            # --solo-falliti: si rifanno solo i prodotti falliti o da rivedere. Saltati i passaggi su tutto
            # il catalogo che non riguardano loro (tipi di articolo, marche, ricontrolli sulle foto, stili
            # vicini, etichette sospette); restano le regole sul database e quanto serve ai prodotti ripresi.
            from trovai_pipeline.pipeline_state import only_failed

            whole_catalog = not only_failed()
            # Tipi di articolo nuovi: il logo puo' essere piccolo o grande? (una chiamata per tutti)
            from trovai_pipeline.logo_sizes import classify_new_types, drop_sizes_on_neutral, gemini_generate_logo_sizes

            if whole_catalog:
                result.update(classify_new_types(conn, gemini_generate_logo_sizes(api_key, model)))
            result["grandezze_logo_tolte"] = result.get("grandezze_logo_tolte", 0) + drop_sizes_on_neutral(conn)
            # Marche nuove: cosa raffigura il loro logo, cercato sul web una volta per marca (prima di leggere
            # le grafiche, che lo usano per decidere se una figura e' il logo).
            from trovai_pipeline.brand_symbols import (find_brand_symbols, gemini_generate_brand_symbols,
                                                       gemini_generate_brand_symbols_offline)

            if whole_catalog:
                result.update(find_brand_symbols(conn, gemini_generate_brand_symbols(api_key, model),
                                                 reread=reread_brands,
                                                 offline=gemini_generate_brand_symbols_offline(api_key, model)))
            generate = gemini_generate(api_key, model)
            result.update(with_second_pass(lambda: enrich_features_with_gemini(
                conn, generate, limit=limit, download=download_image, check_generate=check).as_dict()))
            # Loghi e grafiche di cui la foto o un tag parla ma che non sono stati salvati: si richiedono subito,
            # prima di misure, colori e vettori. Una volta per foto.
            if whole_catalog:
                from trovai_pipeline.garment_details import recover_graphics

                result.update(recover_graphics(conn, generate, download_image))
            # Grafiche senza misura (manca il riquadro della grafica o del capo): una seconda domanda SOLO per
            # quelle, poi il codice misura. Prima del controllo del colore e dei vettori dei ritagli.
            from trovai_pipeline.catalog_prints import locate_missing_boxes

            result.update(locate_missing_boxes(conn, gemini_generate_boxes(api_key, model), download_image, limit=limit))
            result["grandezze_logo_misurate"] = result.get("grandezze_logo_misurate", 0) + apply_measured_logo_sizes(conn)
            conn.commit()
            # Tutti i prodotti: voci del testo smentite dalla foto (seconda lettura solo dove serve).
            if whole_catalog:
                result.update(check_shop_against_photo(conn, check, download_image))
            # Vettori delle descrizioni delle stampe: sul sito ordinano le stampe che passano i filtri.
            result["vettori_stampe"] = _embed_prints(conn, secrets, limit)
            # Tutto il resto in una volta sola: fatti mancanti, colori di loghi e grafiche, colori e dettagli del
            # capo, secondi sguardi ai colori incerti, e chi va all'analisi profonda.
            if whole_catalog:
                from trovai_pipeline.garment_details import finish_reading

                result.update(finish_reading(conn, api_key, model, download_image, limit=limit))
            # Le vecchie occasioni (catalog_occasions.py) non si leggono piu': il sito usa l'albero
            # delle facce. Di quel file restano il controllo con i vettori e la domanda di ricontrollo.
            # Facce (Gemini con testo e foto), controllo con i vettori, condizioni dalle caratteristiche.
            from trovai_pipeline.catalog_occasions import gemini_generate_occasions as review_generator

            # Anche qui Gemini riceve la foto vera di ogni prodotto, non solo la sua descrizione.
            result.update(enrich_facets(conn, gemini_generate_facets(api_key, model), limit=limit,
                                        review_generate=review_generator(api_key, model, review=True)
                                        if whole_catalog else None,
                                        download=download_image,
                                        similar_generate=gemini_generate_similar_styles(api_key, model)
                                        if whole_catalog else None))
            # Occasioni a tre livelli e calore del capo (Fase 2.4): dopo le facce, da cui prendono stile e clima.
            if whole_catalog:
                from trovai_pipeline.deep_analysis import deep_rule
                from trovai_pipeline.occasion_levels import gemini_generators as level_generators
                from trovai_pipeline.occasion_levels import read_levels

                result.update(read_levels(conn, *level_generators(api_key, model), download_image, model=model,
                                          minimum=deep_rule().min_confidence, limit=limit))
    return result


def _embed_prints(conn, secrets: Mapping[str, str], limit: int) -> int:
    from trovai_pipeline.catalog_prints import embed_print_images, embed_prints
    from trovai_pipeline.ai_client import ai_client
    from trovai_pipeline.image_embeddings import create_embedding, create_text_embedding, download_image
    from trovai_pipeline.pipeline import visual_api_keys

    embedding_key, _ = visual_api_keys(secrets)
    if not embedding_key:
        return 0
    client = ai_client("vettori", embedding_key)
    done = embed_prints(conn, lambda text: create_text_embedding(client, text), limit=limit)
    # Ritaglio di ogni grafica che si vede nella foto: vettore d'immagine (colori e stile veri).
    return done + embed_print_images(conn, lambda data, mime: create_embedding(client, data, mime),
                                     download_image, limit=limit)


def main() -> None:
    import argparse
    import os

    parser = argparse.ArgumentParser(description="Caratteristiche e stili dei prodotti (testo, Gemini, foto).")
    parser.add_argument("--apply", action="store_true", help="Esegue davvero (senza: nessuna modifica).")
    parser.add_argument("--schema", help="Schema del catalogo (es. trovai_eval). Predefinito: quello dell'app.")
    parser.add_argument("--senza-gemini", action="store_true", help="Solo regole su testo e foto: nessun costo.")
    parser.add_argument("--limit", type=int, default=0, help="Massimo prodotti da far leggere a Gemini (0 = tutti).")
    args = parser.parse_args()
    if args.schema:
        from trovai_pipeline.database import SCHEMA_ENV, schema_override

        os.environ[SCHEMA_ENV] = args.schema
        schema_override()  # valida il nome
    if not args.apply:
        print("ANTEPRIMA: nessuna modifica. Usa --apply.")
        return
    for key, value in enrich_features(apply=True, limit=args.limit, use_gemini=not args.senza_gemini).items():
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
