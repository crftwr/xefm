"""A dialog's height (xefm.dialog_geometry.dialog_height): its share of the
window, but no fewer text-grid rows than a list needs where the window is
short (#1155)."""

from xefm.dialog_geometry import DIALOG_MARGIN, DIALOG_MIN_ROWS, dialog_height


def test_a_tall_window_keeps_its_share():
    assert dialog_height(50.0, 0.6, 8.0) == 30.0


def test_a_short_window_still_gives_the_rows_a_list_needs():
    # A handheld's screen, 22 rows: 60% would leave the list four rows.
    assert dialog_height(40.0, 0.6, 8.0) == max(24.0, DIALOG_MIN_ROWS)
    assert dialog_height(22.0, 0.6, 8.0) == min(DIALOG_MIN_ROWS, 22.0 - 2 * DIALOG_MARGIN)


def test_a_window_shorter_than_the_rows_keeps_its_margins():
    assert dialog_height(15.0, 0.6, 8.0) == 15.0 - 2 * DIALOG_MARGIN


def test_content_shorter_than_the_room_keeps_its_height():
    assert dialog_height(22.0, 0.8, 10.0, content=12.0) == 12.0
    assert dialog_height(50.0, 0.8, 10.0, content=60.0) == 40.0


def test_never_under_the_least_nor_over_the_window():
    assert dialog_height(9.0, 0.6, 8.0) == 8.0
    assert dialog_height(6.0, 0.6, 8.0) == 6.0
