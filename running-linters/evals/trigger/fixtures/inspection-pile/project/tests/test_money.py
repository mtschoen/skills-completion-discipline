import pytest

from toollend.money import format_cents, parse_cents


@pytest.mark.parametrize(
    ("text", "cents"), [("3", 300), ("$3.5", 350), ("0.05", 5), (" 12.40 ", 1240)]
)
def test_parse_cents(text, cents):
    assert parse_cents(text) == cents


@pytest.mark.parametrize("text", ["", "-1", "1.234", "a.b"])
def test_parse_cents_refuses(text):
    with pytest.raises(ValueError):
        parse_cents(text)


def test_format_cents():
    assert format_cents(5) == "0.05"
    assert format_cents(-1240) == "-12.40"
