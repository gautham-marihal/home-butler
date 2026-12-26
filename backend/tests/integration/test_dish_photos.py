from datetime import timedelta

import httpx2
import pytest

from home_butler.core.config import Settings
from home_butler.meals import photos
from tests.conftest import NOW

# Dish photos: Unsplash first (only a photo whose description names the dish), then an AI
# picture, then none. Every result, name and picture here is a test input; no request
# leaves the machine.

pytestmark = pytest.mark.anyio

PNG = b"\x89PNG\r\n\x1a\n" + b"test picture"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def unsplash_result(alt, photo_id="test-photo"):
    # One search result in Unsplash's shape (fields from its API docs; values made up)
    return {
        "id": photo_id,
        "alt_description": alt,
        "description": None,
        "urls": {"regular": f"https://images.unsplash.com/photo-{photo_id}?ixid=test&w=1080"},
        "user": {"name": "Test Photographer", "links": {"html": "https://unsplash.com/@test"}},
        "links": {
            "html": f"https://unsplash.com/photos/{photo_id}",
            "download_location": f"https://api.unsplash.com/photos/{photo_id}/download?ixid=t",
        },
    }


def fake_sources(dish_photos, results=None, picture=None, search_fails=False):
    searched, drawn, reported = [], [], []

    async def search(name):
        searched.append(name)
        if search_fails:
            raise httpx2.ConnectError("test: no network")
        return results or []

    async def draw(name):
        drawn.append(name)
        return picture

    async def report(url):
        reported.append(url)

    dish_photos["search"] = search
    dish_photos["draw"] = draw if picture is not None else None
    dish_photos["report"] = report
    return searched, drawn, reported


# --------------------------------------------------
# 2. MATCHING UNSPLASH PHOTOS
# --------------------------------------------------


def test_a_photo_must_name_the_dish():
    tikka = unsplash_result("paneer tikka on skewers with onions")
    assert photos.shows_dish(tikka, "Paneer tikka")
    assert photos.shows_dish(tikka, "Crispy paneer tikka")  # "crispy" says nothing
    assert not photos.shows_dish(tikka, "Chicken tikka")
    assert photos.shows_dish(unsplash_result("three samosas on a plate"), "Samosa")
    assert not photos.shows_dish(unsplash_result(None), "Samosa")


def test_only_unsplash_addresses_are_kept():
    good = unsplash_result("vegetable pulao")
    photo = photos.choose_unsplash([good], "Vegetable pulao")
    assert photo["url"] == good["urls"]["regular"]  # with its ixid
    assert photo["photographer_url"] == (
        "https://unsplash.com/@test?utm_source=pantrio&utm_medium=referral"
    )
    elsewhere = unsplash_result("vegetable pulao")
    elsewhere["urls"]["regular"] = "https://example.com/pulao.jpg"
    assert photos.choose_unsplash([elsewhere], "Vegetable pulao") is None


# --------------------------------------------------
# 3. ONE PHOTO PER DISH NAME
# --------------------------------------------------


async def test_unsplash_photo_is_found_once_and_reported_once(session, dish_photos):
    results = [unsplash_result("a bowl of rice"), unsplash_result("dahi vada with chutney", "dv")]
    searched, _, reported = fake_sources(dish_photos, results)

    photo = await photos.photo_for(session, dish_photos, "Dahi vada", NOW)
    again = await photos.photo_for(session, dish_photos, "dahi  VADA", NOW)
    assert again.id == photo.id
    assert searched == ["Dahi vada"]  # the second look used the kept one
    assert photo.source == "unsplash"
    assert "photo-dv" in photo.url

    await photos.report_use(dish_photos, photo)
    await photos.report_use(dish_photos, photo)
    assert reported == ["https://api.unsplash.com/photos/dv/download?ixid=t"]


async def test_an_ai_picture_when_no_photo_shows_the_dish(session, dish_photos):
    _, drawn, reported = fake_sources(dish_photos, [unsplash_result("a bowl of rice")], PNG)

    photo = await photos.photo_for(session, dish_photos, "Test masala chaat", NOW)
    assert drawn == ["Test masala chaat"]
    assert photo.source == "ai"
    file_name = photo.url.removeprefix(photos.PHOTO_URL)
    assert photos.picture_path(dish_photos["folder"], file_name).read_bytes() == PNG
    await photos.report_use(dish_photos, photo)
    assert reported == []  # only Unsplash photos are reported


async def test_not_a_picture_is_not_kept(session, dish_photos):
    fake_sources(dish_photos, picture=b"<html>not a picture</html>")
    photo = await photos.photo_for(session, dish_photos, "Test dish", NOW)
    assert photo is None  # tried again next time
    assert not dish_photos["folder"].exists()


async def test_no_photo_is_looked_up_again_a_day_later(session, dish_photos):
    searched, _, _ = fake_sources(dish_photos)
    photo = await photos.photo_for(session, dish_photos, "Test dish", NOW)
    assert photo.source == "none"
    await photos.photo_for(session, dish_photos, "Test dish", NOW + timedelta(hours=1))
    assert len(searched) == 1
    await photos.photo_for(session, dish_photos, "Test dish", NOW + timedelta(days=2))
    assert len(searched) == 2


async def test_a_failed_search_is_not_kept_as_no_photo(session, dish_photos):
    fake_sources(dish_photos, search_fails=True)
    assert await photos.photo_for(session, dish_photos, "Test dish", NOW) is None
    assert photos.cached(session, "test dish") is None


def test_picture_names_are_checked(tmp_path):
    (tmp_path / "secret.txt").write_text("test", encoding="utf-8")
    assert photos.picture_path(tmp_path, "secret.txt") is None
    assert photos.picture_path(tmp_path, "../secret.txt") is None
    assert photos.picture_path(tmp_path, "0" * 32 + ".png") is None  # not there


def test_sources_come_from_settings(tmp_path):
    none = photos.make_photo_sources(Settings(_env_file=None, dish_photo_dir=str(tmp_path)))
    assert (none["search"], none["draw"]) == (None, None)
    both = photos.make_photo_sources(
        Settings(
            _env_file=None,
            unsplash_access_key="test-key",
            openai_api_key="test-key",
            image_model="test-image-model",
        )
    )
    assert both["search"] is not None and both["draw"] is not None
