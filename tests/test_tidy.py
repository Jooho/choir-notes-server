"""The tidying of a photo before it is read (tidy.py): drawn pictures only, no score photo."""
import cv2
import numpy as np

from app import tidy


def page_on_a_table():
    """A white page with black lines and one faint mark, on a dark brown table."""
    photo = np.zeros((1200, 1000, 3), np.uint8)
    photo[:] = (40, 60, 90)
    photo[100:1100, 150:850] = (235, 235, 235)
    for y in range(200, 1000, 40):
        photo[y:y + 3, 200:800] = (20, 20, 20)
    photo[618:626, 300:500] = (205, 205, 205)  # shows through from the other side: faint, touches no print
    return photo


def test_the_table_is_cut_away():
    x0, y0, x1, y1 = tidy.page_box(page_on_a_table())
    assert 120 <= x0 <= 155 and 845 <= x1 <= 880
    assert 70 <= y0 <= 105 and 1095 <= y1 <= 1130


def test_a_photo_that_is_all_page_is_kept_whole():
    photo = np.full((600, 500, 3), 235, np.uint8)
    photo[300:303, 50:450] = 20
    x0, y0, x1, y1 = tidy.page_box(photo)
    assert (x1 - x0) * (y1 - y0) > 0.9 * 600 * 500


def test_a_dark_photo_without_a_page_is_kept_whole():
    assert tidy.page_box(np.full((600, 500, 3), 30, np.uint8)) == (0, 0, 500, 600)


def test_faint_marks_go_and_print_stays():
    photo = page_on_a_table()[100:1100, 150:850]
    clean = tidy.without_show_through(photo)
    assert clean.ndim == 2 and clean.shape == photo.shape[:2]
    assert clean[521, 300] > 240      # where the faint mark was (618 - 100 + 3)
    assert clean[101, 300] < 60       # a staff line (200 - 100 + 1)
    assert clean[60, 300] > 240       # paper


def test_tidy_writes_a_picture(tmp_path):
    source, target = tmp_path / "photo.jpg", tmp_path / "tidy.png"
    cv2.imwrite(str(source), page_on_a_table())
    assert tidy.tidy(str(source), str(target))
    written = cv2.imread(str(target), cv2.IMREAD_UNCHANGED)
    assert written.ndim == 2 and written.shape[0] < 1200 and written.shape[1] < 1000


def test_a_file_that_is_no_picture_is_left_alone(tmp_path):
    source = tmp_path / "photo.jpg"
    source.write_bytes(b"not a picture")
    assert not tidy.tidy(str(source), str(tmp_path / "tidy.png"))
    assert not (tmp_path / "tidy.png").exists()


def test_it_is_off_unless_asked_for(monkeypatch):
    import os
    from app import main
    assert main.TIDY is (os.environ.get("CHOIR_TIDY") == "1")
    source = open(main.__file__, encoding="utf-8").read()
    assert 'os.environ.get("CHOIR_TIDY", "0") == "1"' in source


def test_tidying_never_fails_a_reading(tmp_path):
    from app import main
    broken = tmp_path / "photo.jpg"
    broken.write_bytes(b"not a picture")
    assert main._tidied(broken) == broken
    good = tmp_path / "good.jpg"
    cv2.imwrite(str(good), page_on_a_table())
    assert main._tidied(good).name == "tidy.png"


def test_a_leaning_fold_is_cut_where_it_is_furthest_out():
    """Two pages of an open book; the fold between them leans. Nothing of the right page's left
    end is cut away at the top, where the fold is furthest to the left."""
    photo = np.full((1200, 1600, 3), 235, np.uint8)
    for y in range(1200):
        fold = 500 + y // 12  # 500 at the top, 600 at the bottom
        photo[y, fold - 12:fold + 12] = (60, 60, 60)
    for y in range(150, 1100, 60):
        photo[y:y + 3, 640:1500] = (20, 20, 20)
        photo[y:y + 3, 60:440] = (20, 20, 20)
    x0, _, x1, _ = tidy.page_box(photo)
    assert x0 <= 530 and x1 > 1500


def test_a_photo_the_person_marked_themselves_is_not_cut(tmp_path):
    source, cut, kept = tmp_path / "photo.png", tmp_path / "cut.png", tmp_path / "kept.png"
    cv2.imwrite(str(source), page_on_a_table())
    assert tidy.tidy(str(source), str(cut)) and tidy.tidy(str(source), str(kept), framed=True)
    assert cv2.imread(str(kept)).shape[:2] == (1200, 1000)
    assert cv2.imread(str(cut)).shape[0] < 1200
