from stocks.formatting import bound, fmt_num, fmt_pct


def test_fmt_num_groups_four_digits_in_both_languages():
    assert fmt_num(9411, 0, "en") == "9,411"
    assert fmt_num(9411, 0, "es") == "9.411"
    assert fmt_num(1234.5, 2, "es") == "1.234,50"


def test_fmt_num_signed_and_pct():
    assert fmt_num(1.5, 1, "es", signed=True) == "+1,5"
    assert fmt_pct(0.0129, 1, "es") == "1,3%"
    assert fmt_pct(-0.05, 1, "en", signed=True) == "-5.0%"


def test_bound_applies_language():
    n, p = bound("es")
    assert n(27246, 0) == "27.246"
    assert p(0.5) == "50,0%"


def test_a_figure_that_rounds_to_nought_is_never_minus_nought():
    assert fmt_num(-0.4, 0, "es") == "0"
    assert fmt_num(-0.004, 2, "en") == "0.00"
    assert fmt_pct(-0.00001, 2, "es") == "0,00%"
    assert fmt_num(-0.5, 0, "en") == "0"  # banker's rounding, as the format rounds
    assert fmt_num(-0.6, 0, "en") == "-1"
    assert fmt_num(0.004, 2, "en", signed=True) == "0.00"
    assert fmt_pct(-0.00001, 2, "es", signed=True) == "0,00%"
