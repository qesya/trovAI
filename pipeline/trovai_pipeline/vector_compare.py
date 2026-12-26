"""Confronto dei modelli di vettori per la produzione (passo 1.6).

TrovAI sara' usato anche da minorenni: in produzione niente Google, quindi i vettori vanno fatti
con un modello open-source ospitato da noi. Questo strumento prepara il confronto con l'eval,
senza toccare il catalogo di valutazione ne' il codice di produzione:

  copia   copia lo schema di valutazione (es. trovai_eval) in uno nuovo (es. trovai_eval_clipstral):
          stessi prodotti e stessi tag, cosi' nell'eval cambiano solo i vettori;
  calcola ricalcola nello schema copiato tutti i vettori con il modello scelto (foto, testo,
          descrizioni delle grafiche, ritagli delle grafiche);
  servi   piccolo servizio sul proprio computer che fa il vettore delle domande per il sito
          (IA_FORNITORE_VETTORI=locale nel .env.local del sito).

I vettori piu' corti delle colonne (1536) si salvano con zeri in fondo: la somiglianza coseno non
cambia. Si salvano sempre con il nome del modello e le dimensioni vere: il sito confronta solo
vettori dello stesso modello e delle stesse dimensioni.

Serve installare (solo per questo confronto): pip install -e ".\\pipeline[vettori-locali]"

Uso, dalla cartella principale con il .venv attivo:
  python -m trovai_pipeline.vector_compare copia --da trovai_eval --a trovai_eval_clipstral
  python -m trovai_pipeline.vector_compare calcola --schema trovai_eval_clipstral --modello clipstral
  python -m trovai_pipeline.vector_compare servi --modello clipstral
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Protocol

STORED_DIMENSIONS = 1536
SERVER_PORT = 8765


@dataclass(frozen=True)
class Candidate:
    key: str
    name: str          # embedding_model salvato nel database e usato dal sito (IA_MODELLO_VETTORI)
    repository: str    # Hugging Face
    dimensions: int    # dimensioni vere (IA_DIMENSIONI_VETTORI)
    kind: str          # come si carica
    revision: str | None = None  # versione fissa su Hugging Face


CANDIDATES: dict[str, Candidate] = {
    # Apache 2.0, testo multilingue e immagini nello stesso spazio (uscito il 30/11/2026).
    "clipstral": Candidate("clipstral", "mistral-multimodal-embed-1b", "mistralai/mistral-multimodal-embed-1B",
                           1024, "clipstral", "bfdaf7bd6fd65a1c3c5cbb3cecf884ce153751ff"),
    # Apache 2.0, multilingue, piu' piccolo e veloce.
    "siglip2": Candidate("siglip2", "siglip2-base-patch16-256", "google/siglip2-base-patch16-256", 768, "siglip"),
}


class Embedder(Protocol):
    name: str
    dimensions: int

    def embed_text(self, text: str) -> list[float]: ...

    def embed_image(self, data: bytes) -> list[float]: ...


def _normalized(values: Any) -> list[float]:
    vector = [float(v) for v in list(values)]
    norm = sum(v * v for v in vector) ** 0.5
    return [v / norm for v in vector] if norm else vector


def _image(data: bytes) -> Any:
    from PIL import Image

    return Image.open(io.BytesIO(data)).convert("RGB")


class ClipstralEmbedder:
    """Clipstral con transformers soltanto, come nella scheda del modello: sentence-transformers porta
    con se' scikit-learn, che Smart App Control di Windows blocca (e qui non serve)."""

    def __init__(self, candidate: Candidate):
        from transformers import AutoImageProcessor, AutoModel, AutoTokenizer

        self.name, self.dimensions = candidate.name, candidate.dimensions
        # Il modello porta il suo codice Python: versione fissa, quella controllata.
        options = {"trust_remote_code": True, "revision": candidate.revision}
        self._model = AutoModel.from_pretrained(candidate.repository, **options).float().eval()
        self._tokenizer = AutoTokenizer.from_pretrained(candidate.repository, **options)
        self._processor = AutoImageProcessor.from_pretrained(candidate.repository, **options)

    def embed_text(self, text: str) -> list[float]:
        import torch

        tokens = self._tokenizer([text], padding=True, return_tensors="pt")
        with torch.inference_mode():
            return _normalized(self._model.get_text_features(tokens.input_ids, tokens.attention_mask)[0])

    def embed_image(self, data: bytes) -> list[float]:
        import torch

        pixels = self._processor([_image(data)])["pixel_values"]
        with torch.inference_mode():
            return _normalized(self._model.get_image_features(pixels)[0])


def _pooled(output: Any) -> Any:
    """transformers 5 restituisce un oggetto con dentro il vettore, la 4 direttamente il vettore."""
    return getattr(output, "pooler_output", output)


class SiglipEmbedder:
    def __init__(self, candidate: Candidate):
        from transformers import AutoModel, AutoProcessor

        self.name, self.dimensions = candidate.name, candidate.dimensions
        self._model = AutoModel.from_pretrained(candidate.repository).eval()
        self._processor = AutoProcessor.from_pretrained(candidate.repository)

    def embed_text(self, text: str) -> list[float]:
        import torch

        # SigLIP e' addestrato su testi in minuscolo, lunghi al massimo 64 pezzi.
        inputs = self._processor(text=[text.lower()], padding="max_length", max_length=64,
                                 truncation=True, return_tensors="pt")
        with torch.no_grad():
            return _normalized(_pooled(self._model.get_text_features(**inputs))[0])

    def embed_image(self, data: bytes) -> list[float]:
        import torch

        inputs = self._processor(images=[_image(data)], return_tensors="pt")
        with torch.no_grad():
            return _normalized(_pooled(self._model.get_image_features(**inputs))[0])


def load_embedder(key: str) -> Embedder:
    candidate = CANDIDATES.get(key)
    if candidate is None:
        raise SystemExit(f"Modello sconosciuto: {key}. Scegli tra: {', '.join(CANDIDATES)}.")
    try:
        if candidate.kind == "clipstral":
            return ClipstralEmbedder(candidate)
        return SiglipEmbedder(candidate)
    except ImportError as exc:
        raise SystemExit("Mancano le librerie per i modelli locali: "
                         f"pip install -e pipeline[vettori-locali] ({exc})") from exc


def padded(vector: list[float], expected: int) -> str:
    """Vettore per la colonna vector(1536): controlla le dimensioni vere e aggiunge zeri in fondo."""
    if len(vector) != expected:
        raise ValueError(f"Vettore di {len(vector)} numeri, attesi {expected}.")
    if expected > STORED_DIMENSIONS:
        raise ValueError(f"Il modello da' {expected} numeri: le colonne ne hanno {STORED_DIMENSIONS}.")
    return "[" + ",".join(str(v) for v in [*vector, *[0.0] * (STORED_DIMENSIONS - expected)]) + "]"


# ---------------------------------------------------------------------------- copia dello schema

COPY_NOTE = "copia per il confronto dei vettori (passo 1.6) da "
_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


def _check_names(source: str, target: str) -> None:
    for name in (source, target):
        if not _NAME.match(name) or name in {"public", "pg_catalog", "information_schema"}:
            raise SystemExit(f"Nome di schema non valido: {name} (minuscole, cifre e _, mai 'public').")
    # Mai scrivere nello schema da copiare o in uno di produzione: la copia ha sempre un nome derivato.
    if not target.startswith(source + "_"):
        raise SystemExit(f"Lo schema nuovo deve chiamarsi {source}_<nome> (es. {source}_clipstral).")


def copy_schema(conn, source: str, target: str, *, replace: bool = False) -> dict[str, int]:
    """Copia tabelle (con i dati) e viste di ``source`` in ``target``. Lo schema di partenza si legge
    soltanto: niente scritture, nemmeno sui suoi contatori (la copia ha i suoi)."""
    _check_names(source, target)
    if not conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = ?", (source,)).fetchone():
        raise SystemExit(f"Lo schema {source} non esiste.")
    found = conn.execute("""
        SELECT obj_description(n.oid, 'pg_namespace'),
               (SELECT count(*) FROM pg_class c WHERE c.relnamespace = n.oid)
        FROM pg_namespace n WHERE n.nspname = ?
    """, (target,)).fetchone()
    if found:
        note, objects = str(found[0] or ""), int(found[1])
        if note.startswith(COPY_NOTE) and not replace:
            raise SystemExit(f"Lo schema {target} esiste gia': aggiungi --sostituisci per rifarlo da capo.")
        if objects and not note.startswith(COPY_NOTE):
            raise SystemExit(f"Lo schema {target} non e' una copia fatta da questo strumento: non lo cancello.")
        # Vuoto (creato dalla connessione) o una nostra copia da rifare.
        conn.execute(f'DROP SCHEMA "{target}" CASCADE')
    conn.execute(f'CREATE SCHEMA "{target}"')
    conn.execute(f"COMMENT ON SCHEMA \"{target}\" IS '{COPY_NOTE}{source}'")
    tables = [r[0] for r in conn.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = ? AND table_type = 'BASE TABLE' ORDER BY table_name
    """, (source,)).fetchall()]
    rows = 0
    for table in tables:
        conn.execute(f'CREATE TABLE "{target}"."{table}" (LIKE "{source}"."{table}" INCLUDING ALL)')
        columns = conn.execute("""
            SELECT column_name, column_default FROM information_schema.columns
            WHERE table_schema = ? AND table_name = ? AND is_generated = 'NEVER' ORDER BY ordinal_position
        """, (source, table)).fetchall()
        names = ", ".join(f'"{c[0]}"' for c in columns)
        rows += conn.execute(f'INSERT INTO "{target}"."{table}" ({names}) SELECT {names} FROM "{source}"."{table}"').rowcount
        # Contatori propri: i valori nuovi della copia non toccano quelli dello schema di partenza.
        for column, default in columns:
            if default and str(default).startswith("nextval("):
                sequence = f'"{target}"."{table}_{column}_seq"'
                conn.execute(f"CREATE SEQUENCE {sequence}")
                conn.execute(f'SELECT setval(\'{sequence}\', COALESCE((SELECT MAX("{column}") FROM "{target}"."{table}"), 0) + 1, false)')
                conn.execute(f'ALTER TABLE "{target}"."{table}" ALTER COLUMN "{column}" SET DEFAULT nextval(\'{sequence}\')')
        # Come le altre tabelle del catalogo: niente accesso dalle API pubbliche di Supabase.
        from trovai_pipeline.database import private_tables

        private_tables(conn, f'"{target}"."{table}"')
    views = conn.execute("""
        SELECT c.relname, pg_get_viewdef(c.oid), c.reloptions FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = ? AND c.relkind = 'v'
    """, (source,)).fetchall()
    pending = list(views)
    for _ in range(len(views) + 1):  # una vista puo' dipendere da un'altra: si riprova finche' passano
        left = []
        for name, definition, options in pending:
            body = str(definition).replace(f'"{source}".', f'"{target}".').replace(f"{source}.", f'"{target}".')
            with_options = f" WITH ({', '.join(options)})" if options else ""
            conn.execute("SAVEPOINT vista")
            try:
                conn.execute(f'CREATE VIEW "{target}"."{name}"{with_options} AS {body}')
                conn.execute("RELEASE SAVEPOINT vista")
                for role in ("PUBLIC", *(r[0] for r in conn.execute(
                        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall())):
                    conn.execute(f'REVOKE ALL ON TABLE "{target}"."{name}" FROM {role}')
            except Exception:
                conn.execute("ROLLBACK TO SAVEPOINT vista")
                left.append((name, definition, options))
        if not left:
            break
        if len(left) == len(pending):
            raise SystemExit(f"Viste non copiate: {', '.join(v[0] for v in left)}.")
        pending = left
    conn.commit()
    return {"tabelle": len(tables), "righe": rows, "viste": len(views)}


# ---------------------------------------------------------------------------- calcolo dei vettori


def compute_vectors(conn, embedder: Embedder, download: Callable[[str], tuple[bytes, str]], *,
                    limit: int = 0) -> dict[str, int]:
    """Tutti i vettori dello schema corrente con il modello locale (solo in una copia fatta da
    ``copia``): foto dei prodotti, testo delle offerte, descrizioni e ritagli delle grafiche."""
    from trovai_pipeline.catalog_prints import _PhotoCache, crop_box, print_embedding_text
    from trovai_pipeline.image_embeddings import download_for_gemini, full_size_image_url
    from trovai_pipeline.text_embeddings import product_text, text_sha

    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    note = conn.execute("SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace WHERE nspname = ?",
                        (schema,)).fetchone()
    if not note or not str(note[0] or "").startswith(COPY_NOTE):
        raise SystemExit(f"Lo schema {schema} non e' una copia fatta con 'copia': non ci scrivo.")
    model, dims = embedder.name, embedder.dimensions
    # Il tipo vector sta nello schema dell'estensione pgvector (public, extensions o, nei test,
    # lo schema copiato): si nomina per intero, cosi' funziona anche dalla copia.
    where = conn.execute("SELECT n.nspname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                         "WHERE t.typname = 'vector' LIMIT 1").fetchone()
    column_type = f'"{where[0]}".vector(1536)' if where else "vector(1536)"
    stats = {"foto": 0, "testi": 0, "grafiche": 0, "ritagli": 0, "errori": 0}

    def take(rows: list) -> list:
        return rows[:limit] if limit > 0 else rows

    for asset_id, link in take(conn.execute("""
        SELECT id, image_link FROM catalog_image_ai_assets
        WHERE embedding IS NOT NULL AND embedding_model IS DISTINCT FROM ? ORDER BY id
    """, (model,)).fetchall()):
        conn.commit()
        try:
            data, _, _, _ = download_for_gemini(full_size_image_url(str(link)), download)
            conn.execute(f"UPDATE catalog_image_ai_assets SET embedding = CAST(? AS {column_type}), embedding_model = ?, "
                         "embedding_dimensions = ? WHERE id = ?", (padded(embedder.embed_image(data), dims), model, dims, asset_id))
            stats["foto"] += 1
        except Exception as exc:  # resta il vettore vecchio, di un altro modello: il sito non lo usa
            stats["errori"] += 1
            print(f"Foto {asset_id}: {str(exc)[:150]}")
    conn.commit()

    for offer_id, title, brand, subcategory, description in take(conn.execute(
            "SELECT id, title, brand, sottocategoria, description FROM catalog_search ORDER BY id").fetchall()):
        text = product_text(title, brand, subcategory, description)
        if not text:
            continue
        try:
            sha = text_sha(text)
            found = conn.execute("SELECT id FROM catalog_text_ai_assets WHERE text_sha256 = ? AND embedding_model = ? "
                                 "AND embedding_dimensions = ?", (sha, model, dims)).fetchone()
            asset = found[0] if found else conn.execute(f"""
                INSERT INTO catalog_text_ai_assets (text_sha256, embedding_model, embedding_dimensions, embedding)
                VALUES (?, ?, ?, CAST(? AS {column_type})) RETURNING id
            """, (sha, model, dims, padded(embedder.embed_text(text), dims))).fetchone()[0]
            conn.execute("""
                INSERT INTO offer_text_embeddings (offer_id, asset_id) VALUES (?, ?)
                ON CONFLICT (offer_id) DO UPDATE SET asset_id = excluded.asset_id, updated_at = CURRENT_TIMESTAMP
            """, (offer_id, asset))
            conn.commit()
            stats["testi"] += 1
        except Exception as exc:
            conn.rollback()
            stats["errori"] += 1
            print(f"Testo dell'offerta {offer_id}: {str(exc)[:150]}")

    has_prints = conn.execute("SELECT to_regclass('catalog_product_prints')").fetchone()[0]
    if has_prints:
        for (print_id,) in take(conn.execute("SELECT id FROM catalog_product_prints WHERE embedding IS NOT NULL "
                                             "ORDER BY id").fetchall()):
            try:
                vector = embedder.embed_text(print_embedding_text(conn, print_id))
                conn.execute(f"UPDATE catalog_product_prints SET embedding = CAST(? AS {column_type}), embedding_model = ?, "
                             "embedding_dimensions = ? WHERE id = ?", (padded(vector, dims), model, dims, print_id))
                conn.commit()
                stats["grafiche"] += 1
            except Exception as exc:
                conn.rollback()
                stats["errori"] += 1
                print(f"Descrizione della grafica {print_id}: {str(exc)[:150]}")
        photos = _PhotoCache(conn, download)
        for print_id, product_id, box, number in take(conn.execute("""
            SELECT id, product_id, riquadro, foto FROM catalog_product_prints
            WHERE riquadro IS NOT NULL AND image_embedding IS NOT NULL ORDER BY product_id, id
        """).fetchall()):
            conn.commit()
            photo = photos.get(int(product_id), int(number or 1))
            try:
                if photo is None:
                    raise ValueError("foto non scaricata")
                data, _ = crop_box(photo[0], list(box))
                conn.execute(f"UPDATE catalog_product_prints SET image_embedding = CAST(? AS {column_type}), "
                             "image_embedding_model = ?, image_embedding_dimensions = ? WHERE id = ?",
                             (padded(embedder.embed_image(data), dims), model, dims, print_id))
                conn.commit()
                stats["ritagli"] += 1
            except Exception as exc:
                conn.rollback()
                stats["errori"] += 1
                print(f"Ritaglio della grafica {print_id}: {str(exc)[:150]}")
    return stats


# ---------------------------------------------------------------------------- servizio per il sito


def make_handler(embedder: Embedder) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:  # noqa: N802 (nome imposto da http.server)
            if self.path.rstrip("/") != "/vettore":
                self._send(404, {"errore": "indirizzo sconosciuto"})
                return
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 100_000)
                request = json.loads(self.rfile.read(length) or b"{}")
                text = str(request.get("testo") or "").strip()
                if not text:
                    raise ValueError("testo vuoto")
                if request.get("modello") not in (None, embedder.name):
                    self._send(409, {"errore": f"questo servizio usa {embedder.name}", "modello": embedder.name})
                    return
                self._send(200, {"vettore": embedder.embed_text(text[:2000]), "modello": embedder.name,
                                 "dimensioni": embedder.dimensions})
            except Exception as exc:
                self._send(400, {"errore": str(exc)[:200]})

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - silenzioso
            return

    return Handler


def serve(embedder: Embedder, port: int = SERVER_PORT) -> None:
    # Solo sul proprio computer (127.0.0.1): non raggiungibile da fuori.
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(embedder))
    print(f"Servizio dei vettori pronto: http://127.0.0.1:{port}/vettore ({embedder.name}, "
          f"{embedder.dimensions} numeri). Ctrl+C per fermarlo.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def site_settings(key: str) -> str:
    """Le righe da mettere nel .env.local del sito (o nel terminale) per usare questo modello."""
    candidate = CANDIDATES[key]
    return (f"IA_FORNITORE_VETTORI=locale\nIA_MODELLO_VETTORI={candidate.name}\n"
            f"IA_DIMENSIONI_VETTORI={candidate.dimensions}\nIA_URL_VETTORI=http://127.0.0.1:{SERVER_PORT}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="azione", required=True)
    copy = sub.add_parser("copia", help="Copia lo schema di valutazione in uno nuovo.")
    copy.add_argument("--da", default="trovai_eval")
    copy.add_argument("--a", required=True)
    copy.add_argument("--sostituisci", action="store_true", help="Rifa' da capo una copia gia' esistente.")
    calc = sub.add_parser("calcola", help="Ricalcola i vettori nello schema copiato.")
    calc.add_argument("--schema", required=True)
    calc.add_argument("--modello", required=True, choices=sorted(CANDIDATES))
    calc.add_argument("--limite", type=int, default=0, help="Solo i primi N per tipo (prova).")
    srv = sub.add_parser("servi", help="Servizio dei vettori delle domande per il sito.")
    srv.add_argument("--modello", required=True, choices=sorted(CANDIDATES))
    srv.add_argument("--porta", type=int, default=SERVER_PORT)
    args = parser.parse_args()

    if args.azione == "servi":
        serve(load_embedder(args.modello), args.porta)
        return

    from trovai_pipeline.config import load_secrets, project_root
    from trovai_pipeline.database import SCHEMA_ENV, connect_database, database_settings, schema_override

    os.environ[SCHEMA_ENV] = args.a if args.azione == "copia" else args.schema
    schema_override()  # valida il nome (mai "public")
    settings = database_settings(project_root(), load_secrets())
    if settings.backend != "postgres":
        raise SystemExit("Serve PostgreSQL (DATABASE_URL).")
    with connect_database(settings) as conn:
        if args.azione == "copia":
            result = copy_schema(conn, args.da, args.a, replace=args.sostituisci)
            print(f"Copiato {args.da} in {args.a}: {result['tabelle']} tabelle, {result['righe']} righe, "
                  f"{result['viste']} viste.")
            return
        from trovai_pipeline.image_embeddings import download_image

        embedder = load_embedder(args.modello)
        result = compute_vectors(conn, embedder, download_image, limit=args.limite)
        print(f"Vettori {embedder.name} in {args.schema}: {json.dumps(result, ensure_ascii=False)}")
        print("Per l'eval del sito, nel terminale di web:\n" + "\n".join(
            f'$env:{line.split("=", 1)[0]}="{line.split("=", 1)[1]}"' for line in site_settings(args.modello).splitlines()))


if __name__ == "__main__":
    main()
