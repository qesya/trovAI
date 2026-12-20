"""Immagini dei prodotti per Gemini: download sicuro e vettore (embedding).

Usato da visual_enrichment.py. MODEL_NAME e DIMENSIONS identificano i vettori
salvati: vettori di modelli o dimensioni diversi non si confrontano.
"""

from __future__ import annotations

import ssl
import urllib.error
from typing import Callable
import urllib.parse
import urllib.request

import truststore

# Deve avvenire prima dell'import di google-genai/httpx: cosi anche il client
# Gemini usa le CA fidate da Windows, mantenendo integra la verifica HTTPS.
truststore.inject_into_ssl()

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402


from trovai_pipeline.ai_client import ai_settings  # noqa: E402

# Modello dei vettori dalla configurazione (IA_MODELLO_VETTORI): e' anche quello salvato accanto a
# ogni vettore, cosi' vettori di modelli diversi non si confrontano mai.
MODEL_NAME = ai_settings().embedding_model
DIMENSIONS = 1536
MAX_IMAGE_BYTES = 12 * 1024 * 1024


class EmbeddingTestError(RuntimeError):
    """Errore su un'immagine (download, formato o risposta di Gemini), mostrato in modo comprensibile."""


def full_size_image_url(url: str) -> str:
    """Indirizzo dell'immagine a grandezza piena.

    Le immagini dei feed Awin passano spesso dal servizio productserve, che le
    rimpicciolisce a 200x200 pixel: abbastanza per una miniatura, troppo poco per
    leggere bene i colori (un camoscio rosa antico puo' sembrare marrone). Il link
    contiene l'indirizzo originale (``url=ssl:...``): per l'analisi si usa quello.
    """
    parsed = urllib.parse.urlsplit(url)
    if not parsed.netloc.endswith("productserve.com"):
        return url
    original = urllib.parse.parse_qs(parsed.query).get("url", [""])[0]
    for prefix, scheme in (("ssl:", "https://"), ("http:", "http://"), ("https:", "https://")):
        if original.startswith(prefix):
            original = scheme + original[len(prefix):].lstrip("/")
            break
    return original if original.startswith(("https://", "http://")) else url


# Foto per Gemini: al massimo MAX_PHOTO_BYTES; piu' pesanti si rimpiccioliscono a
# MAX_PHOTO_SIDE pixel sul lato lungo (ancora ben leggibili: cuciture, colletti, imbottiture)
# invece di ripiegare sulla miniatura 200x200 del feed.
MAX_PHOTO_BYTES = 4_000_000
MAX_PHOTO_SIDE = 1600

# Da dove viene la foto letta da Gemini.
PHOTO_ORIGINAL = "originale"   # foto del negozio a grandezza piena
PHOTO_RESIZED = "ridotta"      # originale troppo pesante, rimpicciolita a MAX_PHOTO_SIDE
PHOTO_THUMBNAIL = "miniatura"  # originale non scaricabile: miniatura del feed (meno precisa)


def shrink_photo(data: bytes, *, max_bytes: int = MAX_PHOTO_BYTES, max_side: int = MAX_PHOTO_SIDE) -> tuple[bytes, str]:
    """Rimpicciolisce una foto troppo pesante (JPEG, lato lungo ``max_side``). Serve Pillow."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        image = image.convert("RGB")
        side = max_side
        while True:
            copy = image.copy()
            copy.thumbnail((side, side))
            out = io.BytesIO()
            copy.save(out, format="JPEG", quality=88, optimize=True)
            if out.tell() <= max_bytes or side <= 400:
                return out.getvalue(), "image/jpeg"
            side = int(side * 0.75)


def download_for_gemini(link: str, download: Callable[[str], tuple[bytes, str]], *,
                        max_bytes: int = MAX_PHOTO_BYTES) -> tuple[bytes, str, str, bytes]:
    """Foto da mandare a Gemini: (dati, tipo, provenienza, dati originali scaricati).

    Prima l'originale a grandezza piena (rimpicciolito se pesa piu' di ``max_bytes``); solo
    se non si scarica, la miniatura del feed. I dati originali servono per l'impronta, cosi'
    rimpicciolire non cambia la foto agli occhi della cache.
    """
    full = full_size_image_url(link)
    if full != link:
        try:
            data, mime = download(full)
            if len(data) <= max_bytes:
                return data, mime, PHOTO_ORIGINAL, data
            try:
                small, small_mime = shrink_photo(data, max_bytes=max_bytes)
                return small, small_mime, PHOTO_RESIZED, data
            except Exception as exc:  # Pillow mancante o immagine illeggibile: la miniatura
                print(f"Foto grande non rimpicciolita ({str(exc)[:80]}): uso la miniatura.")
        except Exception:  # originale non scaricabile: la miniatura
            pass
    data, mime = download(link)
    source = PHOTO_THUMBNAIL if full != link else PHOTO_ORIGINAL
    if len(data) > max_bytes:
        small, small_mime = shrink_photo(data, max_bytes=max_bytes)
        return small, small_mime, PHOTO_RESIZED if source == PHOTO_ORIGINAL else source, data
    return data, mime, source, data


def image_mime_type(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise EmbeddingTestError("L'immagine scaricata non e JPEG, PNG o WebP: viene saltata senza inviarla a Gemini.")


def download_image(url: str) -> tuple[bytes, str]:
    request = urllib.request.Request(url, headers={"User-Agent": "TrovAI-Embedding-Pilot/1.0"})
    try:
        # Mantiene la verifica HTTPS attiva usando l'archivio certificati di
        # Windows. Non accetta certificati insicuri e funziona anche con una
        # CA aziendale/antivirus già considerata attendibile da Windows.
        ssl_context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with urllib.request.urlopen(request, timeout=45, context=ssl_context) as response:
            data = response.read(MAX_IMAGE_BYTES + 1)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
        raise EmbeddingTestError(f"Download immagine non riuscito: {exc}") from exc
    if len(data) > MAX_IMAGE_BYTES:
        raise EmbeddingTestError("L'immagine supera 12 MB e non viene inviata a Gemini.")
    return data, image_mime_type(data)


def create_embedding(client: genai.Client, image_bytes: bytes, mime_type: str) -> list[float]:
    result = client.models.embed_content(
        model=MODEL_NAME,
        contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime_type)],
        config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS),
    )
    if not result.embeddings:
        raise EmbeddingTestError("Gemini non ha restituito alcun vettore per l'immagine.")
    vector = list(result.embeddings[0].values or [])
    if len(vector) != DIMENSIONS:
        raise EmbeddingTestError(
            f"Gemini ha restituito un vettore di {len(vector)} numeri, attesi {DIMENSIONS}."
        )
    return vector


def create_text_embedding(client: genai.Client, text: str) -> list[float]:
    """Vettore di un testo, stesso modello e dimensioni delle immagini (stesso spazio)."""
    result = client.models.embed_content(
        model=MODEL_NAME,
        contents=text,
        config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS),
    )
    if not result.embeddings:
        raise EmbeddingTestError("Gemini non ha restituito alcun vettore per il testo.")
    vector = list(result.embeddings[0].values or [])
    if len(vector) != DIMENSIONS:
        raise EmbeddingTestError(f"Gemini ha restituito un vettore di {len(vector)} numeri, attesi {DIMENSIONS}.")
    return vector
