import pytest

from home_butler import __version__


def make_home(client, people, **settings):
    # A test household with `people` members and the given settings
    hid = client.post("/api/households", json={"name": "Our home"}).json()["id"]
    if settings:
        assert client.patch(f"/api/households/{hid}", json=settings).status_code == 200
    for i in range(people):
        response = client.post(f"/api/households/{hid}/members", json={"name": f"P{i}"})
        assert response.status_code == 201
    return hid


def add_item(client, hid, **fields):
    response = client.post(f"/api/households/{hid}/items", json=fields)
    assert response.status_code == 201, response.text
    return response.json()


def test_health_and_request_id(client):
    response = client.get("/health", headers={"X-Request-ID": "abc123"})
    assert response.json() == {"status": "ok", "version": __version__}
    assert response.headers["X-Request-ID"] == "abc123"
    assert client.get("/health").headers["X-Request-ID"]


def test_unsafe_request_ids_are_not_kept(client):
    # The id goes into the logs, so only short plain ones are kept
    for given in ("a" * 65, "<script>", "a b"):
        kept = client.get("/health", headers={"X-Request-ID": given}).headers["X-Request-ID"]
        assert kept != given and len(kept) == 12


def test_security_headers(client):
    headers = client.get("/health").headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "microphone=(self)" in headers["Permissions-Policy"]
    policy = headers["Content-Security-Policy"]
    assert "script-src 'self' https://telegram.org" in policy
    assert "frame-ancestors 'self' https://web.telegram.org" in policy
    assert "Cache-Control" not in headers

    # Household data is never cached; the admin docs keep loading from their CDN
    assert client.get("/web/me").headers["Cache-Control"] == "no-store"
    docs = client.get("/docs")
    assert docs.status_code == 200 and "Content-Security-Policy" not in docs.headers


# --------------------------------------------------
# 1. HOUSEHOLDS
# --------------------------------------------------


def test_settings_budget_and_profile(client):
    hid = make_home(client, people=0)
    household = client.patch(
        f"/api/households/{hid}",
        json={
            "order_every_days": 7,
            "buffer_days": 1,
            "weekly_budget": "2500.50",
            "staple": "both",
        },
    ).json()
    assert household["timezone"] == "Asia/Kolkata"
    assert (household["order_every_days"], household["buffer_days"]) == (7, 1)
    assert household["weekly_budget"] == "2500.50"
    assert household["staple"] == "both"

    cleared = client.patch(f"/api/households/{hid}", json={"weekly_budget": None}).json()
    assert cleared["weekly_budget"] is None
    assert cleared["order_every_days"] == 7  # untouched


def test_bad_time_zone_is_422(client):
    response = client.post("/api/households", json={"name": "X", "timezone": "Nowhere"})
    assert response.status_code == 422


def test_members(client):
    hid = make_home(client, people=0)
    member = client.post(
        f"/api/households/{hid}/members",
        json={
            "name": "Ravi",
            "age_group": "senior",
            "diet": "eggetarian",
            "telegram_user_id": 7,
        },
    ).json()
    assert (member["age_group"], member["diet"]) == ("senior", "eggetarian")

    updated = client.patch(f"/api/members/{member['id']}", json={"diet": "veg"}).json()
    assert updated["diet"] == "veg"
    assert len(client.get(f"/api/households/{hid}/members").json()) == 1

    same_telegram = client.post(
        f"/api/households/{hid}/members", json={"name": "Copy", "telegram_user_id": 7}
    )
    assert same_telegram.status_code == 409

    assert client.delete(f"/api/members/{member['id']}").status_code == 204
    assert client.get(f"/api/households/{hid}/members").json() == []


def test_guests(client):
    hid = make_home(client, people=1)
    change = client.post(
        f"/api/households/{hid}/headcount-changes",
        json={"start": "2026-12-20", "end": "2026-12-21", "delta": 2},
    ).json()
    assert len(client.get(f"/api/households/{hid}/headcount-changes").json()) == 1
    assert client.delete(f"/api/headcount-changes/{change['id']}").status_code == 204


# --------------------------------------------------
# 2. ITEMS
# --------------------------------------------------


def test_crud_aliases_and_lookup(client):
    hid = make_home(client, people=1)
    atta = add_item(client, hid, name="Atta", unit="kg", category="Staples", pack_size=5)
    assert (atta["unit"], atta["pack_size"], atta["per_person"]) == ("g", 5000, True)

    alias = client.post(f"/api/items/{atta['id']}/aliases", json={"alias": "Wheat flour"})
    assert alias.status_code == 201
    found = client.get(f"/api/households/{hid}/items/lookup", params={"name": "wheat FLOUR"})
    assert found.json()["id"] == atta["id"]
    assert [a["alias"] for a in found.json()["aliases"]] == ["Wheat flour"]

    duplicate = client.post(f"/api/households/{hid}/items", json={"name": "ATTA", "unit": "kg"})
    assert duplicate.status_code == 409

    updated = client.patch(f"/api/items/{atta['id']}", json={"shelf_life_days": 90}).json()
    assert updated["shelf_life_days"] == 90

    assert client.delete(f"/api/aliases/{alias.json()['id']}").status_code == 204
    lookup = client.get(f"/api/households/{hid}/items/lookup", params={"name": "wheat flour"})
    assert lookup.status_code == 404
    assert client.delete(f"/api/items/{atta['id']}").status_code == 204
    assert client.get(f"/api/households/{hid}/items").json() == []


def test_stock_events_can_be_undone(client):
    hid = make_home(client, people=1)
    rice = add_item(client, hid, name="Rice", unit="kg")
    event = client.post(
        f"/api/items/{rice['id']}/stock-events",
        json={"kind": "reading", "day": "2026-12-15", "amount": 2, "unit": "kg"},
    ).json()
    assert len(client.get(f"/api/items/{rice['id']}/stock-events").json()) == 1
    assert client.delete(f"/api/stock-events/{event['id']}").status_code == 204
    assert client.get(f"/api/items/{rice['id']}/stock-events").json() == []


def test_bad_unit_is_422(client):
    hid = make_home(client, people=1)
    response = client.post(f"/api/households/{hid}/items", json={"name": "Salt", "unit": "cup"})
    assert response.status_code == 422
    assert "Unknown unit" in response.json()["detail"]


# --------------------------------------------------
# 3. PLAN
# --------------------------------------------------


def test_cover_comes_from_the_schedule(client):
    hid = make_home(client, people=2, order_every_days=10, buffer_days=2)
    milk = add_item(client, hid, name="Milk", unit="l", shelf_life_days=2)
    rice = add_item(client, hid, name="Rice", unit="kg")
    for item, body in (
        (milk, {"pack_amount": 1, "unit": "l", "lasts_days": 1}),
        (rice, {"pack_amount": 5, "unit": "kg", "lasts_days": 25}),
    ):
        assert client.put(f"/api/items/{item['id']}/pack-lasts", json=body).status_code == 200

    lines = {line["name"]: line for line in client.get(f"/api/households/{hid}/plan").json()}

    assert lines["Rice"]["cover_days"] == 12
    assert lines["Milk"]["cover_days"] == 2  # spoils sooner
    assert lines["Rice"]["rate_source"] == "household"


def test_plan_needs_a_schedule_or_cover_days(client):
    hid = make_home(client, people=1)
    assert client.get(f"/api/households/{hid}/plan").status_code == 409
    assert client.get(f"/api/households/{hid}/plan", params={"cover_days": 7}).status_code == 200


def test_plan_without_people_is_409(client):
    hid = make_home(client, people=0, order_every_days=7)
    assert client.get(f"/api/households/{hid}/plan").status_code == 409


def test_unknown_household_is_404(client):
    assert client.get("/api/households/999").status_code == 404
    assert client.get("/api/households/999/plan").status_code == 404


# --------------------------------------------------
# 4. ESTIMATES
# --------------------------------------------------


def test_confirmed_once_then_planned(client):
    hid = make_home(client, people=2, order_every_days=7)
    ghee = add_item(client, hid, name="Ghee", unit="l", pack_size=1)
    oil = add_item(client, hid, name="Oil", unit="l")
    for item, amount in ((ghee, 0.5), (oil, 1)):
        response = client.put(
            f"/api/items/{item['id']}/estimate",
            json={"monthly_amount": amount, "unit": "l", "basis": "2 adults, veg"},
        )
        assert response.json()["estimate_set_on"] == "2026-12-15"

    lines = client.get(f"/api/households/{hid}/plan").json()
    assert all(line["awaiting_confirmation"] and line["packs"] is None for line in lines)

    pending = client.get(f"/api/households/{hid}/estimates/pending").json()
    ghee_pending = next(p for p in pending if p["name"] == "Ghee")
    assert ghee_pending["household_monthly_amount"] == pytest.approx(1000)
    assert ghee_pending["pack_lasts_days"] == pytest.approx(30.4375)

    confirmed = client.post(
        f"/api/households/{hid}/estimates/confirm",
        json={
            "corrections": [{"item_id": oil["id"], "pack_amount": 1, "unit": "l", "lasts_days": 20}]
        },
    ).json()
    assert {i["name"]: i["estimate_source"] for i in confirmed} == {
        "Ghee": "profile",
        "Oil": "household",
    }
    lines = {line["name"]: line for line in client.get(f"/api/households/{hid}/plan").json()}
    assert lines["Ghee"]["rate_source"] == "estimate"
    assert lines["Oil"]["rate_source"] == "household"


# --------------------------------------------------
# 5. SPENDING
# --------------------------------------------------


def test_purchase_restocks_and_shows_in_spending(client):
    hid = make_home(client, people=2, weekly_budget="1000")
    atta = add_item(client, hid, name="Atta", unit="kg", category="Staples")
    atta_line = {
        "description": "Atta 5 kg",
        "price": "300",
        "item_id": atta["id"],
        "amount": 5,
        "unit": "kg",
    }
    response = client.post(
        f"/api/households/{hid}/purchases",
        json={
            "source": "swiggy",
            "external_id": "SW-42",
            "bought_on": "2026-12-14",
            "total": "1250.00",
            "lines": [
                atta_line,
                {"description": "Paneer", "price": "900", "category": "Dairy"},
            ],
        },
    )
    assert response.status_code == 201, response.text
    purchase = response.json()
    assert purchase["total"] == "1250.00"
    assert len(client.get(f"/api/items/{atta['id']}/stock-events").json()) == 1

    again = client.post(
        f"/api/households/{hid}/purchases",
        json={
            "source": "swiggy",
            "external_id": "SW-42",
            "bought_on": "2026-12-14",
            "total": "1",
        },
    )
    assert again.status_code == 409

    [week] = client.get(f"/api/households/{hid}/spending", params={"weeks": 1}).json()
    assert week["week_start"] == "2026-12-14"
    assert week["total"] == "1250.00"
    assert week["by_category"] == {
        "Dairy": "900.00",
        "Fees and discounts": "50.00",
        "Staples": "300.00",
    }
    assert (week["budget"], week["over_budget"]) == ("1000.00", True)

    assert len(client.get(f"/api/households/{hid}/purchases").json()) == 1
    assert client.delete(f"/api/purchases/{purchase['id']}").status_code == 204
    assert client.get(f"/api/items/{atta['id']}/stock-events").json() == []


def test_household_phone_is_cleaned(client):
    hid = make_home(client, 1)
    saved = client.patch(f"/api/households/{hid}", json={"phone": "+91 90000 00001"})
    assert saved.json()["phone"] == "9000000001"  # a test number, kept as 10 digits
    wrong = client.patch(f"/api/households/{hid}", json={"phone": "12345"})
    assert wrong.status_code == 422
    cleared = client.patch(f"/api/households/{hid}", json={"phone": None})
    assert cleared.json()["phone"] is None
