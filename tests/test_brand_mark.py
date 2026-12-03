"""The bull mark the link previews and the brand kit rasterise."""

import pytest

from stocks.web import brand_mark


def test_path_commands_flatten_to_closed_polygons():
    polys = brand_mark.polygons("M0 0L10 0C10 5 5 10 0 10Q-5 5 0 0ZM20 20L30 20L30 30Z")
    assert len(polys) == 2
    assert polys[0][0] == (0.0, 0.0)
    assert polys[0][1] == (10.0, 0.0)
    assert polys[0][-1] == pytest.approx((0.0, 0.0))
    assert polys[1] == [(20.0, 20.0), (30.0, 20.0), (30.0, 30.0)]


def test_unknown_command_raises_rather_than_drawing_a_wrong_mark():
    with pytest.raises(ValueError, match="'A'"):
        brand_mark.polygons("M0 0A5 5 0 0 1 10 10Z")


@pytest.mark.parametrize("light", [False, True])
def test_both_variants_draw_their_two_token_colours(light):
    img = brand_mark.mark(96, light=light)
    assert img.size == (96, 96)
    opaque = {px[:3] for px in img.get_flattened_data() if px[3] == 255}
    accent, ink = (
        ((107, 63, 212), (27, 25, 32)) if light else ((169, 142, 247), (249, 249, 250))
    )
    assert accent in opaque
    assert ink in opaque
