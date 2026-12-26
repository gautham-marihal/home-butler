from home_butler.agent.tools import TOOLS
from home_butler.api import app as app_module
from home_butler.meals import photos
from tests.agent_fakes import say, use
from tests.api.test_agent_api import run_tools, use_model, zepto_home
from tests.api.test_web_api import (
    NEIGHBOUR,
    OWNER,
    bearer,
    home_on_telegram,
    on_telegram,
    post_ok,
    web,  # noqa: F401 (a fixture)
)
from tests.integration.test_dish_photos import PNG, fake_sources, unsplash_result
from tests.zepto_fakes import zepto_product

# Party ideas and the food plan through the agent's tools and the web app. Every recipe,
# guest count, product and photo here is a test input.


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def ingredient(name, amount, unit, staple=False):
    return {"name": name, "amount": amount, "unit": unit, "staple": staple}


def dish(name, ingredients):
    return {
        "name": name,
        "kind": "Starter",
        "minutes": 25,
        "time_note": None,
        "tags": ["Vegetarian"],
        "serves": 4,
        "ingredients": ingredients,
        "steps": ["Test step"],
    }


TIKKA = dish(
    "Test paneer tikka", [ingredient("Paneer", 400, "g"), ingredient("Salt", None, None, True)]
)
CHAAT = dish("Test chana chaat", [ingredient("Chickpeas", 200, "g")])


def ideas_call(guests=5):
    return (
        "suggest_dishes",
        {
            "title": "Test party snacks",
            "day": "2026-12-19",
            "meal": "snacks",
            "guests": guests,
            "dishes": [TIKKA, CHAAT],
            "follow_ups": ["Show lunch ideas"],
        },
    )


def get_ok(client, url, user_id=OWNER):
    response = client.get(url, headers=bearer(user_id))
    assert response.status_code == 200, response.text
    return response.json()


def board_ids(client):
    board = get_ok(client, "/web/list")["dishes"]
    return {d["name"]: d["id"] for d in board["dishes"]}


# --------------------------------------------------
# 2. THE AGENT'S TOOLS
# --------------------------------------------------


def strict_problems(schema, where):
    # OpenAI's strict mode: every object lists all its properties as required, no extras
    problems = []
    kinds = schema.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    if "object" in kinds:
        if schema.get("additionalProperties") is not False:
            problems.append(f"{where}: additionalProperties")
        if sorted(schema.get("required", [])) != sorted(schema.get("properties", {})):
            problems.append(f"{where}: required")
        for name, sub in schema.get("properties", {}).items():
            problems += strict_problems(sub, f"{where}.{name}")
    if "array" in kinds:
        if "items" not in schema:
            problems.append(f"{where}: items")
        else:
            problems += strict_problems(schema["items"], f"{where}[]")
    return problems


def test_every_tool_schema_is_strict():
    problems = []
    for tool in TOOLS:
        problems += strict_problems(tool["parameters"], tool["name"])
    assert problems == []


def test_ideas_plan_and_cooked_through_the_agent(client, session):
    hid = home_on_telegram(client, session)  # 2 people (test household)
    (ideas,) = run_tools(client, hid, ideas_call())
    assert ideas["people"] == 7
    assert [d["name"] for d in ideas["dishes"]] == ["Test paneer tikka", "Test chana chaat"]
    assert ideas["dishes"][0]["to_buy"] == ["Paneer"]
    assert ideas["dishes"][0]["at_home"] == "1 of 2"  # salt

    planned, people, plan = run_tools(
        client,
        hid,
        ("plan_dishes", {"names": ["Test paneer tikka"], "planned": True}),
        ("set_dish_people", {"names": ["Test paneer tikka"], "people": 8}),
        ("food_plan", {}),
    )
    assert planned == {"planned": ["Test paneer tikka"]}
    assert people["people"] == 8
    assert [(d["name"], d["people"], str(d["day"])) for d in plan["planned"]] == [
        ("Test paneer tikka", 8, "2026-12-19")
    ]

    # Paneer is not a tracked item: nothing to take off yet
    (cooked,) = run_tools(
        client, hid, ("mark_dish_cooked", {"name": "Test paneer tikka", "used": None})
    )
    assert cooked["taken_off"] == []
    (refused,) = run_tools(
        client, hid, ("mark_dish_cooked", {"name": "Test paneer tikka", "used": None})
    )
    assert "already" in refused["error"]


def test_ideas_need_the_household_first(client):
    hid = client.post("/api/households", json={"name": "Test empty home"}).json()["id"]
    (refused,) = run_tools(client, hid, ideas_call())
    assert "people who live here" in refused["error"]


def test_the_web_turn_says_ideas_are_shown(client, session, web):  # noqa: F811
    home_on_telegram(client, session)
    use_model(client, [use([ideas_call()]), say("Test reply")])
    turn = post_ok(client, "/web/messages", json={"text": "Test: 5 guests on Saturday"})
    assert turn["dishes_shown"] is True
    assert turn["follow_ups"] == ["Show lunch ideas"]
    assert [d["name"] for d in turn["list"]["dishes"]["dishes"]] == [
        "Test paneer tikka",
        "Test chana chaat",
    ]


def test_missing_ingredients_from_the_agent(client, session):
    hid, zepto = zepto_home(client, session)
    zepto.catalogue["paneer"] = [zepto_product("pv-paneer", "Test Paneer", 9000, "200 g")]
    zepto.catalogue["chickpeas"] = []
    run_tools(client, hid, ideas_call(guests=2))
    (added,) = run_tools(
        client, hid, ("add_dish_ingredients", {"names": ["Test paneer tikka", "Test chana chaat"]})
    )
    # 2 at home + 2 guests: 400 g for 4 -> 400 g: two 200 g packs
    assert added["added"] == [{"for": "Paneer", "product": "Test Paneer", "packs": 2}]
    assert added["not_added"] == [{"for": "Chickpeas", "why": "Not found on Zepto"}]
    (plan,) = run_tools(client, hid, ("food_plan", {}))
    assert len(plan["planned"]) == 2  # adding the ingredients planned them


# --------------------------------------------------
# 3. THE WEB APP
# --------------------------------------------------


def test_food_plan_on_the_web(client, session, web, dish_photos):  # noqa: F811
    hid = home_on_telegram(client, session)
    item = client.post(f"/api/households/{hid}/items", json={"name": "Paneer", "unit": "g"}).json()
    client.post(
        f"/api/items/{item['id']}/stock-events",
        json={"kind": "reading", "day": "2026-12-15", "amount": 1, "unit": "kg"},
    )
    run_tools(client, hid, ideas_call(guests=2))
    ids = board_ids(client)
    tikka = ids["Test paneer tikka"]
    _, _, reported = fake_sources(
        dish_photos, [unsplash_result("test paneer tikka on a plate", "pt")]
    )

    photo = get_ok(client, f"/web/dishes/{tikka}/photo")["photo"]
    assert photo["source"] == "unsplash"
    assert photo["photographer"] == "Test Photographer"

    meals = post_ok(client, f"/web/dishes/{tikka}/plan")["meals"]
    assert [d["name"] for d in meals["planned"]] == ["Test paneer tikka"]
    assert len(reported) == 1  # Unsplash is told the photo is used

    response = client.put(f"/web/dishes/{tikka}/people", json={"people": 6}, headers=bearer(OWNER))
    assert response.status_code == 200, response.text
    (planned,) = response.json()["meals"]["planned"]
    paneer = planned["ingredients"][0]
    assert (paneer["text"], paneer["state"], paneer["take_off"]["text"]) == (
        "600 g",
        "at_home",
        "600 g",
    )

    used = {"used": [{"name": "Paneer", "amount": 500, "unit": "g"}]}
    meals = post_ok(client, f"/web/dishes/{tikka}/cooked", json=used)["meals"]
    assert meals["planned"] == []
    assert [u["text"] for u in meals["cooked"][0]["used"]] == ["500 g"]
    events = client.get(f"/api/items/{item['id']}/stock-events").json()
    assert [(e["kind"], e["amount"]) for e in events if e["kind"] == "cooked"] == [("cooked", 500)]

    meals = post_ok(client, f"/web/dishes/{tikka}/uncook")["meals"]
    assert [d["name"] for d in meals["planned"]] == ["Test paneer tikka"]

    closed = post_ok(client, "/web/dishes/close")
    assert closed["list"]["dishes"] is None
    assert [d["name"] for d in closed["meals"]["planned"]] == ["Test paneer tikka"]


def test_dishes_are_only_for_their_household(client, session, web):  # noqa: F811
    hid = home_on_telegram(client, session)
    run_tools(client, hid, ideas_call())
    tikka = board_ids(client)["Test paneer tikka"]
    other = client.post("/api/households", json={"name": "Test other home"}).json()["id"]
    client.post(f"/api/households/{other}/members", json={"name": "C"})
    on_telegram(session, other, NEIGHBOUR)

    for method, url in (
        ("post", f"/web/dishes/{tikka}/plan"),
        ("get", f"/web/dishes/{tikka}/photo"),
        ("post", f"/web/dishes/{tikka}/cooked"),
    ):
        response = client.request(method, url, headers=bearer(NEIGHBOUR), json={})
        assert response.status_code == 404, url
    assert client.get("/web/meals").status_code == 401


def test_add_missing_on_the_web(client, session, web):  # noqa: F811
    hid, zepto = zepto_home(client, session)
    on_telegram(session, hid, OWNER)
    zepto.catalogue["paneer"] = [zepto_product("pv-paneer", "Test Paneer", 9000, "200 g")]
    zepto.catalogue["chickpeas"] = [zepto_product("pv-chana", "Test Chickpeas", 5000, "500 g")]
    run_tools(client, hid, ideas_call(guests=2))
    ids = board_ids(client)

    answer = post_ok(client, "/web/dishes/add-missing", json={"dish_ids": list(ids.values())})
    assert {a["for"]: a["packs"] for a in answer["added"]} == {"Paneer": 2, "Chickpeas": 1}
    assert len(answer["meals"]["planned"]) == 2
    on_list = [p for p in answer["list"]["board"]["picks"] if p["status"] == "added"]
    assert {p["wanted"] for p in on_list} == {"Paneer", "Chickpeas"}

    response = client.post("/web/dishes/add-missing", json={"dish_ids": []}, headers=bearer(OWNER))
    assert response.status_code == 422


def test_ai_pictures_are_served_with_their_type(client, dish_photos):
    file_name = photos.save_picture(dish_photos["folder"], PNG).removeprefix(photos.PHOTO_URL)
    response = client.get(f"/dish-photos/{file_name}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == PNG
    assert client.get("/dish-photos/..%2Fhome_butler.db").status_code == 404
    assert client.get("/dish-photos/not-a-picture.txt").status_code == 404
    assert "https://images.unsplash.com" in app_module.APP_POLICY
