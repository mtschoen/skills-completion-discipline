from toollend.ids import next_id


def test_first_id():
    assert next_id("LN", []) == "LN-0001"


def test_next_id_ignores_other_prefixes():
    assert next_id("LN", ["LN-0002", "FEE-0009", "LN-x"]) == "LN-0003"
