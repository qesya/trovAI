"""Controllo in sola lettura: quante foto secondarie ci sono davvero nel feed Awin.

Scarica il feed indicato in ``AWIN_FEED_DOWNLOAD_URL`` e conta, per negozio, quante
offerte hanno la foto principale, la foto grande e le foto secondarie
(``alternate_image``...). Non scrive nel database e non stampa link o chiavi.

  python -m trovai_pipeline.feed_image_report
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from trovai_pipeline.awin_sync import FeedSyncError, download_rows
from trovai_pipeline.config import load_secrets

MAIN_COLUMNS = ("merchant_image_url", "aw_image_url", "image_link")
LARGE_COLUMN = "large_image"
SECONDARY_COLUMNS = ("alternate_image", "alternate_image_two", "alternate_image_three", "alternate_image_four")


def _url(row: Mapping[str, str], column: str) -> str:
    value = str(row.get(column) or "").strip()
    return value if value.lower().startswith(("http://", "https://")) else ""


def extra_photos(row: Mapping[str, str]) -> list[str]:
    """Foto secondarie diverse dalla principale e tra loro (i doppioni non contano)."""
    seen = {_url(row, column) for column in MAIN_COLUMNS} | {_url(row, LARGE_COLUMN)}
    extras: list[str] = []
    for column in SECONDARY_COLUMNS:
        url = _url(row, column)
        if url and url not in seen:
            seen.add(url)
            extras.append(url)
    return extras


@dataclass
class MerchantImages:
    offers: int = 0
    with_main: int = 0
    with_merchant_image: int = 0
    with_large: int = 0
    with_extra: int = 0
    extra_total: int = 0
    by_count: dict[int, int] = field(default_factory=dict)

    def add(self, row: Mapping[str, str]) -> None:
        self.offers += 1
        self.with_main += any(_url(row, c) for c in MAIN_COLUMNS)
        self.with_merchant_image += bool(_url(row, "merchant_image_url"))
        main = {_url(row, c) for c in MAIN_COLUMNS}
        large = _url(row, LARGE_COLUMN)
        self.with_large += bool(large) and large not in main
        extras = len(extra_photos(row))
        self.with_extra += extras > 0
        self.extra_total += extras
        self.by_count[extras] = self.by_count.get(extras, 0) + 1


def image_coverage(rows: Iterable[Mapping[str, str]]) -> dict[str, MerchantImages]:
    report: dict[str, MerchantImages] = {}
    for row in rows:
        merchant = str(row.get("merchant_name") or row.get("merchant_id") or "sconosciuto").strip() or "sconosciuto"
        report.setdefault(merchant, MerchantImages()).add(row)
    return report


def _percent(part: int, total: int) -> str:
    return f"{round(100 * part / total)}%" if total else "-"


def format_report(report: Mapping[str, MerchantImages]) -> str:
    total = MerchantImages()
    for stats in report.values():
        for name in ("offers", "with_main", "with_merchant_image", "with_large", "with_extra", "extra_total"):
            setattr(total, name, getattr(total, name) + getattr(stats, name))
        for count, n in stats.by_count.items():
            total.by_count[count] = total.by_count.get(count, 0) + n
    lines = [
        "FOTO NEL FEED AWIN (sola lettura)",
        f"{'negozio':<32}{'offerte':>9}{'foto princ.':>13}{'foto negozio':>14}{'foto grande':>13}"
        f"{'con secondarie':>16}{'media second.':>15}",
    ]
    rows = sorted(report.items(), key=lambda item: -item[1].offers) + [("TOTALE", total)]
    for merchant, s in rows:
        average = f"{s.extra_total / s.offers:.1f}" if s.offers else "-"
        lines.append(
            f"{merchant[:31]:<32}{s.offers:>9}{_percent(s.with_main, s.offers):>13}"
            f"{_percent(s.with_merchant_image, s.offers):>14}{_percent(s.with_large, s.offers):>13}"
            f"{_percent(s.with_extra, s.offers):>16}{average:>15}"
        )
    lines.append("")
    lines.append("Offerte per numero di foto secondarie (diverse dalla principale):")
    for count in sorted(total.by_count):
        lines.append(f"  {count} foto: {total.by_count[count]} ({_percent(total.by_count[count], total.offers)})")
    return "\n".join(lines)


def main() -> None:
    feed_url = str(load_secrets().get("AWIN_FEED_DOWNLOAD_URL", "")).strip()
    if not feed_url:
        raise SystemExit("Aggiungi AWIN_FEED_DOWNLOAD_URL nel file .env.")
    try:
        with download_rows(feed_url) as rows:
            report = image_coverage(rows)
    except FeedSyncError as exc:
        raise SystemExit(str(exc)) from exc
    print(format_report(report))


if __name__ == "__main__":
    main()
