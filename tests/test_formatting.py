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


def test_a_count_for_a_model_has_no_exponent_and_no_grouping():
    from stocks.formatting import plain

    assert plain(1234567.0) == "1234567"
    assert plain(123456.78) == "123456.78"
    assert plain(0.00412345) == "0.00412345"
    assert plain(12.5) == "12.5"
    assert plain(-0.0) == "0"


def test_shares_are_written_in_the_reader_s_language():
    from stocks.formatting import fmt_count

    assert fmt_count(1234.5, "es") == "1.234,5"
    assert fmt_count(1234.5, "en") == "1,234.5"
    assert fmt_count(1000, "es") == "1.000"
    assert fmt_count(-0.00125, "es") == "0,00125"
    assert fmt_count(123456.78125, "es", 8) == "123.456,78125"
