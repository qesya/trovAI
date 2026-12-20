from __future__ import annotations

import pytest

from trovai_pipeline.feed_cleaner import (
    _normalize_size,
    _parse_price,
    _valid_ean,
    _valid_mpn,
    clean_display_title,
    clean_row,
    clean_title,
)


# --- Taglie -----------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("one size", "taglia unica"),
    ("One Size", "taglia unica"),
    ("taglia unica", "taglia unica"),  # prima diventava "taglia taglia unicaca"
    ("UNI", "taglia unica"),
    ("TU", "taglia unica"),
    ("S / M / L", "s, m, l"),
    ("IT 42", "42"),
    ("EU 38,5", "38.5"),
    ("M, M, L", "m, l"),
    ("", None),
    (None, None),
])
def test_normalize_size(raw, expected):
    assert _normalize_size(raw) == expected


def test_normalize_size_does_not_touch_words_containing_uni():
    assert _normalize_size("unisex") == "unisex"


# --- Prezzi e identificativi ---------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("129,00 EUR", 129.0),
    ("1.299,50", 1299.5),
    ("1,299.50", 1299.5),
    ("€ 12", 12.0),
    ("abc", None),
    (None, None),
])
def test_parse_price(raw, expected):
    assert _parse_price(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("8051234567893", "8051234567893"),
    ("805-1234-567893", "8051234567893"),
    # Stesso codice in tre formati: sempre 13 cifre (UPC a 12, GTIN a 14 con lo zero).
    ("889589132292", "0889589132292"),
    ("0889589132292", "0889589132292"),
    ("00889589132292", "0889589132292"),
    ("12345670", "12345670"),               # EAN-8: resta
    ("10889589132299", "10889589132299"),   # GTIN-14 che non inizia con zero: resta
    ("0000000000000", None),
    ("123", None),
    (None, None),
])
def test_valid_ean(raw, expected):
    assert _valid_ean(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("DD1391-100", "DD1391-100"),
    ("n/a", None),
    ("0", None),
    ("ab", None),
])
def test_valid_mpn(raw, expected):
    assert _valid_mpn(raw) == expected


# --- Titoli ---------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    # Materiali tolti dal titolo non devono lasciare "in e".
    ("Energy Sneakers in tessuto intrecciato e pelle Lime - 42", "Energy Sneakers Lime"),
    ("Energy sneakers in tessuto intrecciato e", "Energy sneakers"),
    # "taglia unica" restava nel titolo visibile.
    ("Cappello taglia unica Nero", "Cappello"),
    ("Sciarpa - One Size", "Sciarpa"),
    ("Pantaloni Jean 19 Militare in", "Pantaloni Jeans 19"),
    ("Polo Uomo in Cotone Blu - XL", "Polo"),
    # Il modello resta riconoscibile.
    ("Air Force 1 07", "Air Force 1 07"),
    ("Borsa a spalla Nera", "Borsa a spalla"),
    ("Sneakers Bianche - 40", "Sneakers"),
])
def test_clean_display_title(raw, expected):
    assert clean_display_title(raw) == expected


def test_clean_display_title_removes_brand():
    assert clean_display_title("Nike Air Jordan 1 Low Bred Toe", brand="nike") == "Air Jordan 1 Low Bred Toe"


def test_clean_title_removes_marketing_and_normalizes_units():
    assert clean_title("Zaino 20 L Spedizione Gratuita!") == "zaino 20 l"
    assert clean_title("Power bank 10.000 mAh") == "power bank 10 000mah"


# --- Riga completa del feed ------------------------------------------------------

def test_clean_row_extracts_attributes(make_row):
    product = clean_row(make_row(
        title="Energy Sneakers in tessuto intrecciato e pelle Lime - 42",
        brand="Boris Firenze", price="129,00 EUR", gtin="8051234567893",
        description="Sneakers uomo in pelle",
    ))
    assert product is not None
    assert product.title == "Energy Sneakers Lime"
    assert product.source_title == "Energy Sneakers in tessuto intrecciato e pelle Lime - 42"
    assert product.product_type == "scarpe"
    assert product.sottocategoria == "sneakers"
    assert product.gender == "uomo"
    assert product.material == "pelle"
    assert product.size == "42"
    assert product.brand == "boris firenze"
    assert product.ean == "8051234567893"
    assert product.merchant_product_id == "8051234567893"  # l'EAN vince sull'id del feed
    assert product.data_quality == "rules"


def test_clean_row_jordan_is_shoe_even_with_accessory_category(make_row):
    product = clean_row(make_row(
        title="Nike Air Jordan 1 Low Bred Toe", brand="Nike",
        product_type="Accessories > Shoes", description="Supporto laterale in mesh",
    ))
    assert (product.product_type, product.sottocategoria) == ("scarpe", "sneakers")


def test_clean_row_blazer_is_jacket(make_row):
    product = clean_row(make_row(title="Blazer Antoine Donna Blu Taglia M", brand="Costumein"))
    assert product.title == "Blazer Antoine"
    assert (product.product_type, product.sottocategoria) == ("abbigliamento", "giacche")
    assert (product.gender, product.color, product.size) == ("donna", "blu", "m")


def test_clean_row_one_size_column(make_row):
    product = clean_row(make_row(title="Cappello taglia unica Nero", size="One Size"))
    assert product.size == "taglia unica"
    assert product.title == "Cappello"


def test_clean_row_sale_price_and_discount(make_row):
    product = clean_row(make_row(price="189.90", sale_price="159.90"))
    assert product.price == pytest.approx(189.90)
    assert product.sale_price == pytest.approx(159.90)
    assert product.discount_percentage == pytest.approx(15.8)


def test_clean_row_ignores_sale_price_not_lower(make_row):
    product = clean_row(make_row(price="50", sale_price="60"))
    assert product.sale_price is None
    assert product.discount_percentage is None


@pytest.mark.parametrize("overrides", [
    {"advertiser_id": ""},
    {"advertiser_id": "non-numerico"},
    {"id": ""},
    {"title": ""},
    {"price": "0"},
    {"price": "gratis"},
    {"link": "", "aw_deep_link": ""},
])
def test_clean_row_rejects_invalid_rows(make_row, overrides):
    assert clean_row(make_row(**overrides)) is None


def test_clean_row_tolerates_extra_csv_values(make_row):
    row = make_row()
    row[None] = ["valore oltre l'ultima colonna"]  # come lo espone csv.DictReader
    assert clean_row(row) is not None


def test_content_hash_ignores_price_but_not_title(make_row):
    base = clean_row(make_row())
    assert clean_row(make_row(price="12.00")).content_hash == base.content_hash
    assert clean_row(make_row(title="Camicia Andrea a quadri")).content_hash != base.content_hash


def test_apply_enrichment_validates_vocabulary(make_row):
    product = clean_row(make_row(title="Felpa con cappuccio"))
    product.apply_enrichment({
        "color": "Black", "gender": "women", "material": "plastica magica",
        "product_type": "elettronica", "model_match_confidence": "forse", "size": "one size",
    })
    assert product.color == "nero"
    assert product.gender == "donna"
    assert product.material is None          # fuori vocabolario: scartato
    assert product.product_type == "abbigliamento"  # valore non ammesso: resta quello delle regole
    assert product.model_match_confidence is None
    assert product.size == "taglia unica"


# --- Correzioni del 22 ottobre 2026 (dati reali Camden) -------------------------

@pytest.mark.parametrize("title, brand, expected", [
    ("Crocs Classic Clog Star Wars HyperSpace Nere", "Crocs", ("scarpe", "ciabatte")),
    ("UGG Lowmel Mule", "UGG", ("scarpe", "ciabatte")),
    ("Clarks Stivaletti Desert Boot Suede Ginger", "Clarks", ("scarpe", "stivali")),
    ("Timberland Euro Hiker Mid", "Timberland", ("scarpe", "stivali")),
    ("Merrell Winter Moc 3", "Merrell", ("scarpe", "mocassini")),
    ("Levis Jeans Baggy Wide Leg", "Levis", ("abbigliamento", "jeans")),
    ("Iuter Knitwear Label Ribbed", "Iuter", ("abbigliamento", "maglioni")),
])
def test_subcategory_from_title(make_row, title, brand, expected):
    product = clean_row(make_row(title=title, brand=brand, description="", product_type=""))
    assert (product.product_type, product.sottocategoria) == expected


def test_gemini_cannot_override_title_subcategory_or_color(make_row):
    product = clean_row(make_row(title="Crocs Classic Clog Pokemon Multicolor", brand="Crocs", description="", product_type=""))
    product.apply_enrichment({"sottocategoria": "sneakers", "product_type": "scarpe", "color": "bianco"})
    assert (product.sottocategoria, product.color) == ("ciabatte", "multicolore")


def test_gemini_subcategory_must_be_in_vocabulary(make_row):
    product = clean_row(make_row(title="UGG Tasman II", brand="UGG", description="", product_type=""))
    product.apply_enrichment({"sottocategoria": "pantofoline strane"})
    assert product.sottocategoria is None
    product.apply_enrichment({"sottocategoria": "ciabatte"})
    assert (product.product_type, product.sottocategoria) == ("scarpe", "ciabatte")


@pytest.mark.parametrize("title, description, expected", [
    ("The North Face Zaino Borealis Classic Deep Burgundy", "Zaino con manico in tessuto nero", "rosso"),
    ("NN07 Jeans Ross Deep Truffle", "finished with a blue embroidery stitch", None),  # lo decide Gemini
    ("UGG Tazz W II Dusted Cocoa", "dettagli sul bordo superiore in rosso", None),
    ("Off-White Felpa Logo", "felpa nera", "nero"),  # la marca non e' un colore
])
def test_color_prefers_title_colorway(make_row, title, description, expected):
    brand = title.split(" ")[0] if not title.startswith("The North") else "The North Face"
    brand = "Off-White" if title.startswith("Off") else brand
    product = clean_row(make_row(title=title, brand=brand, description=description, color="", product_type=""))
    assert product.color == expected


@pytest.mark.parametrize("title, description, expected", [
    ("UGG Tazz Wmns II", "", "donna"),
    ("Nike Air Max Women's", "", "donna"),
    ("Zaino Borealis", "", None),
])
def test_gender_signals(make_row, title, description, expected):
    product = clean_row(make_row(title=title, description=description, gender=""))
    assert product.gender == expected


@pytest.mark.parametrize("description, expected", [
    ("Sneakers in pelle sintetica", "sintetico"),
    ("Stivaletti in suede color zenzero", "camoscio"),
    ("Felpa in pile morbido", "pile"),
    ("Scarpa in pelle", "pelle"),
])
def test_material_vocabulary(make_row, description, expected):
    product = clean_row(make_row(title="Articolo Test", description=description, material=""))
    assert product.material == expected


@pytest.mark.parametrize("raw, expected", [
    ("O/S", "taglia unica"),
    ("OS", "taglia unica"),
    ("Unica", "taglia unica"),
    ("40 2/3", "40 2/3"),
    ("39 1/3", "39 1/3"),
    ("6½", "6.5"),
    ("40 1/2", "40.5"),
])
def test_normalize_size_one_size_and_fractions(raw, expected):
    assert _normalize_size(raw) == expected


def test_contextual_sizes(make_row):
    hat = clean_row(make_row(title="Umbro Cappello Censored", size="0", product_type=""))
    jeans = clean_row(make_row(title="Levis Jeans Baggy", size="30/32", product_type=""))
    shoes = clean_row(make_row(title="Sneakers Runner", size="40/41", product_type=""))
    assert (hat.size, jeans.size, shoes.size) == ("taglia unica", "30x32", "40, 41")


@pytest.mark.parametrize("title, expected_subcategory, expected_gender", [
    ("Timberland Sneakers Euro Hiker Mid Lace Up Boot Brown", "stivali", None),
    ("UGG Sneakers W Lowmel Mule Chestnut", "ciabatte", None),  # "W" non e' una prova per le regole
    ("UGG Ballet W Zora Flat Chestnut", "ballerine", None),
    ("Flower Mountain Sneakers Yamano 3 Woman Suede-Nylon", "sneakers", "donna"),
    ("NN07 Pantalone Kay Nero", "pantaloni", None),
    ("Converse Sneakers Chuck 70 Canvas", "sneakers", None),
])
def test_camden_titles(make_row, title, expected_subcategory, expected_gender):
    product = clean_row(make_row(title=title, brand=title.split(" ")[0], description="", product_type="", gender=""))
    assert (product.sottocategoria, product.gender) == (expected_subcategory, expected_gender)


def test_multicolor_title_lets_gemini_choose_main_color(make_row):
    product = clean_row(make_row(title="Converse Sneakers Chuck 70 Canvas Bog Down/Egret/Black", brand="Converse",
                                 description="", color="", product_type=""))
    product.apply_enrichment({"color": "marrone"})
    assert product.color == "marrone"


def test_display_title_adds_garment_and_keeps_merchant_casing():
    from trovai_pipeline.normalized_catalog import display_title

    assert display_title("kay", "NN07 Pantalone Kay Nero", "pantaloni") == "Pantaloni Kay"
    assert display_title("tazz w ii", "UGG Tazz W II Dusted Cocoa", "ciabatte") == "Ciabatte Tazz W II"
    assert display_title("zaino borealis classic", "The North Face Zaino Borealis Classic", "zaini") == "Zaino Borealis Classic"


# --- Correzioni del 22 ottobre 2026, secondo controllo --------------------------

def test_boat_shoes_singular_and_generic_shoes_unlocked(make_row):
    boat = clean_row(make_row(title="Timberland Scarpa da Barca Authentic", brand="Timberland", description="", product_type=""))
    assert boat.sottocategoria == "scarpe da barca"
    generic = clean_row(make_row(title="Timberland Scarpe Authentic Mid Lace Up", brand="Timberland", description="", product_type=""))
    generic.apply_enrichment({"sottocategoria": "stivali"})
    assert (generic.product_type, generic.sottocategoria) == ("scarpe", "stivali")


@pytest.mark.parametrize("raw, expected", [
    ("Umbro Cappello Censored Dark Grey", "Cappello Censored"),
    ("Samsoe Samsoe Cappotto Savince Dark Grey Melange", "Cappotto Savince"),
    ("Umbro T-Shirt Og Logo Greige", "T-Shirt Og Logo"),
    ("Felpa Blu Scuro", "Felpa"),
    ("Flower Mountain Sneakers Yamano 3 Woman Suede-Nylon Light Brown/Rose/Taupe", "Sneakers Yamano 3 Rose"),
])
def test_color_modifiers_leave_no_residue(raw, expected):
    brand = "samsoe samsoe" if "Samsoe" in raw else "flower mountain" if "Flower" in raw else "umbro"
    assert clean_display_title(raw, brand=brand) == expected


def test_model_title_with_invented_words_is_rejected(make_row):
    from trovai_pipeline.normalized_catalog import display_title, faithful_model_name

    product = clean_row(make_row(title="Crocs Classic Clog Star Wars HyperSpace Nere", brand="Crocs", description="", product_type=""))
    product.apply_enrichment({"model_title": "classic clog star wars hypersurface", "model_match_confidence": "high"})
    assert display_title(faithful_model_name(product), product.source_title, product.sottocategoria) == (
        "Ciabatte Classic Clog Star Wars HyperSpace"
    )
    product.apply_enrichment({"model_title": "classic clog star wars hyperspace", "model_match_confidence": "high"})
    assert faithful_model_name(product) == "classic clog star wars hyperspace"


@pytest.mark.parametrize("subcategory, name, source, expected", [
    ("stivali", "desert boot", "Clarks Stivaletti Desert Boot Suede Ginger", "Stivali Desert Boot"),
    ("stivali", "Sneakers Euro Hiker Mid Lace Up Boot", "Timberland Sneakers Euro Hiker Mid Lace Up Boot Brown",
     "Stivali Euro Hiker Mid Lace Up Boot"),
    ("maglioni", "sarick turtleneck", "Samsoe Samsoe Sarick Turtleneck Delicioso", "Maglione Sarick Turtleneck"),
    ("felpe", "felpa con cappuccio lunar ellipse", "Oakley Felpa Con Cappuccio Lunar Ellipse", "Felpa con Cappuccio Lunar Ellipse"),
    ("scarpe da barca", "Scarpa Da Barca Authentic", "Timberland Scarpa Da Barca Authentic", "Scarpa da barca Authentic"),
    ("scarpe da barca", "authentic scarpa da barca", "Timberland Scarpa Da Barca Authentic", "Scarpa da barca Authentic"),
    ("ciabatte", "Ciabatta Loma", "Birkenstock Ciabatta Loma Suede", "Ciabatta Loma"),
    ("pantaloni", "Pantalone Kay", "NN07 Pantalone Kay Nero", "Pantalone Kay"),
])
def test_display_title_italian_noun(subcategory, name, source, expected):
    from trovai_pipeline.normalized_catalog import display_title

    assert display_title(name, source, subcategory) == expected


@pytest.mark.parametrize("title, description, expected", [
    ("The North Face Sneakers Glenclyfee Low Gore-tex", "Sneakers nere in Gore-tex con dettagli in gomma sulla punta.", None),
    ("UGG Ciabatta W Disquette Portobello", "Ciabatta color portobello, suola in gomma color marrone.", None),
    ("Birkenstock Ciabatte Boston Shearling Suede Leather", "Esterno in pelle scamosciata, fodera interna in shearling.", "camoscio"),
    ("Timberland Stivali Premium", "Stivali marroni con finitura in pelle. Suola in gomma.", "pelle"),
])
def test_material_ignores_details(make_row, title, description, expected):
    product = clean_row(make_row(title=title, brand=title.split(" ")[0], description=description, material="", product_type=""))
    assert product.material == expected


def test_gemini_material_must_be_written_and_feed_brand_wins(make_row):
    product = clean_row(make_row(title="Diana Studio Polo Knit Marrone", brand="Saucony Original",
                                 description="Polo knit marrone in materiale a maglia", material="", product_type=""))
    product.apply_enrichment({"material": "lana", "brand": "saucony"})
    assert (product.material, product.brand) == (None, "saucony original")



# --- Prova e certezza delle risposte di Gemini ---------------------------------

def _gemini_product(make_row, **overrides):
    values = dict(title="NN07 Jeans Ross Deep Truffle", brand="NN07", description="Relaxed-fit jeans in cotton denim",
                  color="", product_type="", keywords="uomo regular fit")
    values.update(overrides)
    return clean_row(make_row(**values))


@pytest.mark.parametrize("answer, expected", [
    ({"value": "marrone", "evidence": "Deep Truffle", "certainty": "alta"}, "marrone"),
    ({"value": "marrone", "evidence": "deep  truffle!", "certainty": "alta"}, "marrone"),  # spazi e maiuscole
    ({"value": "marrone", "evidence": "Deep Truffle", "certainty": "media"}, None),        # non abbastanza certo
    ({"value": "marrone", "evidence": "Dark Chocolate", "certainty": "alta"}, None),       # frase inventata
    ({"value": "marrone", "evidence": "", "certainty": "alta"}, None),                     # nessuna prova
    ({"value": "marrone", "evidence": "cotton denim", "certainty": "alta"}, "marrone"),    # nessun colore citato
    ("marrone", None),                                                                    # risposta senza prova
])
def test_gemini_color_needs_real_evidence(make_row, answer, expected):
    from trovai_pipeline.feed_cleaner import verified_gemini_value

    assert verified_gemini_value("color", answer, _gemini_product(make_row)) == expected


def test_gemini_evidence_must_not_contradict_value(make_row):
    from trovai_pipeline.feed_cleaner import verified_gemini_value

    product = _gemini_product(make_row, description="Jeans with a blue embroidery stitch")
    answer = {"value": "marrone", "evidence": "blue embroidery stitch", "certainty": "alta"}
    assert verified_gemini_value("color", answer, product) is None


def test_gemini_can_use_other_feed_columns_as_evidence(make_row):
    from trovai_pipeline.feed_cleaner import verified_gemini_value

    product = _gemini_product(make_row)
    assert product.gender == "uomo"  # le regole leggono anche la colonna "keywords"
    answer = {"value": "uomo", "evidence": "uomo regular fit", "certainty": "alta"}
    assert verified_gemini_value("gender", answer, product) == "uomo"


def test_enrich_with_gemini_keeps_only_verified_fields(make_row, monkeypatch):
    import json as json_module

    from trovai_pipeline import feed_cleaner

    product = clean_row(make_row(title="UGG Tazz W II Dusted Cocoa", brand="UGG", description="Pantofola con suola in gomma",
                                 color="", gender="", product_type=""))
    reply = [{
        "hash": product.content_hash,
        "gender": {"value": "donna", "evidence": "Tazz W II", "certainty": "alta"},
        "color": {"value": "marrone", "evidence": "Dusted Cocoa", "certainty": "alta"},
        "material": {"value": "gomma", "evidence": "suola in gomma", "certainty": "media"},
        "sottocategoria": {"value": "ciabatte", "evidence": "Pantofola", "certainty": "alta"},
        "brand": {"value": "ugg", "evidence": "UGG", "certainty": "alta"},
        "size": {"value": "41", "evidence": "taglia 41", "certainty": "alta"},  # non presente nel testo
        "model_title": "tazz w ii", "colorway_name": "dusted cocoa", "model_match_confidence": "high",
    }]

    class FakeModels:
        def generate_content(self, **_):
            return type("Response", (), {"text": json_module.dumps(reply), "usage_metadata": None})()

    class FakeClient:
        def __init__(self, **_):
            self.models = FakeModels()

    monkeypatch.setattr(feed_cleaner.genai, "Client", FakeClient)
    fields = feed_cleaner.enrich_with_gemini([product], "chiave", "modello")[product.content_hash]
    assert (fields["gender"], fields["color"], fields["sottocategoria"]) == ("donna", "marrone", "ciabatte")
    assert (fields["material"], fields["size"]) == (None, None)
    product.apply_enrichment(fields)
    assert (product.product_type, product.sottocategoria, product.gender, product.color) == ("scarpe", "ciabatte", "donna", "marrone")



# --- Regole generali (23 ottobre 2026) ------------------------------------------

def test_size_words_are_not_treated_as_color_modifiers(make_row):
    product = clean_row(make_row(title="The North Face Borsa Base Camp Duffel Medium Summit Gold", brand="The North Face",
                                 description="", product_type=""))
    product.apply_enrichment({"model_title": "borsa base camp duffel medium", "colorway_name": "summit gold",
                              "model_match_confidence": "high"})
    assert product.model_title.lower().endswith("medium")
    other = clean_row(make_row(title="Umbro Cappello Censored Dark Grey", brand="Umbro", description="", product_type=""))
    other.apply_enrichment({"model_title": "cappello censored dark", "model_match_confidence": "high"})
    assert other.model_title == "cappello censored"


@pytest.mark.parametrize("title, description, expected, locked", [
    ("Converse Sneakers Chuck 70 Canvas Bog Down/Egret/Black", "Sneakers in canvas color marrone", "marrone", False),
    ("The North Face Zaino Borealis Classic Nero/Asphalt Grey", "", "nero", True),
    ("Village PM Sneakers 2PM White-Lime / Natural Black", "", "bianco", True),
])
def test_main_color_is_first_of_a_color_list(make_row, title, description, expected, locked):
    product = clean_row(make_row(title=title, brand=title.split(" ")[0], description=description, color="", product_type=""))
    assert product.color == expected
    assert (product.evidence_color is not None) == locked


def test_generic_model_name_falls_back_to_feed_title(make_row):
    from trovai_pipeline.normalized_catalog import faithful_model_name

    product = clean_row(make_row(title="Timberland Scarpa da Barca Authentic Medium Brown", brand="Timberland", description="", product_type=""))
    product.apply_enrichment({"model_title": "scarpa da barca", "model_match_confidence": "high"})
    assert "Authentic" in faithful_model_name(product)


def test_jeans_material_only_when_written(make_row):
    denim = clean_row(make_row(title="NN07 Jeans Ross", brand="NN07", description="Jeans in organic cotton denim", material="", product_type=""))
    cotton = clean_row(make_row(title="NN07 Jeans Ross", brand="NN07", description="Jeans in organic cotton", material="", product_type=""))
    unknown = clean_row(make_row(title="Levis Jeans Baggy", brand="Levis", description="", material="", product_type=""))
    assert (denim.material, cotton.material, unknown.material) == ("denim", "cotone", None)


# --- Genere dalle categorie: vale solo se il feed le distingue -----------------

def _rows_from_feed(tmp_path, rows):
    import csv as csv_module

    from trovai_pipeline.awin_sync import download_rows

    path = tmp_path / "feed.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv_module.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with download_rows(path.as_uri()) as reader:
        return [clean_row(row) for row in reader]


def test_category_gender_ignored_when_feed_uses_a_single_gender(tmp_path, make_row):
    products = _rows_from_feed(tmp_path, [
        make_row(id="1", title="The North Face Zaino Borealis", brand="The North Face", category_name="Men's Accessories"),
        make_row(id="2", title="Iuter Felpa Trible Marble", brand="Iuter", category_name="Men's Tops"),
        make_row(id="3", title="Flower Mountain Sneakers Yamano 3 Woman", brand="Flower Mountain", category_name=""),
    ])
    assert [product.gender for product in products] == [None, None, "donna"]  # "Woman" nel titolo vale sempre
    # Gemini non puo' citare la categoria come prova del genere.
    from trovai_pipeline.feed_cleaner import verified_gemini_value

    answer = {"value": "uomo", "evidence": "Men's Accessories", "certainty": "alta"}
    assert verified_gemini_value("gender", answer, products[0]) is None


def test_category_gender_used_when_feed_distinguishes_genders(tmp_path, make_row):
    products = _rows_from_feed(tmp_path, [
        make_row(id="1", title="Felpa Logo", category_name="Men's Tops"),
        make_row(id="2", title="Felpa Logo", category_name="Women's Tops"),
    ])
    assert [product.gender for product in products] == ["uomo", "donna"]


@pytest.mark.parametrize("name, source, subcategory, gender, expected", [
    ("Capello Act of Disagreement Star", "Vans Capello Act of Disagreement Star Nero", "cappelli", None, "Cappello Act of Disagreement Star"),
    ("Ballet W Zora Flat", "UGG Ballet W Zora Flat Chestnut", "ballerine", "donna", "Ballerine Zora Flat"),
    ("Mocassino W Zora", "UGG Mocassino W Zora Burnt Cedar", "mocassini", "donna", "Mocassino Zora"),
    ("Tazz W II", "UGG Tazz W II Dusted Cocoa", "ciabatte", None, "Ciabatte Tazz W II"),  # senza genere la sigla resta
])
def test_display_title_gender_initials_and_misspelled_garment(name, source, subcategory, gender, expected):
    from trovai_pipeline.normalized_catalog import display_title

    assert display_title(name, source, subcategory, gender) == expected


def test_lining_is_a_detail(make_row):
    product = clean_row(make_row(title="UGG Mocassino W Zora Chestnut", brand="UGG", color="", product_type="",
                                 description="Mocassino con tomaia in pelle scamosciata. Interno in pelliccia avorio."))
    assert (product.color, product.material) == (None, "camoscio")


# --- Eta', nome del modello e colorazioni (23 ottobre 2026, notte) -------------

def test_age_group_ignores_non_distinctive_categories(tmp_path, make_row):
    from trovai_pipeline.feed_cleaner import verified_gemini_value

    products = _rows_from_feed(tmp_path, [
        make_row(id="1", title="Felpa Lunar Ellipse", category_name="Men's Tops"),
        make_row(id="2", title="Zaino Borealis", category_name="Men's Accessories"),
    ])
    answer = {"value": "adulto", "evidence": "Men's Tops", "certainty": "alta"}
    assert verified_gemini_value("age_group", answer, products[0]) is None
    assert {product.age_group for product in products} == {None}


@pytest.mark.parametrize("model, source, colorway, size, expected", [
    ("borsa base camp duffel", "TNF Borsa Base Camp Duffel Extra Small Summit Gold", "summit gold", "taglia unica",
     "borsa base camp duffel Extra Small"),
    ("borsa base camp duffel", "TNF Borsa Base Camp Duffel Medium Nera", None, "taglia unica", "borsa base camp duffel Medium"),
    ("scarpa da barca authentic", "Timberland Scarpa da Barca Authentic Medium Brown", None, "43.5", "scarpa da barca authentic"),
    ("winter moc", "Merrell Sneakers Winter Moc 3 Coffee", "coffee", "43", "winter moc 3"),
    ("saklas clear", "Samsoe Samsoe Cardigan Saklas Clear Cream", "clear cream", "xl", "saklas"),
    ("chuck 70", "Converse Sneakers Chuck 70 Canvas", None, "43", "chuck 70"),
])
def test_complete_model_title(model, source, colorway, size, expected):
    from trovai_pipeline.feed_cleaner import complete_model_title

    assert complete_model_title(model, source, colorway=colorway, size=size) == expected


@pytest.mark.parametrize("raw, brand, expected", [
    ("NN07 Giacca Aiko Dark Brow", "nn07", "Giacca Aiko"),                              # refuso dopo "Dark"
    ("The North Face Borsa Base Camp Duffel Medium Nera", "the north face", "Borsa Base Camp Duffel Medium"),
    ("Timberland Scarpa da Barca Authentic Medium Brown", "timberland", "Scarpa da Barca Authentic"),
    ("Felpa Darkness Logo", None, "Felpa Darkness Logo"),                                 # nessun falso positivo
])
def test_color_modifiers_by_language(raw, brand, expected):
    assert clean_display_title(raw, brand=brand) == expected


def test_same_colorway_gets_same_verified_color(make_row):
    from trovai_pipeline.feed_cleaner import harmonize_colorway_colors

    def item(product_id, title, color=None):
        product = clean_row(make_row(id=product_id, title=title, brand="UGG", description="", color="", product_type=""))
        product.colorway_name, product.color = "chestnut", color
        return product

    known = item("1", "UGG Mocassino Zora Chestnut", "marrone")
    unknown = item("2", "UGG Ballet Zora Flat Chestnut")
    assert harmonize_colorway_colors([known, unknown]) == 1 and unknown.color == "marrone"

    conflict = [item("3", "A Chestnut", "marrone"), item("4", "B Chestnut", "rosso"), item("5", "C Chestnut")]
    assert harmonize_colorway_colors(conflict) == 0 and conflict[2].color is None


# --- Risposte di Gemini mal formate -------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ('[{"hash": "a", "brand": null,}]', [{"hash": "a", "brand": None}]),       # virgola finale
    ('Ecco il JSON:\n[{"hash": "a"}]\nFine', [{"hash": "a"}]),                 # testo attorno
    ("", []),
])
def test_parse_json_list_repairs_harmless_errors(text, expected):
    from trovai_pipeline.feed_cleaner import parse_json_list

    assert parse_json_list(text) == expected


def test_unreadable_reply_splits_the_batch(make_row, monkeypatch):
    import json as json_module

    from trovai_pipeline import feed_cleaner

    products = [clean_row(make_row(id=str(index), title=f"Felpa Modello {index}", gtin="")) for index in range(4)]
    calls = []

    class FakeModels:
        def generate_content(self, contents, **_):
            batch = [product for product in products if product.content_hash in contents]
            calls.append(len(batch))
            if len(batch) > 2:
                return type("Response", (), {"text": '[{"hash": "x" ,, }', "usage_metadata": None})()
            reply = [{"hash": product.content_hash, "model_title": "felpa modello", "model_match_confidence": "low"}
                     for product in batch]
            return type("Response", (), {"text": json_module.dumps(reply), "usage_metadata": None})()

    class FakeClient:
        def __init__(self, **_):
            self.models = FakeModels()

    monkeypatch.setattr(feed_cleaner.genai, "Client", FakeClient)
    result = feed_cleaner.enrich_with_gemini(products, "chiave", "modello")
    # Il client unico chiede una correzione (4 di nuovo), poi il blocco si divide a meta'.
    assert calls == [4, 4, 2, 2]
    assert set(result) == {product.content_hash for product in products}



# --- Nome del modello e colorazioni: regole generali -------------------------------

@pytest.mark.parametrize("model, feed_title, colorway, expected", [
    ("crewneck", "Crewneck David", None, "Crewneck David"),                       # parola del modello persa
    ("label ribbed ls knit", "Knitwear Label Ribbed", None, "Knitwear Label Ribbed"),  # parole non del titolo
    ("isak knit", "Maglione Isak Knit Delicioso", "delicioso", "isak knit"),      # tolta solo la colorazione
    ("tazz ii", "Tazz W II Dusted Cocoa", "dusted cocoa", "tazz ii"),             # sigla di una lettera
    ("stivali euro hiker", "Sneakers Euro Hiker Mid", None, "Sneakers Euro Hiker Mid"),
])
def test_protect_model_words(model, feed_title, colorway, expected):
    from trovai_pipeline.feed_cleaner import protect_model_words

    assert protect_model_words(model, feed_title, colorway) == expected


def test_colorway_names_learned_within_brand(make_row):
    from trovai_pipeline.feed_cleaner import harmonize_import

    def item(product_id, title, brand, **gemini):
        product = clean_row(make_row(id=product_id, title=title, brand=brand, description="", product_type=""))
        product.apply_enrichment({"model_match_confidence": "high", **gemini})
        return product

    jeans = item("1", "NN07 Jeans Ross Deep Truffle", "NN07", model_title="jeans ross deep truffle")
    trousers = item("2", "NN07 Pantalone Kay Deep Truffle", "NN07", model_title="pantalone kay", colorway_name="deep truffle")
    other_brand = item("3", "Marca Felpa Deep Truffle", "Marca", model_title="felpa deep truffle")
    cardigan = item("4", "Samsoe Cardigan Saklas Clear Cream", "Samsoe", model_title="saklas clear")
    sweater = item("5", "Samsoe Maglione Isak Delicioso", "Samsoe", model_title="isak", colorway_name="clear cream")
    classic = item("6", "Samsoe Zaino Classic", "Samsoe", model_title="zaino classic")
    harmonize_import([jeans, trousers, other_brand, cardigan, sweater, classic])
    assert jeans.model_title.lower() == "jeans ross"
    assert other_brand.model_title.lower() == "felpa deep truffle"   # un'altra marca non impara
    assert cardigan.model_title.lower() == "saklas"                  # "clear" = "clear cream" senza il colore
    assert classic.model_title.lower() == "zaino classic"            # mai parole sciolte


# --- Regole generali (23 ottobre 2026, seconda parte) ----------------------------

def _fake_gemini(monkeypatch, reply):
    import json as json_module

    from trovai_pipeline import feed_cleaner

    class FakeModels:
        def generate_content(self, **_):
            return type("Response", (), {"text": json_module.dumps(reply), "usage_metadata": None})()

    class FakeClient:
        def __init__(self, **_):
            self.models = FakeModels()

    monkeypatch.setattr(feed_cleaner.genai, "Client", FakeClient)
    return feed_cleaner


def test_brand_name_is_not_gender_evidence(make_row):
    from trovai_pipeline.feed_cleaner import verified_gemini_value

    product = clean_row(make_row(title="Selected Homme Pantalone Straight Nero", brand="Selected Homme",
                                 description="Pantalone dritto in lana", gender="", product_type=""))
    assert product.gender is None
    answer = {"value": "uomo", "evidence": "Selected Homme", "certainty": "alta"}
    assert verified_gemini_value("gender", answer, product) is None


def test_gender_initials_learned_within_brand(make_row):
    from trovai_pipeline.feed_cleaner import harmonize_gender_initials

    known = clean_row(make_row(title="UGG Classic Mini M Chestnut", brand="UGG", description="", gender="", product_type=""))
    unknown = clean_row(make_row(title="UGG Tasman M Black", brand="UGG", description="", gender="", product_type=""))
    other_brand = clean_row(make_row(title="Hunter Original M Black", brand="Hunter", description="", gender="", product_type=""))
    known.gender = "uomo"
    assert harmonize_gender_initials([known, unknown, other_brand]) == 1
    assert (unknown.gender, other_brand.gender) == ("uomo", None)


def test_gender_initials_need_agreement(make_row):
    from trovai_pipeline.feed_cleaner import harmonize_gender_initials

    first = clean_row(make_row(title="UGG Classic M Chestnut", brand="UGG", description="", gender="", product_type=""))
    second = clean_row(make_row(title="UGG Mini M Sand", brand="UGG", description="", gender="", product_type=""))
    unknown = clean_row(make_row(title="UGG Tasman M Black", brand="UGG", description="", gender="", product_type=""))
    first.gender, second.gender = "uomo", "donna"
    assert harmonize_gender_initials([first, second, unknown]) == 0
    assert unknown.gender is None


@pytest.mark.parametrize("title", ["Sprayground Trolley Carry-On Pattern", "Eastpak Valigia Transit'R", "Samsonite Suitcase Spinner 55"])
def test_suitcases_are_accessories(make_row, title):
    product = clean_row(make_row(title=title, brand=title.split()[0], description="", product_type=""))
    assert (product.product_type, product.sottocategoria) == ("accessori", "valigie")


@pytest.mark.parametrize("name, source, subcategory, expected", [
    ("Backpack Moneybear", "Sprayground Backpack Moneybear", "zaini", "Zaino Moneybear"),
    ("Boots Original Gloss", "Hunter Boots Original Gloss", "stivali", "Stivali Original Gloss"),
    ("Boat Authentic", "Timberland Scarpa Boat Authentic", "scarpe da barca", "Scarpe da barca Authentic"),
    ("Tall Boots Original", "Hunter Tall Boots Original", "stivali", "Stivali Tall Boots Original"),  # nome composto
    ("Duffle Bag Embossed", "Sprayground Duffle Bag Embossed", "borse", "Borsa Duffle Bag Embossed"),
    ("Beanie Lowell", "Sebago Beanie Lowell", "cappelli", "Cappello Beanie Lowell"),  # sottotipo, non traduzione
    ("Backpack", "Sprayground Backpack", "zaini", "Zaino Backpack"),  # nessun'altra parola: il nome resta
])
def test_display_title_drops_english_translation_of_the_garment(name, source, subcategory, expected):
    from trovai_pipeline.normalized_catalog import display_title

    assert display_title(name, source, subcategory) == expected


@pytest.mark.parametrize("raw, brand, expected", [
    ("Selected Homme Pantalone Straight Terry Wool Blend Nero", "selected homme", "Pantalone Straight Terry"),
    ("Superga Sneakers 2432 Works Elephant Tumbled Leather Umber", "superga", "Sneakers 2432 Works Elephant Umber"),
    ("Birkenstock Ciabatta Lutry Premium Natural Leather Roast", "birkenstock", "Ciabatta Lutry Premium Roast"),
])
def test_material_adjectives_leave_with_the_material(raw, brand, expected):
    assert clean_display_title(raw, brand=brand) == expected


def test_gemini_corrects_title_color_with_title_evidence(make_row, monkeypatch):
    product = clean_row(make_row(title="Sprayground Backpack Gold Tooth Shadow", brand="Sprayground",
                                 description="Zaino", color="", product_type=""))
    assert product.color == "giallo"
    feed_cleaner = _fake_gemini(monkeypatch, [{
        "hash": product.content_hash,
        "color": {"value": "nero", "evidence": "Shadow", "certainty": "alta"},
    }])
    fields = feed_cleaner.enrich_with_gemini([product], "chiave", "modello")[product.content_hash]
    product.apply_enrichment(fields)
    assert product.color == "nero"


def test_gemini_cannot_override_title_color_from_description(make_row, monkeypatch):
    product = clean_row(make_row(title="Sprayground Duffle Bag Embossed Gold Tooth", brand="Sprayground",
                                 description="Borsa da viaggio con zip nera", color="", product_type=""))
    feed_cleaner = _fake_gemini(monkeypatch, [{
        "hash": product.content_hash,
        "color": {"value": "nero", "evidence": "zip nera", "certainty": "alta"},
    }])
    product.apply_enrichment(feed_cleaner.enrich_with_gemini([product], "chiave", "modello")[product.content_hash])
    assert product.color == "giallo"


def test_feed_color_column_is_never_overridden(make_row, monkeypatch):
    product = clean_row(make_row(title="Sprayground Duffle Bag Blacked Out", brand="Sprayground",
                                 description="", color="Gold", product_type=""))
    feed_cleaner = _fake_gemini(monkeypatch, [{
        "hash": product.content_hash,
        "color": {"value": "nero", "evidence": "Blacked Out", "certainty": "alta"},
    }])
    product.apply_enrichment(feed_cleaner.enrich_with_gemini([product], "chiave", "modello")[product.content_hash])
    assert product.color == "giallo"


@pytest.mark.parametrize("title, expected", [
    ("Sprayground Duffle Bag Embossed Gold Tooth Blacked Out", "nero"),  # la colorazione e' in fondo
    ("Red Wing Iron Ranger Black", "nero"),
    ("Nike Air Force Black Gold", "nero"),  # nel gruppo finale conta il primo
    ("Sprayground Backpack Sharks In Paris Check Brown", "marrone"),
    ("A.Kjaerbede Occhiale da Sole Fame Demi Tortoise", "marrone"),
    ("Alpha Industries Bomber CWU-45/P D-Tec Hood Dark Olive", "verde"),
])
def test_title_color_is_the_final_colorway(make_row, title, expected):
    assert clean_row(make_row(title=title, brand=title.split()[0], description="", color="", product_type="")).color == expected


@pytest.mark.parametrize("title, subcategory", [
    ("A.Kjaerbede Occhiale da Sole Fame Demi Tortoise", "occhiali"),
    ("Sprayground Backpack Moneybear", "zaini"),
    ("Sprayground Wallet Disappearing Shark", "portafogli"),
])
def test_items_without_sizes_are_one_size(make_row, title, subcategory):
    product = clean_row(make_row(title=title, brand=title.split()[0], description="", size="", product_type=""))
    assert (product.sottocategoria, product.size) == (subcategory, "taglia unica")


@pytest.mark.parametrize("name, source, subcategory, expected", [
    ("Pantalone Sartoriale Relax Fit", "Mood Pantalone Sartoriale Relax Fit Blu", "pantaloni", "Pantalone Sartoriale Relax Fit"),
    ("Pantaloni Double Pleated", "Dunst Pantaloni Double Pleated", "pantaloni", "Pantaloni Double Pleated"),
    ("Giaccia Puff Storm", "Iuter Giaccia Puff Storm", "giacche", "Giacca Puff Storm"),  # refuso: forma standard
    ("Stivaletti Heritage", "UGG Stivaletti Heritage", "stivali", "Stivali Heritage"),
    ("bomber cwu-45/p d-tec hood", "Alpha Industries Bomber CWU-45/P D-Tec Hood", "giacche", "Giacca Bomber CWU-45/P D-Tec Hood"),
])
def test_display_title_keeps_merchant_noun_number_and_casing(name, source, subcategory, expected):
    from trovai_pipeline.normalized_catalog import display_title

    assert display_title(name, source, subcategory) == expected


def test_garment_subtype_is_kept_in_model_name():
    from trovai_pipeline.feed_cleaner import protect_model_words

    assert protect_model_words("cwu 45 heritage", "Bomber CWU 45 HERITAGE") == "Bomber CWU 45 HERITAGE"
    assert protect_model_words("isak knit", "Maglione Isak Knit") == "isak knit"  # nome italiano: lo rimette il titolo


@pytest.mark.parametrize("text, color, expected", [
    ("Bordeaux", "rosso", ("bordeaux", "scuro")),
    ("Burgundy", "rosso", ("bordeaux", "scuro")),
    ("Navy/Red", "blu", ("navy", "scuro")),
    ("Light Navy", "blu", ("navy", "chiaro")),
    ("Dark Brown", "marrone", (None, "scuro")),
    ("blu scuro", "blu", (None, "scuro")),
    ("Celeste", "blu", ("azzurro", "chiaro")),
    ("Rosso", "rosso", (None, None)),
    # Il nome deve indicare proprio il colore del prodotto.
    ("Navy/Red", "rosso", (None, None)),
    (None, "rosso", (None, None)),
])
def test_feed_color_shade(text, color, expected):
    from trovai_pipeline.feed_cleaner import feed_color_shade

    assert feed_color_shade(text, color) == expected


def test_clean_row_keeps_the_shade_name_of_the_feed_color(make_row):
    product = clean_row(make_row(title="Felpa Logo", colour="Bordeaux"))
    assert (product.color, product.color_name, product.color_shade) == ("rosso", "bordeaux", "scuro")
    # Un colore citato solo nella descrizione non da' la sfumatura.
    plain = clean_row(make_row(title="Felpa Logo", description="Felpa con dettagli bordeaux"))
    assert plain.color_name is None and plain.color_shade is None
