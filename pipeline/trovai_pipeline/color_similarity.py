"""Colori simili (tabella color_similarity): marrone e beige, rosso e arancione...

Li usa il sito, senza chiamare Gemini:
- chi chiede un colore con una tonalita' ("scarpe marrone scuro") trova in fondo ai risultati
  i pulsanti con la tonalita' vicina dello stesso colore e con i colori simili;
- chi chiede un colore senza tonalita' e trova pochi prodotti riceve da Gemini domande simili
  che possono nominare questi colori.
I colori sono quelli della palette (visual_enrichment.PALETTE). La tabella si modifica a mano:
le righe cambiate dall'utente (origin 'utente') non vengono sovrascritte.
"""

from __future__ import annotations

# Ogni colore con i colori piu' vicini, dal piu' vicino. Coppie in tutti e due i versi.
DEFAULT_SIMILAR_COLORS: dict[str, list[str]] = {
    "marrone": ["beige", "arancione"],
    "beige": ["marrone", "bianco"],
    "rosso": ["arancione", "rosa"],
    "arancione": ["rosso", "marrone", "giallo"],
    "giallo": ["arancione", "oro"],
    "rosa": ["rosso", "viola"],
    "viola": ["rosa", "blu"],
    "blu": ["viola", "grigio"],
    "grigio": ["nero", "bianco", "argento", "blu"],
    "nero": ["grigio"],
    "bianco": ["beige", "grigio"],
    "oro": ["giallo"],
    "argento": ["grigio"],
    "verde": [],
}


def ensure_color_similarity(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS color_similarity (
            color TEXT PRIMARY KEY,
            similar_colors TEXT[] NOT NULL DEFAULT '{}',
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente' CHECK (origin IN ('predefinita', 'utente')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    from trovai_pipeline.database import private_tables

    private_tables(conn, "color_similarity")  # come le altre tabelle: niente accesso dalle API pubbliche
    for color, similar in DEFAULT_SIMILAR_COLORS.items():
        conn.execute("""
            INSERT INTO color_similarity (color, similar_colors, origin) VALUES (?, CAST(? AS TEXT[]), 'predefinita')
            ON CONFLICT (color) DO UPDATE SET similar_colors = excluded.similar_colors, updated_at = CURRENT_TIMESTAMP
            WHERE color_similarity.origin = 'predefinita'
        """, (color, list(similar)))
