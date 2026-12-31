import pytest

from toollend.cli.main import main


@pytest.fixture
def cli(tmp_path, capsys):
    """Run one command against a scratch data file and return its output."""

    def run(*arguments: str, today: str = "2026-03-03", expect: int = 0) -> str:
        data = str(tmp_path / "data.json")
        code = main(["--data", data, "--today", today, *arguments])
        captured = capsys.readouterr()
        assert code == expect, captured.err
        return captured.out if expect == 0 else captured.err

    return run


@pytest.fixture
def stocked(cli):
    cli("members", "add", "Priya Raman", "--email", "priya@example.org")
    cli("members", "add", "Sam Okafor", "--email", "sam@example.org")
    cli("items", "add", "Cordless drill", "--category", "power")
    cli("items", "add", "Hand saw", "--category", "hand")
    return cli
