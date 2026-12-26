// Misure della valutazione: modulo puro, testato in tests/eval-metrics.test.mjs.

export const TYPES = ["esatte", "attributi", "descrittive", "impossibili", "colori", "regole"];
export const TOP = 5;

/**
 * Esito di una domanda.
 * - precisione nei primi 5: attesi trovati nei primi 5 / min(5, numero di attesi)
 *   (1 = il meglio possibile anche quando gli attesi sono meno di 5);
 * - posizione del primo atteso (1 = primo), null se non compare tra i risultati;
 * - impossibili: corretto se l'app dice che non c'e': nessun prodotto, oppure solo
 *   alternative dichiarate come tali (`alternatives`: nessun prodotto ha le
 *   caratteristiche richieste e il messaggio lo dice).
 */
export function scoreQuery(entry, resultSkus, alternatives = false) {
  if (entry.type === "colori") return scoreColorQuery(entry, resultSkus);
  if (entry.type === "regole") return scoreRuleQuery(entry, resultSkus);
  const expected = new Set(entry.expected ?? []);
  const top = resultSkus.slice(0, TOP);
  if (entry.type === "impossibili") {
    return { results: resultSkus.length, saysNone: resultSkus.length === 0 || alternatives, precision: null, firstRank: null };
  }
  const hits = top.filter((sku) => expected.has(sku)).length;
  const index = resultSkus.findIndex((sku) => expected.has(sku));
  return {
    results: resultSkus.length,
    saysNone: resultSkus.length === 0,
    precision: expected.size ? hits / Math.min(TOP, expected.size) : 0,
    firstRank: index >= 0 ? index + 1 : null,
  };
}

/**
 * Domande sui colori: conta l'insieme intero, non solo i primi 5.
 * - `expected`: i prodotti che devono uscire tutti (anche quelli in fondo);
 * - `last`: quelli che devono stare in fondo, dopo tutti gli altri attesi (colore solo
 *   secondario, contestato o incerto);
 * - mancanti: attesi che non escono; intrusi: prodotti usciti che non dovevano;
 * - ordine giusto: nessun prodotto di `last` sopra uno degli altri attesi.
 * Esatta = nessun mancante, nessun intruso, ordine giusto.
 */
export function scoreColorQuery(entry, resultSkus) {
  const expected = new Set(entry.expected ?? []);
  const last = new Set(entry.last ?? []);
  const missing = [...expected].filter((sku) => !resultSkus.includes(sku));
  const intruders = resultSkus.filter((sku) => !expected.has(sku));
  const lastPositions = resultSkus.map((sku, i) => (last.has(sku) ? i : -1)).filter((i) => i >= 0);
  const firstPositions = resultSkus.map((sku, i) => (expected.has(sku) && !last.has(sku) ? i : -1)).filter((i) => i >= 0);
  const orderOk = !lastPositions.length || !firstPositions.length || Math.min(...lastPositions) > Math.max(...firstPositions);
  const index = resultSkus.findIndex((sku) => expected.has(sku));
  const top = resultSkus.slice(0, TOP);
  return {
    results: resultSkus.length,
    saysNone: resultSkus.length === 0,
    precision: expected.size ? top.filter((sku) => expected.has(sku)).length / Math.min(TOP, expected.size) : 0,
    firstRank: index >= 0 ? index + 1 : null,
    missing, intruders, orderOk,
    exact: !missing.length && !intruders.length && orderOk,
  };
}

/**
 * Domande difficili sulle regole (grafiche, loghi, negazioni, frasi complesse): non serve conoscere tutti
 * i prodotti giusti del catalogo.
 * - `expected`: devono uscire tutti (in qualsiasi posizione);
 * - `vietati`: non devono uscire (intrusi);
 * - `last`: tra gli attesi, devono stare dopo gli altri attesi (es. il disegno piu' piccolo).
 * Esatta = nessun atteso mancante, nessun vietato, ordine giusto.
 */
export function scoreRuleQuery(entry, resultSkus) {
  const forbidden = new Set(entry.vietati ?? []);
  const base = scoreColorQuery({ ...entry }, resultSkus);
  const intruders = resultSkus.filter((sku) => forbidden.has(sku));
  return { ...base, intruders, exact: !base.missing.length && !intruders.length && base.orderOk };
}

/** Normalizza un titolo per il confronto: minuscole, spazi singoli. */
const titleKey = (value) => String(value ?? "").toLowerCase().replace(/\s+/g, " ").trim();

/**
 * Le domande possono indicare i prodotti con "titolo:<titolo>" invece dello SKU: si risolvono sul catalogo
 * (titolo uguale, altrimenti un solo titolo che lo contiene). Restituisce le domande con gli SKU e gli errori.
 */
export function resolveTitles(queries, catalog) {
  const errors = [];
  const byTitle = new Map();
  // Titolo pulito del catalogo e titolo originale del negozio (quello stampato dai report della pipeline).
  for (const row of catalog) {
    for (const title of new Set([row.title, row.source_title].filter(Boolean).map(titleKey))) {
      const skus = byTitle.get(title) ?? [];
      if (!skus.includes(row.sku)) byTitle.set(title, [...skus, row.sku]);
    }
  }
  const resolve = (q, ref) => {
    if (!String(ref).startsWith("titolo:")) return [ref];
    const wanted = titleKey(String(ref).slice("titolo:".length));
    const exact = byTitle.get(wanted);
    const found = exact ?? [...new Set([...byTitle.entries()].filter(([title]) => title.includes(wanted)).flatMap(([, skus]) => skus))];
    if (!found.length) errors.push(`${q.id}: nessun prodotto con titolo "${wanted}"`);
    else if (!exact && found.length > 1) errors.push(`${q.id}: piu' prodotti con titolo che contiene "${wanted}"`);
    return exact ? exact : found.slice(0, 1);
  };
  const out = queries.map((q) => ({
    ...q,
    ...(q.expected ? { expected: q.expected.flatMap((r) => resolve(q, r)) } : {}),
    ...(q.last ? { last: q.last.flatMap((r) => resolve(q, r)) } : {}),
    ...(q.vietati ? { vietati: q.vietati.flatMap((r) => resolve(q, r)) } : {}),
  }));
  return { queries: out, errors };
}

// Testo libero scritto da Gemini: cambia parole senza cambiare i filtri, non conta.
const FREE_TEXT = new Set(["semantic_query"]);

/** Valore confrontabile: senza vuoti, liste separate da virgola in ordine, minuscole. */
function comparable(value) {
  if (value == null || value === "" || (Array.isArray(value) && !value.length)) return undefined;
  if (Array.isArray(value)) return value.map(comparable);
  if (typeof value === "object") {
    const out = {};
    for (const key of Object.keys(value).sort()) {
      if (FREE_TEXT.has(key)) continue;
      const v = comparable(value[key]);
      if (v !== undefined) out[key] = v;
    }
    return Object.keys(out).length ? out : undefined;
  }
  if (typeof value === "string") {
    return value.split(",").map((v) => v.trim().toLowerCase()).filter(Boolean).sort().join(", ") || undefined;
  }
  return value;
}

/**
 * Stabilita': la stessa domanda fatta due volte. Diversa se cambiano i filtri (non il testo
 * libero di semantic_query) o i primi 5 prodotti. Restituisce i campi che cambiano.
 */
export function answerDifferences(first, second) {
  const a = comparable(first.filters ?? {}) ?? {};
  const b = comparable(second.filters ?? {}) ?? {};
  const fields = [...new Set([...Object.keys(a), ...Object.keys(b)])].sort()
    .filter((key) => JSON.stringify(a[key]) !== JSON.stringify(b[key]));
  const topA = (first.skus ?? []).slice(0, TOP);
  const topB = (second.skus ?? []).slice(0, TOP);
  if (JSON.stringify(topA) !== JSON.stringify(topB)) fields.push("primi 5");
  return fields;
}

const mean = (values) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : null);

/** Riepilogo per tipo di domanda. */
/**
 * Risposta sbagliata: risultati mostrati che non vanno bene. Non conta chi ha chiesto
 * di riprovare (Gemini non risponde e la domanda senza Gemini non si capisce).
 */
export function isWrong(row) {
  if (row.retry) return false;
  if (row.type === "impossibili") return !row.saysNone;
  if (row.type === "colori" || row.type === "regole") return !row.exact;
  return !row.firstRank || row.firstRank > TOP;
}

export function summarize(rows) {
  const summary = {};
  for (const type of [...TYPES, "totale"]) {
    const group = rows.filter((r) => type === "totale" || r.type === type);
    if (!group.length) continue;
    // Le domande sulle regole senza attesi (solo vietati) non hanno una posizione da misurare.
    const answerable = group.filter((r) => r.type !== "impossibili" && !(r.type === "regole" && !r.expected?.length));
    const impossible = group.filter((r) => r.type === "impossibili");
    const ranks = answerable.map((r) => r.firstRank);
    summary[type] = {
      domande: group.length,
      precisione_primi_5: mean(answerable.map((r) => r.precision)),
      atteso_nei_primi_5: answerable.length ? ranks.filter((r) => r != null && r <= TOP).length / answerable.length : null,
      posizione_media_primo_atteso: mean(ranks.filter((r) => r != null)),
      mrr: answerable.length ? mean(ranks.map((r) => (r ? 1 / r : 0))) : null,
      nessun_risultato_per_errore: answerable.filter((r) => r.saysNone).length,
      impossibili_corrette: impossible.length ? impossible.filter((r) => r.saysNone).length / impossible.length : null,
      senza_gemini: group.filter((r) => !r.gemini).length,
      con_vettori: group.filter((r) => r.vectors).length,
      rimandate: group.filter((r) => r.retry).length,
      sbagliate: group.filter(isWrong).length,
      // Solo se misurata (domanda fatta due volte): null altrimenti.
      instabili: group.some((r) => r.unstable != null) ? group.filter((r) => r.unstable?.length).length : null,
    };
    const rules = group.filter((r) => r.type === "regole");
    if (rules.length) {
      Object.assign(summary[type], {
        regole_esatte: rules.filter((r) => r.exact).length / rules.length,
        regole_mancanti: rules.reduce((n, r) => n + (r.missing?.length ?? 0), 0),
        regole_vietati_usciti: rules.reduce((n, r) => n + (r.intruders?.length ?? 0), 0),
      });
    }
    const colors = group.filter((r) => r.type === "colori");
    if (colors.length) {
      Object.assign(summary[type], {
        colori_esatte: colors.filter((r) => r.exact).length / colors.length,
        colori_mancanti: colors.reduce((n, r) => n + (r.missing?.length ?? 0), 0),
        colori_intrusi: colors.reduce((n, r) => n + (r.intruders?.length ?? 0), 0),
        colori_ordine_sbagliato: colors.filter((r) => r.orderOk === false).length,
      });
    }
  }
  return summary;
}

const pct = (v) => (v == null ? "-" : `${Math.round(v * 100)}%`);
const num = (v) => (v == null ? "-" : v.toFixed(2));

/** Tabella Markdown del riepilogo, con la differenza rispetto alla versione precedente. */
export function summaryTable(summary, previous) {
  const delta = (type, key, format) => {
    const before = previous?.[type]?.[key];
    const now = summary[type]?.[key];
    if (before == null || now == null || before === now) return "";
    const diff = now - before;
    return ` (${diff > 0 ? "+" : ""}${format === pct ? `${Math.round(diff * 100)} pt` : diff.toFixed(2)})`;
  };
  const lines = [
    "| Tipo | Domande | Precisione primi 5 | Atteso nei primi 5 | Posizione media 1° atteso | MRR | Vuoti per errore | Impossibili corrette | Senza Gemini | Con vettori | Rimandate (riprova) | Sbagliate | Instabili |",
    "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
  ];
  for (const [type, s] of Object.entries(summary)) {
    lines.push(`| ${type} | ${s.domande} | ${pct(s.precisione_primi_5)}${delta(type, "precisione_primi_5", pct)} | ` +
      `${pct(s.atteso_nei_primi_5)}${delta(type, "atteso_nei_primi_5", pct)} | ${num(s.posizione_media_primo_atteso)} | ` +
      `${num(s.mrr)}${delta(type, "mrr", num)} | ${s.nessun_risultato_per_errore} | ${pct(s.impossibili_corrette)}` +
      `${delta(type, "impossibili_corrette", pct)} | ${s.senza_gemini} | ${s.con_vettori ?? 0} | ${s.rimandate ?? 0} | ` +
      `${s.sbagliate ?? "-"}${delta(type, "sbagliate", (v) => String(v))} | ` +
      `${s.instabili ?? "-"}${delta(type, "instabili", (v) => String(v))} |`);
  }
  const colors = summary.colori;
  if (colors) {
    lines.push("", `Colori: ${pct(colors.colori_esatte)}${delta("colori", "colori_esatte", pct)} delle domande esatte · ` +
      `prodotti mancanti ${colors.colori_mancanti} · intrusi ${colors.colori_intrusi} · ordine sbagliato ${colors.colori_ordine_sbagliato}`);
  }
  const rules = summary.regole;
  if (rules) {
    lines.push("", `Regole: ${pct(rules.regole_esatte)}${delta("regole", "regole_esatte", pct)} delle domande giuste · ` +
      `attesi mancanti ${rules.regole_mancanti} · vietati usciti ${rules.regole_vietati_usciti}`);
  }
  return lines.join("\n");
}

/** Controlla il file delle domande: tipi validi, id unici, attesi presenti per le domande normali. */
export function validateQueries(queries, knownSkus) {
  const errors = [];
  const ids = new Set();
  for (const q of queries) {
    if (!q.id || ids.has(q.id)) errors.push(`id mancante o ripetuto: ${q.id}`);
    ids.add(q.id);
    if (!TYPES.includes(q.type)) errors.push(`${q.id}: tipo non valido ${q.type}`);
    if (!q.question) errors.push(`${q.id}: domanda vuota`);
    if (q.type === "impossibili" && q.expected?.length) errors.push(`${q.id}: un'impossibile non ha attesi`);
    if (q.type !== "impossibili" && !q.expected?.length && !(q.type === "regole" && q.vietati?.length)) {
      errors.push(`${q.id}: mancano gli attesi`);
    }
    for (const sku of q.last ?? []) if (!q.expected?.includes(sku)) errors.push(`${q.id}: ${sku} in fondo ma non tra gli attesi`);
    for (const sku of q.expected ?? []) if (knownSkus && !knownSkus.has(sku)) errors.push(`${q.id}: ${sku} non e' nel catalogo`);
    for (const sku of q.vietati ?? []) {
      if (knownSkus && !knownSkus.has(sku)) errors.push(`${q.id}: ${sku} non e' nel catalogo`);
      if (q.expected?.includes(sku)) errors.push(`${q.id}: ${sku} e' sia atteso sia vietato`);
    }
  }
  return errors;
}

/** Modello di vettori nel nome del file dei risultati: vuoto per quello di Gemini, il predefinito. */
export function vectorTag(model, photosOnly = false) {
  if (!model || (model.startsWith("gemini") && !photosOnly)) return "";
  return `_vettori-${model.toLowerCase().replace(/[^a-z0-9.]+/g, "-")}${photosOnly ? "-solo-foto" : ""}`;
}

/**
 * Risultato con cui confrontare: quello chiesto (`wanted`, con o senza .json), altrimenti l'ultimo con le
 * stesse domande e lo stesso modello di vettori. Il file chiesto deve esistere e avere le stesse domande.
 * @param {string[]} files
 * @param {{ setTag?: string, vectorsTag?: string, wanted?: string }} [options]
 */
export function baselineFile(files, { setTag = "", vectorsTag = "", wanted } = {}) {
  const tagOf = (file, prefix) => file.match(new RegExp(`${prefix}[a-z0-9.-]+?(?=_|\\.json$)`))?.[0] ?? "";
  const sameSet = files.filter((f) => f.endsWith(".json") && tagOf(f, "_domande-") === setTag);
  if (wanted) {
    const name = `${wanted.split(/[\\/]/).at(-1).replace(/\.(json|md)$/, "")}.json`;
    if (!files.includes(name)) throw new Error(`Risultato non trovato in scripts/eval/results/: ${name}`);
    if (!sameSet.includes(name)) throw new Error(`${name} e' di un altro insieme di domande: il confronto non avrebbe senso.`);
    return name;
  }
  return sameSet.filter((f) => tagOf(f, "_vettori-") === vectorsTag).sort().at(-1);
}
