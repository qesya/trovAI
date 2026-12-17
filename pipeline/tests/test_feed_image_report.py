from trovai_pipeline.feed_image_report import extra_photos, format_report, image_coverage


def row(**values):
    base = {"merchant_name": "Negozio A", "merchant_image_url": "https://img/a.jpg", "aw_image_url": "https://aw/a.jpg"}
    base.update(values)
    return base


def test_secondary_photos_ignore_duplicates_and_non_links():
    r = row(alternate_image="https://img/a.jpg", alternate_image_two="https://img/b.jpg",
            alternate_image_three="https://img/b.jpg", alternate_image_four="non disponibile")
    assert extra_photos(r) == ["https://img/b.jpg"]


def test_coverage_counts_per_merchant():
    report = image_coverage([
        row(alternate_image="https://img/b.jpg", alternate_image_two="https://img/c.jpg"),
        row(large_image="https://img/big.jpg"),
        row(merchant_name="Negozio B", merchant_image_url="", aw_image_url="", alternate_image=""),
    ])
    a, b = report["Negozio A"], report["Negozio B"]
    assert (a.offers, a.with_main, a.with_large, a.with_extra, a.extra_total) == (2, 2, 1, 1, 2)
    assert a.by_count == {2: 1, 0: 1}
    assert (b.offers, b.with_main, b.with_extra) == (1, 0, 0)


def test_large_image_equal_to_main_is_not_counted():
    report = image_coverage([row(large_image="https://img/a.jpg")])
    assert report["Negozio A"].with_large == 0


def test_report_never_prints_links():
    text = format_report(image_coverage([row(alternate_image="https://img/segreto.jpg")]))
    assert "http" not in text
    assert "TOTALE" in text and "Negozio A" in text
