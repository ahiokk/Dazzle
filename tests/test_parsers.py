"""Тесты вспомогательных функций парсера накладных."""
import csv

import pytest

from tirika_importer.parsers import _find_col, _find_cols, _looks_like_html


def test_find_col():
    cols = ["Код товара", "Наименование", "Кол-во", "Цена"]
    assert _find_col(cols, ["код"]) == 0
    assert _find_col(cols, ["артикул", "код"]) == 0   # первый подходящий needle
    assert _find_col(cols, ["цена"]) == 3
    assert _find_col(cols, ["такого нет"]) is None


def test_find_cols():
    cols = ["Примечание", "Комментарий", "Цена"]
    assert _find_cols(cols, ["примеч", "коммент"]) == [0, 1]


def test_ozon_special_set_recipe_gm5197_gm5198():
    """«GM5197/GM5198/6»: 6 — общее кол-во; раскладка GM5197×2 + GM5198×4
    (только для этого товара), масштабируется числом проданных комплектов."""
    from tirika_importer.ozon import _parse_article_components

    qty = {c: q for c, _opts, q, _w in _parse_article_components("GM5197/GM5198/6", 1.0)}
    assert qty == {"GM5197": 2.0, "GM5198": 4.0}

    qty3 = {c: q for c, _opts, q, _w in _parse_article_components("GM5197/GM5198/6", 3.0)}
    assert qty3 == {"GM5197": 6.0, "GM5198": 12.0}


def test_looks_like_html(tmp_path):
    p = tmp_path / "invoice.xls"
    p.write_bytes(b"<html><table><tr><td>1</td></tr></table></html>")
    assert _looks_like_html(p)

    p2 = tmp_path / "binary.xls"
    p2.write_bytes(b"PK\x03\x04 binary xlsx zip header, not html")
    assert not _looks_like_html(p2)


def _write_ozon_csv(path, columns):
    """Мини-выгрузка отправлений Ozon с одной товарной строкой."""
    row = {
        "Номер заказа": "TEST-1", "Номер отправления": "TEST-1-1", "Статус": "Ожидает сборки",
        "Название товара": "Комплект колодок", "SKU": "123", "Артикул": "BR14961",
        "Оплачено покупателем": "531.43", "Количество": "1", **columns,
    }
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=row, delimiter=";")
        writer.writeheader()
        writer.writerow(row)
    return path


def test_ozon_accepts_both_price_column_names(tmp_path):
    """Ozon переименовал «Ваша цена» в «Предельная цена» — грузим оба варианта."""
    from tirika_importer.ozon import parse_ozon_csv

    for header in ("Ваша цена", "Предельная цена"):
        path = _write_ozon_csv(tmp_path / "postings.csv", {
            header: "1058.00", "Количество": "2", "Сумма отправления": "2116.00",
        })
        parsed = parse_ozon_csv(path)
        assert len(parsed.lines) == 1, header
        line = parsed.lines[0]
        assert line.article == "BR14961"
        assert line.source_unit_price == 1058.0
        assert line.source_total == 2116.0
        assert line.paid_unit_price == 531.43
        assert line.action == "import"


@pytest.mark.parametrize("header", ["Сумма для расчета тарифа", "Сумма для расчёта тарифа"])
def test_ozon_tariff_amount_is_total_for_all_kits_in_one_row(tmp_path, header):
    from tirika_importer.ozon import parse_ozon_csv, recalculate_ozon_prices

    path = _write_ozon_csv(tmp_path / "postings.csv", {
        header: "1 058,10", "Количество": "3", "Артикул": "PARTA+PARTB",
        "Оплачено покупателем": "200.00",
    })
    parsed = parse_ozon_csv(path)
    recalculate_ozon_prices(parsed.lines)

    assert len(parsed.lines) == 2
    for line in parsed.lines:
        assert line.quantity == 3
        assert line.source_unit_price == pytest.approx(352.70)
        assert line.source_total == 1058.10
        assert line.paid_total == 600
        assert line.action == "import"
    assert sum(line.sale_total for line in parsed.lines) == pytest.approx(1058.10)


@pytest.mark.parametrize("tariff, expected", [("300.00", 300.0), ("", 400.0)])
def test_ozon_mixed_headers_use_row_amount_when_filled(tmp_path, tariff, expected):
    from tirika_importer.ozon import parse_ozon_csv

    path = _write_ozon_csv(tmp_path / "postings.csv", {
        "Предельная цена": "200.00", "Количество": "2",
        "Сумма отправления": "400.00", "Сумма для расчета тарифа": tariff,
    })
    line, = parse_ozon_csv(path).lines
    assert line.source_total == expected
    assert line.source_unit_price == expected / 2


@pytest.mark.parametrize("amount, quantity", [("", "2"), ("0", "2"), ("123.45", "0")])
def test_ozon_skips_tariff_row_without_amount_or_quantity(tmp_path, amount, quantity):
    from tirika_importer.ozon import parse_ozon_csv

    path = _write_ozon_csv(tmp_path / "postings.csv", {
        "Сумма для расчета тарифа": amount, "Количество": quantity,
    })
    line, = parse_ozon_csv(path).lines
    assert line.action == "skip"
    assert line.source_unit_price == 0


def test_ozon_without_any_price_column_lists_supported_headers(tmp_path):
    from tirika_importer.ozon import OzonParseError, parse_ozon_csv

    path = _write_ozon_csv(tmp_path / "postings.csv", {})
    with pytest.raises(OzonParseError, match="Ваша цена / Предельная цена / Сумма для расчета тарифа"):
        parse_ozon_csv(path)


def _write_mikado_html(path, headers, row):
    """Накладная Микадо — это HTML с расширением .xls."""
    head = "".join("<TH>%s</TH>" % h for h in headers)
    body = "".join("<TD>%s</TD>" % c for c in row)
    path.write_text(
        "<html><head></head><body><TABLE border=1>"
        "<H3>Накладная №<b>6062203</b> от <b>07/09/2026г.</b></h3>"
        "<TABLE border=1><TR>%s</TR><TR>%s</TR></TABLE></body></html>" % (head, body),
        encoding="cp1251",
    )
    return path


MIKADO_FULL = ["Nпп", "Примеч", "*", "Код", "К-во", "Цена", "Сумма", "Название", "Прим."]
MIKADO_ROW_FULL = ["1", "&nbsp;", "*", "xzk-bs-1600", "1", "826.44", "826.44", "Колодки", "&nbsp;"]

# Так Микадо выгрузил накладную 08.09.2026: колонки с названием нет вовсе.
MIKADO_NO_NAME = ["Nпп", "Примеч", "*", "Код", "К-во", "Цена", "Сумма", "Прим."]
MIKADO_ROW_NO_NAME = ["1", "&nbsp;", "*", "xzk-bs-1600", "1", "826.44", "826.44", "&nbsp;"]


def test_mikado_invoice_without_name_column_warns(tmp_path):
    from tirika_importer.parsers import parse_invoice_file

    path = _write_mikado_html(tmp_path / "Invoice.xls", MIKADO_NO_NAME, MIKADO_ROW_NO_NAME)
    invoice = parse_invoice_file(path)

    assert len(invoice.lines) == 1
    assert invoice.lines[0].article == "BS1600"      # строка всё равно читается
    assert invoice.lines[0].name == ""
    assert len(invoice.parse_warnings) == 1
    assert "нет колонки с названием" in invoice.parse_warnings[0]


def test_mikado_normal_invoice_has_no_parse_warnings(tmp_path):
    from tirika_importer.parsers import parse_invoice_file

    path = _write_mikado_html(tmp_path / "Invoice.xls", MIKADO_FULL, MIKADO_ROW_FULL)
    invoice = parse_invoice_file(path)

    assert invoice.lines[0].name == "Колодки"
    assert invoice.parse_warnings == []
