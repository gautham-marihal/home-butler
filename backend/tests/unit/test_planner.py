import pytest

from home_butler.pantry.planner import PlanLine, days_left, plan_item


def test_days_left() -> None:
    assert days_left(stock=1200, rate_per_person_day=100, people=4) == 3


def test_days_left_is_none_when_nothing_is_used() -> None:
    assert days_left(stock=1200, rate_per_person_day=0, people=4) is None


def test_plan_buys_the_shortfall_for_the_cover_window() -> None:
    line = plan_item(stock=500, rate_per_person_day=100, headcounts=[2] * 7)
    assert line == PlanLine(stock=500, need=1400, shortfall=900, packs=None, order_amount=900)


def test_plan_rounds_up_to_whole_packs() -> None:
    line = plan_item(stock=500, rate_per_person_day=100, headcounts=[2] * 7, pack_size=500)
    assert line.packs == 2
    assert line.order_amount == 1000


def test_plan_does_not_round_up_exact_pack_multiples() -> None:
    line = plan_item(stock=0, rate_per_person_day=0.1, headcounts=[3] * 10, pack_size=1)
    assert line.packs == 3


def test_plan_follows_guests_and_people_away() -> None:
    line = plan_item(stock=0, rate_per_person_day=100, headcounts=[2, 4, 4, 1])
    assert line.need == 1100


def test_plan_orders_nothing_when_stock_is_enough() -> None:
    line = plan_item(stock=5000, rate_per_person_day=100, headcounts=[2] * 7, pack_size=1000)
    assert (line.shortfall, line.packs, line.order_amount) == (0, 0, 0)


def test_plan_rejects_bad_pack_size() -> None:
    with pytest.raises(ValueError):
        plan_item(stock=0, rate_per_person_day=1, headcounts=[1], pack_size=0)
