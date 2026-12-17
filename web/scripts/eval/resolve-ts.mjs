// Il codice del sito importa i moduli senza estensione ("./gemini"), come vuole Next.js.
// Node da solo non li trova: questo hook prova ad aggiungere ".ts".
export async function resolve(specifier, context, nextResolve) {
  try {
    return await nextResolve(specifier, context);
  } catch (error) {
    const relative = specifier.startsWith("./") || specifier.startsWith("../");
    if (relative && !/\.[cm]?[jt]s$/.test(specifier)) {
      for (const candidate of [`${specifier}.ts`, `${specifier}/index.ts`]) {
        try {
          return await nextResolve(candidate, context);
        } catch {
          // prova il successivo
        }
      }
    }
    throw error;
  }
}
