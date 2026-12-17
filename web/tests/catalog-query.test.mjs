// Filtri SQL sui colori contro un vero PostgreSQL (TROVAI_TEST_DATABASE_URL), come la pipeline.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";

import pg from "pg";

import { buildCatalogQuery, buildCatalogWordsQuery } from "../src/lib/server/catalog-query.ts";

const url = process.env.TROVAI_TEST_DATABASE_URL;
const client = url ? new pg.Client({ connectionString: url }) : null;

before(async () => {
  if (!client) return;
  await client.connect();
  // Tabella temporanea con le stesse colonne della vista: copre solo questa sessione.
  await client.query(`CREATE TEMP TABLE catalog_search (
    id int, sku text, title text, description text, brand text, product_type text, sottocategoria text,
    gender text, age_group text, color text, size text, material text, price numeric, sale_price numeric,
    availability int, condizione text, merchant text, image_link text, merchant_deep_link text,
    advertiser_id int, merchant_product_id text, aw_deep_link text, currency text, source text,
    source_updated_at timestamptz, search_colors text[], visual_colors text[], visual_gender_hint text, shade text, color_name text, uncertain_colors text[], disputed_colors text[])`);
  const rows = [
    // id, colore del feed, colori di ricerca, colori visibili nella foto
    [1, "nero", ["blu"], ["blu"]],            // la foto ha corretto il feed
    [2, "beige", ["beige", "verde"], ["verde"]], // caso ambiguo: entrambi
    [3, "beige", ["beige"], ["beige"]],
    [4, "marrone", ["marrone"], ["marrone"]],
    [5, "bianco", ["bianco"], ["bianco", "nero"]], // nero solo come colore secondario
    [6, "nero", ["nero"], []],
    [7, null, [], ["marrone", "nero"]],         // nessun colore confermato: la foto vede marrone
  ];
  for (const [id, color, search, visual] of rows) {
    await client.query(
      `INSERT INTO catalog_search (id, title, color, price, availability, search_colors, visual_colors)
       VALUES ($1, 'Felpa', $2, 50, 1, $3, $4)`, [id, color, search, visual]);
  }
});

after(async () => { if (client) await client.end(); });

async function ids(filters) {
  const { sql, params } = buildCatalogQuery(filters, 50, 0);
  let index = 0;
  const result = await client.query(sql.replace(/\?/g, () => `$${++index}`), params);
  return result.rows.map((r) => r.id).sort((a, b) => a - b);
}

const options = { skip: !url && "TROVAI_TEST_DATABASE_URL non impostata" };

test("vale il colore corretto dalla foto, non quello sbagliato del feed", options, async () => {
  assert.deepEqual(await ids({ color: "blu" }), [1]);
  assert.deepEqual(await ids({ color: "nera" }), [6]);
});

test("caso ambiguo: il prodotto esce per entrambi i colori", options, async () => {
  assert.deepEqual(await ids({ color: "verde" }), [2]);
  assert.ok((await ids({ color: "beige" })).includes(2));
});

test("colori simili: chi cerca marrone non vede i beige, nemmeno in fondo", options, async () => {
  assert.deepEqual(await ids({ color: "marrone" }), [4, 7]);
});

test("senza colore confermato vale il colore principale della foto, mai i secondari", options, async () => {
  assert.ok((await ids({ color: "marrone" })).includes(7));
  assert.ok(!(await ids({ color: "nero" })).includes(7));
  assert.ok(!(await ids({ excluded_color: "marrone" })).includes(7));
});

test("piu' colori insieme: contano anche i colori visibili nella foto", options, async () => {
  assert.deepEqual(await ids({ color: "bianco, nero", color_logic: "AND" }), [5]);
});

test("colore escluso: vale il colore di ricerca", options, async () => {
  assert.deepEqual(await ids({ excluded_color: "nero" }), [1, 2, 3, 4, 5, 7]);
});

test("colori principali e secondari: SQL con e senza le colonne nuove", async () => {
  const { buildCatalogQuery } = await import("../src/lib/server/catalog-query.ts");
  const withRoles = buildCatalogQuery({ color: "nero" }, 18, 0, { colorRoles: true });
  assert.match(withRoles.sql, /\? = ANY\(principal_colors\)/);
  assert.match(withRoles.sql, /principal_colors AS principal_colors, secondary_colors AS secondary_colors/);
  // "e": tutti presenti (principali o secondari) e almeno uno principale.
  const both = buildCatalogQuery({ color: "blu, nero", color_logic: "AND" }, 18, 0, { colorRoles: true });
  assert.match(both.sql, /\|\| secondary_colors\)/);
  assert.match(both.sql, /principal_colors END\) && \?::text\[\]/);
  // Ruoli espliciti e colori secondari.
  assert.doesNotMatch(buildCatalogQuery({ color: "nero", color_role: "principale" }, 18, 0, { colorRoles: true }).sql, /secondary_colors\)/);
  assert.match(buildCatalogQuery({ secondary_color: "nero" }, 18, 0, { colorRoles: true }).sql, /\? = ANY\(secondary_colors\)/);
  // Catalogo non aggiornato: colori di ricerca e colori della foto dopo il primo.
  assert.match(buildCatalogQuery({ color: "nero" }, 18, 0).sql, /\? = ANY\(search_colors\)/);
});

test("parole del catalogo: titoli e marche, le corte solo intere", options, async () => {
  await client.query("INSERT INTO catalog_search (id, title, brand, availability) VALUES (90, 'Cappello Beanie Lowell', 'Sebago', 1), (91, 'Jeans 578 Baggy', 'Levis', 1), (92, 'Kinvara', 'Saucony', 0)");
  const { sql, params } = buildCatalogWordsQuery(["lowell", "low", "levi", "578", "sposa", "kinvara", "seba", "x-y"]);
  let index = 0;
  const found = (await client.query(sql.replace(/\?/g, () => `$${++index}`), params)).rows.map((r) => r.word).sort();
  // "low" non e' "Lowell"; un prodotto non disponibile non conta; "x-y" non e' una parola pulita.
  assert.deepEqual(found, ["578", "levi", "lowell", "seba"]);
  await client.query("DELETE FROM catalog_search WHERE id >= 90");
});

test("esclusioni: marca, materiale, sottocategoria, genere, negozio, piu' colori", options, async () => {
  await client.query(`INSERT INTO catalog_search (id, title, brand, material, sottocategoria, gender, merchant, price, availability, search_colors, visual_colors) VALUES
    (80, 'Felpa Logo', 'Diesel', 'cotone', 'felpe', 'uomo', 'Zalando', 50, 1, '{nero}', '{nero}'),
    (81, 'Sneakers Run', 'Nike', 'pelle', 'sneakers', 'donna', 'Negozio A', 50, 1, '{marrone}', '{marrone}'),
    (82, 'Mocassino Dan', 'Sebago', NULL, 'mocassini', NULL, 'Negozio B', 50, 1, '{blu}', '{blu}')`);
  const only = async (filters) => (await ids(filters)).filter((id) => id >= 80);
  assert.deepEqual(await only({ excluded_brand: "Diesel" }), [81, 82]);
  assert.deepEqual(await only({ excluded_material: "pelle" }), [80, 82]);      // materiale non indicato: resta
  assert.deepEqual(await only({ excluded_sottocategoria: "sneakers, felpe" }), [82]);
  assert.deepEqual(await only({ excluded_gender: "donna" }), [80, 82]);        // genere non indicato: resta
  assert.deepEqual(await only({ excluded_merchant: "zalando" }), [81, 82]);
  assert.deepEqual(await only({ excluded_color: "nero, marrone" }), [82]);
  assert.deepEqual(await only({ excluded_model: "run" }), [80, 82]);
  await client.query("DELETE FROM catalog_search WHERE id >= 80");
});
