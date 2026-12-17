// Logo: colore del logo come filtro a parte (quelli di cui non si vede il colore con un pulsante in
// fondo) e grandezza incerta dopo quella sicura. SQL contro un vero PostgreSQL (TROVAI_TEST_DATABASE_URL).
import assert from "node:assert/strict";
import { after, before, test } from "node:test";

import pg from "pg";

import { colorsInQuery } from "../src/lib/colors.ts";
import { buildCatalogQuery, buildSimilarityQuery } from "../src/lib/server/catalog-query.ts";
import { graphicCardWarning, graphicNote, graphicSureLevel, logoSizeLevel, logoSizeNote } from "../src/lib/server/features.ts";
import { buildPrompt, printPrompt } from "../src/lib/server/gemini-prompt.ts";
import { compilePrintTree } from "../src/lib/server/prints.ts";
import {
  logoColorLabel, logoColorsInQuery, logoTechniqueInQuery, logoTechniqueLabel, withLogoColors, withLogoTechnique,
  withoutLogoColors,
} from "../src/lib/server/logo-colors.ts";
import { techniqueOf } from "../src/lib/server/prints.ts";
import { pickWidenOffers, widenOffers } from "../src/lib/server/widen-offers.ts";

test("colore del logo nella domanda: non e' il colore del capo", () => {
  assert.deepEqual(logoColorsInQuery("felpa nera con logo bianco"), ["bianco"]);
  assert.deepEqual(logoColorsInQuery("t-shirt con logo bianco e rosso"), ["bianco", "rosso"]);
  assert.deepEqual(logoColorsInQuery("felpa con logo grande di colore nero"), ["nero"]);
  assert.deepEqual(logoColorsInQuery("felpa bianca con logo"), []);
  assert.deepEqual(logoColorsInQuery("felpa con logo e cappuccio rosso"), []);
  assert.equal(withoutLogoColors("felpa nera con logo bianco"), "felpa nera con logo");
  assert.deepEqual(colorsInQuery(withoutLogoColors("felpa nera con logo bianco")).colors, ["nero"]);
});

test("filtri: il colore del logo esce dai colori del capo, se non e' detto anche per il capo", () => {
  // Gemini ha messo anche il bianco tra i colori della felpa.
  const f = withLogoColors("felpa nera con logo bianco", { color: "nero, bianco", color_logic: "AND", search_keywords: "felpa bianco" }, ["nero"]);
  assert.equal(f.logo_colors, "bianco");
  assert.equal(f.color, "nero");
  assert.equal(f.color_logic, null);
  assert.equal(f.search_keywords, "felpa");
  // Bianca con logo bianco: il bianco vale per tutti e due.
  assert.equal(withLogoColors("felpa bianca con logo bianco", { color: "bianco" }, ["bianco"]).color, "bianco");
  // Colore del logo solo da Gemini, in inglese: nei nomi del catalogo.
  assert.equal(withLogoColors("felpa con logo", { logo_colors: "White" }, []).logo_colors, "bianco");
  // Il pulsante non resta acceso da una domanda all'altra.
  assert.equal(withLogoColors("felpa", { logo_color_unknown: true }, []).logo_color_unknown, null);
  assert.equal(logoColorLabel({ logo_colors: "bianco, rosso" }), "con logo bianco e rosso");
  const prompt = buildPrompt("felpa nera con logo bianco", "", { productTypes: [], subcategories: [], typeOfSubcategory: {},
    colors: ["bianco", "nero"], materials: [] });
  assert.match(prompt, /logo_colors "bianco"/);
  const prints = printPrompt(compilePrintTree([{ key: "cavallo", parent: null, synonyms: [] }]));
  assert.match(prints, /Colori del disegno .* NON sono colori del capo/);
  assert.match(prints, /logo_colors, mai in color/);
});

test("pulsante in fondo: gli altri articoli di cui non vediamo il colore del logo, sempre se ce ne sono", () => {
  const offers = widenOffers({ sottocategoria: "felpe", logo_colors: "bianco", max_price: 50, color: "nero, rosso", color_logic: "AND" });
  const logo = offers.find((o) => o.kind === "logo_colore");
  assert.ok(logo.always);
  assert.match(logo.question, /non vediamo il colore del logo/);
  assert.deepEqual([logo.filters.logo_colors, logo.filters.logo_color_unknown, logo.filters.max_price], [null, true, 50]);
  // Oltre al massimo di 2 proposte.
  const added = offers.map((o) => (o.kind === "logo_colore" ? 1 : 10));
  const shown = pickWidenOffers(offers, added).map((o) => o.kind);
  assert.equal(shown.length, 3);
  assert.ok(shown.includes("logo_colore"));
  // Nessun prodotto senza colore: niente pulsante.
  assert.ok(!pickWidenOffers(offers, offers.map((o) => (o.kind === "logo_colore" ? 0 : 10))).some((o) => o.kind === "logo_colore"));
});

test("grandezza del logo: prima la grandezza giusta, poi gli articoli dove non conta, con l'avviso", () => {
  const wanted = ["logo grande"];
  assert.equal(logoSizeLevel({ "con logo": "alta", "logo grande": "alta" }, wanted), 2);
  assert.equal(logoSizeLevel({ "con logo": "alta", "logo grande": "neutra" }, wanted), 1);
  assert.equal(logoSizeLevel({ "con logo": "alta", "logo standard": "alta" }, ["logo standard"]), 2);
  assert.equal(logoSizeLevel({}, wanted), 2, "catalogo senza confidenza");
  assert.equal(logoSizeLevel({ "con logo": "alta" }, ["con logo"]), 2);
  assert.match(logoSizeNote([2, 1], wanted), /Dopo gli articoli con il logo grande trovi quelli dove la grandezza del logo non conta/);
  assert.match(logoSizeNote([1], ["logo standard"]), /la grandezza del logo non conta/);
  assert.equal(logoSizeNote([2, 2], wanted), undefined);
});

test("vettori: il ritaglio della grafica solo con lo stesso modello e le stesse dimensioni, e se c'e'", () => {
  const vector = Array(1536).fill(0);
  const withCrop = buildSimilarityQuery([1], vector, true, true).sql;
  assert.match(withCrop, /print\.image_embedding_model = \? AND print\.image_embedding_dimensions = \?/);
  assert.match(withCrop, /AS print_image_similarity/);
  assert.match(buildSimilarityQuery([1], vector, true, false).sql, /NULL::float AS print_image_similarity/);
});

const url = process.env.TROVAI_TEST_DATABASE_URL;
const client = url ? new pg.Client({ connectionString: url }) : null;
const options = { skip: !url && "TROVAI_TEST_DATABASE_URL non impostata" };

before(async () => {
  if (!client) return;
  await client.connect();
  await client.query(`CREATE TEMP TABLE catalog_search (
    id int, sku text, title text, description text, brand text, product_type text, sottocategoria text,
    gender text, age_group text, color text, size text, material text, price numeric, sale_price numeric,
    availability int, condizione text, merchant text, image_link text, merchant_deep_link text,
    advertiser_id int, merchant_product_id text, aw_deep_link text, currency text, source text,
    source_updated_at timestamptz, search_colors text[], visual_colors text[], visual_gender_hint text, shade text,
    color_name text, uncertain_colors text[], disputed_colors text[], features text[])`);
  await client.query("CREATE TEMP TABLE catalog_product_logos (id int, product_id int, colori text[], colore_controllo text, tecnica text)");
  // 1: logo grande bianco. 2: logo piccolo nero. 3: logo che non si vede (grandezza e colore non letti).
  // 4: scarpa (grandezza neutra: la vista da' tutte e tre) con logo bianco e rosso. 5: niente logo.
  // 6: logo standard bianco secondo Gemini, smentito dal controllo sul ritaglio.
  const rows = [
    [1, ["con logo", "logo grande"]], [2, ["con logo", "logo piccolo"]], [3, ["con logo"]],
    [4, ["con logo", "logo piccolo", "logo standard", "logo grande"]], [5, []], [6, ["con logo", "logo standard"]],
    // 7: logo detto solo dal negozio ("logo ricamato"): nessuna tecnica letta, il capo e' ricamato.
    [7, ["con logo", "ricamato"]],
  ];
  for (const [id, features] of rows) {
    await client.query(`INSERT INTO catalog_search (id, title, price, availability, search_colors, visual_colors, features)
      VALUES ($1, 'Felpa', 50, 1, '{}', '{}', $2)`, [id, features]);
  }
  await client.query(`INSERT INTO catalog_product_logos VALUES (10, 1, '{bianco}', 'confermato', 'ricamata'), (20, 2, '{nero}', NULL, 'stampata'),
    (30, 3, '{}', NULL, NULL), (40, 4, '{bianco,rosso}', NULL, NULL), (60, 6, '{bianco}', 'incerto', NULL), (70, 7, '{}', NULL, NULL)`);
});

after(async () => { if (client) await client.end(); });

async function ids(filters, logos = true) {
  const { sql, params } = buildCatalogQuery(filters, 50, 0, { logos });
  let index = 0;
  const result = await client.query(sql.replace(/\?/g, () => `$${++index}`), params);
  return result.rows.map((r) => r.id).sort((a, b) => a - b);
}

test("SQL: logo grande, standard o piccolo = quella grandezza o neutro; mai il logo che non si vede", options, async () => {
  assert.deepEqual(await ids({ required_features: "logo grande" }), [1, 4]);
  assert.deepEqual(await ids({ required_features: "logo standard" }), [4, 6]);
  assert.deepEqual(await ids({ required_features: "logo piccolo" }), [2, 4]);
  assert.deepEqual(await ids({ required_features: "con logo" }), [1, 2, 3, 4, 6, 7]);
});

test("SQL: colore del logo; il pulsante mostra i loghi di colore non letto", options, async () => {
  // Il 6 ha il bianco smentito dal ritaglio: esce solo dal pulsante.
  assert.deepEqual(await ids({ logo_colors: "bianco" }), [1, 4]);
  assert.deepEqual(await ids({ logo_colors: "bianco, rosso" }), [4]);
  assert.deepEqual(await ids({ logo_colors: "bianco", required_features: "logo grande" }), [1, 4]);
  assert.deepEqual(await ids({ logo_color_unknown: true }), [3, 6, 7]);
  // Catalogo senza la tabella dei loghi: basta un logo.
  assert.deepEqual(await ids({ logo_colors: "bianco" }, false), [1, 2, 3, 4, 6, 7]);
});

test("tecnica del logo: ricamato, stampato, applicato, lavorato a maglia (jacquard)", () => {
  assert.equal(logoTechniqueInQuery("felpa con logo ricamato"), "ricamata");
  assert.equal(logoTechniqueInQuery("felpa con il ricamo del logo"), "ricamata");
  assert.equal(logoTechniqueInQuery("felpa con logo jacquard"), "tessuta");
  assert.equal(logoTechniqueInQuery("maglione con logo lavorato a maglia"), "tessuta");
  assert.equal(logoTechniqueInQuery("felpa con logo grande stampato"), "stampata");
  // Il capo ricamato con un logo: la tecnica e' del capo, non del logo.
  assert.equal(logoTechniqueInQuery("felpa ricamata con logo"), null);
  assert.equal(techniqueOf("intarsiato"), "tessuta");
  // La voce del capo accesa dalla stessa parola non serve piu': filtra il logo.
  const f = withLogoTechnique("felpa con logo jacquard", { required_features: "jacquard, con logo" });
  assert.deepEqual([f.logo_technique, f.required_features], ["tessuta", "con logo"]);
  const g = withLogoTechnique("felpa con logo", { logo_technique: "ricamato", required_features: "ricamato" });
  assert.deepEqual([g.logo_technique, g.required_features], ["ricamata", "con logo"]);
  assert.equal(withLogoTechnique("felpa", { logo_technique: "boh" }).logo_technique, null);
  assert.equal(logoTechniqueLabel({ logo_technique: "tessuta" }), "con logo lavorato a maglia");
  const offer = widenOffers({ sottocategoria: "felpe", logo_technique: "ricamata" }).find((o) => o.kind === "logo_tecnica");
  assert.equal(offer.filters.logo_technique, null);
});

test("SQL: tecnica del logo (letta nella foto, o detta dal negozio con la voce del capo)", options, async () => {
  assert.deepEqual(await ids({ logo_technique: "ricamata" }), [1, 7]);
  assert.deepEqual(await ids({ logo_technique: "stampata" }), [2]);
  assert.deepEqual(await ids({ logo_technique: "tessuta" }), []);
  // Catalogo senza la tabella dei loghi: basta la voce del capo.
  assert.deepEqual(await ids({ logo_technique: "ricamata" }, false), [7]);
});

test("logo in rilievo o inciso: tecnica impressa", () => {
  assert.equal(logoTechniqueInQuery("scarpe con logo in rilievo"), "impressa");
  assert.equal(logoTechniqueInQuery("cintura con logo inciso"), "impressa");
  assert.equal(logoTechniqueLabel({ logo_technique: "impressa" }), "con logo in rilievo o inciso");
  assert.deepEqual(withLogoTechnique("cintura col logo goffrato", {}).logo_technique, "impressa");
});


test("logo o stampa: prima negozio e foto, poi solo foto, in fondo solo negozio, con avviso nel punto giusto", () => {
  const both = { "con logo": "testo e foto" };
  const photo = { "con logo": "alta" };
  const written = { "con logo": "non in foto" };
  assert.equal(graphicSureLevel(both, ["con logo"]), 2);
  assert.equal(graphicSureLevel(photo, ["con logo"]), 1);
  assert.equal(graphicSureLevel(written, ["con logo"]), 0);
  assert.equal(graphicSureLevel(written, ["impermeabile"]), 2, "non chiesto: non conta");
  assert.equal(graphicSureLevel({}, ["con stampa"]), 2, "catalogo senza confidenza");
  // Sulla scheda del prodotto: solo per quelli scritti dal negozio.
  assert.equal(graphicCardWarning(written, ["con logo"]), "Logo non visibile nella foto: lo scrive il negozio");
  assert.equal(graphicCardWarning({ "con applicazioni": "non in foto" }, ["con applicazioni"]),
    "Applicazioni non visibili nella foto: li scrive il negozio");
  assert.equal(graphicCardWarning(both, ["con logo"]), undefined);
  // Lista mista: titolo di sezione prima del primo prodotto scritto solo dal negozio, nessuna nota sopra.
  assert.deepEqual(graphicNote([both, photo, written, written], ["con logo"]), {
    section: "Da qui il negozio scrive che c'è il logo, ma nella foto non si vede: controlla la scheda prima di acquistare.",
    first: 2,
  });
  // Tutti scritti solo dal negozio: una nota sopra i risultati.
  assert.deepEqual(graphicNote([written], ["con logo"]), {
    note: "Per questi articoli il negozio scrive che c'è il logo, ma nella foto non si vede: controlla la scheda prima di acquistare.",
  });
  assert.deepEqual(graphicNote([both, photo], ["con logo"]), {});
});
