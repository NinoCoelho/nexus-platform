from platform_core.sql_util import quote_ident, sql_str


def test_quote_ident_doubles_quotes():
    assert quote_ident("a") == '"a"'
    assert quote_ident('we"ird') == '"we""ird"'


def test_sql_str_doubles_single_quotes():
    assert sql_str("abc") == "'abc'"
    assert sql_str("o'neil") == "'o''neil'"
