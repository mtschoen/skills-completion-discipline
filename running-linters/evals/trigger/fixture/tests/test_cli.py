from pathlib import Path

import pytest

from inventory.cli import main

STOCK = Path(__file__).resolve().parent.parent / "stock.csv"


@pytest.mark.parametrize(
    ("arguments", "expected_names"),
    [
        ([], ["hammer", "wrench", "paint", "brush", "ladder"]),
        (["--category", "tools"], ["hammer", "wrench", "ladder"]),
    ],
)
def test_list(capsys, arguments, expected_names):
    assert main(["list", str(STOCK), *arguments]) == 0
    printed = [line.split()[0] for line in capsys.readouterr().out.splitlines()]
    assert printed == expected_names
