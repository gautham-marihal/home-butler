import base64
import logging
import re
import uuid
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import httpx2
import openai
from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from home_butler.core.config import get_settings
from home_butler.core.text import name_key
from home_butler.db.models import DishPhoto

# A photo for each dish idea. First a real photo from Unsplash that shows the dish (its
# description must name it); else a picture drawn by OpenAI's image model (IMAGE_MODEL);
# else none, and the card shows no photo. One photo per dish name, kept in dish_photo.
#
# Unsplash's API rules (unsplash.com/documentation, checked 2026-12-26):
# - photos are shown from Unsplash's own address (images.unsplash.com), never copied;
# - the photographer and Unsplash are credited with links that carry utm parameters;
# - when a photo is used (a dish with it is planned), its download_location is called once;
# - the Access Key stays on the server.

log = logging.getLogger("home_butler.meals")

UNSPLASH_SEARCH = "https://api.unsplash.com/search/photos"
UNSPLASH_PHOTOS = "https://images.unsplash.com/"
UNSPLASH_API = "https://api.unsplash.com/"
UNSPLASH_SITE = "https://unsplash.com/"
UTM = "utm_source=pantrio&utm_medium=referral"
PER_PAGE = 10
TIMEOUT_S = 20.0
DRAW_TIMEOUT_S = 120.0
IMAGE_SIZE = "1024x1024"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
NONE_RETRY = timedelta(days=1)  # a dish without a photo is looked up again after this
PHOTO_URL = "/dish-photos/"  # where AI pictures are served (api/app.py)
FILE_NAME = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")
# Words that do not say which dish it is
STOP_WORDS = {
    "and", "with", "the", "for", "style", "homemade", "home", "made", "easy", "quick",
    "mini", "spicy", "crispy", "classic", "simple", "fresh",
}  # fmt: skip
DRAW_PROMPT = (
    'An appetising photo of the dish "{name}", home-cooked and served on a plate on a '
    "kitchen table, soft natural light. No text, no people, no hands."
)


# --------------------------------------------------
# 1. THE PHOTO SOURCES
# --------------------------------------------------


def secret(value):
    return value.get_secret_value() if value is not None else ""


def make_photo_sources(settings):
    # {"search": async (name) -> Unsplash results, or None when UNSPLASH_ACCESS_KEY is empty,
    #  "report": async (download_location) -> None, or None,
    #  "draw": async (name) -> image bytes or None, or None when IMAGE_MODEL is empty,
    #  "folder": Path for AI pictures}
    sources = {"search": None, "report": None, "draw": None}
    sources["folder"] = Path(settings.dish_photo_dir)

    key = secret(settings.unsplash_access_key)
    if key:
        headers = {"Authorization": f"Client-ID {key}", "Accept-Version": "v1"}

        async def search(name):
            params = {
                "query": name,
                "per_page": PER_PAGE,
                "content_filter": "high",
                "orientation": "landscape",
            }
            async with httpx2.AsyncClient(timeout=TIMEOUT_S) as http:
                answer = await http.get(UNSPLASH_SEARCH, params=params, headers=headers)
                answer.raise_for_status()
                return answer.json().get("results") or []

        async def report(download_location):
            async with httpx2.AsyncClient(timeout=TIMEOUT_S) as http:
                answer = await http.get(download_location, headers=headers)
                answer.raise_for_status()

        sources["search"] = search
        sources["report"] = report

    api_key = secret(settings.openai_api_key)
    if api_key and settings.image_model:
        client = AsyncOpenAI(api_key=api_key, timeout=DRAW_TIMEOUT_S)
        model = settings.image_model

        async def draw(name):
            answer = await client.images.generate(
                model=model, prompt=DRAW_PROMPT.format(name=name), size=IMAGE_SIZE, n=1
            )
            picture = answer.data[0] if answer.data else None
            if picture is None:
                return None
            if picture.b64_json:
                return base64.b64decode(picture.b64_json)
            if picture.url and picture.url.startswith("https://"):
                async with httpx2.AsyncClient(timeout=TIMEOUT_S) as http:
                    got = await http.get(picture.url)
                    got.raise_for_status()
                    return got.content
            return None

        sources["draw"] = draw
    return sources


@lru_cache
def shared_sources():
    # The photo sources from .env, shared by the web app and the agent (tests replace them)
    return make_photo_sources(get_settings())


# --------------------------------------------------
# 2. DOES AN UNSPLASH PHOTO SHOW THE DISH?
# --------------------------------------------------


def words(text):
    return re.findall(r"[a-z]+", (text or "").lower())


def key_words(name):
    # "Paneer tikka skewers" -> ["paneer", "tikka", "skewers"]
    return [w for w in words(name) if len(w) >= 3 and w not in STOP_WORDS]


def has_word(found, word):
    # "samosa" matches "samosas" and the other way round
    return word in found or word + "s" in found or (word.endswith("s") and word[:-1] in found)


def shows_dish(result, name):
    # Every word that names the dish is in the photo's own description
    wanted = key_words(name)
    found = set(words(result.get("alt_description")) + words(result.get("description")))
    return bool(wanted) and all(has_word(found, w) for w in wanted)


def with_utm(url):
    joiner = "&" if "?" in url else "?"
    return f"{url}{joiner}{UTM}"


def unsplash_photo(result):
    # The fields kept from one Unsplash result, or None when its addresses are not Unsplash's
    url = (result.get("urls") or {}).get("regular") or ""
    user = result.get("user") or {}
    profile = (user.get("links") or {}).get("html") or ""
    download = (result.get("links") or {}).get("download_location") or ""
    if not (
        url.startswith(UNSPLASH_PHOTOS)
        and profile.startswith(UNSPLASH_SITE)
        and download.startswith(UNSPLASH_API)
        and user.get("name")
    ):
        return None
    return {
        "source": "unsplash",
        "url": url[:600],  # as given, with its ixid
        "alt": (result.get("alt_description") or "")[:300] or None,
        "photographer": user["name"][:120],
        "photographer_url": with_utm(profile)[:300],
        "download_location": download[:300],
    }


def choose_unsplash(results, name):
    for result in results:
        if shows_dish(result, name):
            photo = unsplash_photo(result)
            if photo is not None:
                return photo
    return None


# --------------------------------------------------
# 3. AI PICTURES ON DISK
# --------------------------------------------------


def image_type(data):
    # The file type from the first bytes; None when it is not a picture we serve
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_picture(folder, data):
    # Saves the picture under a new random name; returns the address it is served at
    kind = image_type(data)
    if kind is None or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("The image model did not return a picture")
    folder.mkdir(parents=True, exist_ok=True)
    file_name = f"{uuid.uuid4().hex}.{kind}"
    (folder / file_name).write_bytes(data)
    return PHOTO_URL + file_name


def picture_path(folder, file_name):
    # The file for /dish-photos/{file_name}, or None for any other name
    if not FILE_NAME.match(file_name):
        return None
    path = folder / file_name
    return path if path.is_file() else None


# --------------------------------------------------
# 4. ONE PHOTO PER DISH NAME
# --------------------------------------------------


async def find_photo(sources, name):
    # (fields, failed): the photo's fields, or None; failed when a service did not answer
    failed = False
    if sources["search"] is not None:
        try:
            photo = choose_unsplash(await sources["search"](name), name)
            if photo is not None:
                return photo, False
        except (httpx2.HTTPError, ValueError) as exc:
            log.warning("unsplash search failed: %s", type(exc).__name__)
            failed = True

    if sources["draw"] is not None:
        try:
            data = await sources["draw"](name)
            if data:
                url = save_picture(sources["folder"], data)
                return {"source": "ai", "url": url, "alt": f"AI picture of {name}"[:300]}, False
        except (openai.OpenAIError, httpx2.HTTPError, ValueError, OSError) as exc:
            log.warning("dish picture failed: %s", type(exc).__name__)
            failed = True
    return None, failed


def cached(session, key):
    return session.scalar(select(DishPhoto).where(DishPhoto.name_key == key))


def fill(photo, fields, now):
    photo.source = fields.get("source", "none")
    for name in ("url", "alt", "photographer", "photographer_url", "download_location"):
        setattr(photo, name, fields.get(name))
    photo.used_reported = False
    photo.created_at = now


async def photo_for(session, sources, name, now):
    # The dish's photo (a DishPhoto, maybe of source "none"), or None when a service failed
    # and nothing is known yet: then the next look tries again.
    key = name_key(name)[:120]
    photo = cached(session, key)
    if photo is not None and (photo.source != "none" or now - photo.created_at < NONE_RETRY):
        return photo

    fields, failed = await find_photo(sources, name)
    if fields is None:
        if failed:
            return photo
        fields = {"source": "none"}

    if photo is None:
        photo = DishPhoto(name_key=key)
        fill(photo, fields, now)
        try:
            with session.begin_nested():
                session.add(photo)
        except IntegrityError:
            return cached(session, key)  # found at the same time by another request
    else:
        fill(photo, fields, now)
    session.flush()
    return photo


async def report_use(sources, photo):
    # Unsplash counts a photo as used when a dish with it is planned (once per photo)
    if (
        photo is None
        or photo.source != "unsplash"
        or photo.used_reported
        or not photo.download_location
        or sources["report"] is None
    ):
        return
    try:
        await sources["report"](photo.download_location)
        photo.used_reported = True
    except httpx2.HTTPError as exc:
        log.warning("unsplash download report failed: %s", type(exc).__name__)
