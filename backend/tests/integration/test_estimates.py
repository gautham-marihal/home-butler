from datetime import date

import pytest
from sqlalchemy.orm import Session

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import EstimateSource
from home_butler.pantry import estimates, items
from home_butler.pantry.estimates import PackAnswer
from home_butler.pantry.plan import build_plan
from home_butler.pantry.usage import DAYS_PER_MONTH, RateSource
from tests.integration.helpers import READING, TODAY, estimate, make_household, stock


class TestPackAnswer:
    def test_answer_plans_right_away_without_an_ok(self, session: Session) -> None:
        hid = make_household(session, people=4)
        atta = items.add_item(session, hid, name="Atta", unit="kg")
        estimates.apply_pack_answer(session, PackAnswer(atta.id, 5, "kg", 21), on=TODAY)

        [line] = build_plan(session, hid, TODAY)

        assert line.rate is not None
        assert line.rate.source is RateSource.HOUSEHOLD
        assert line.rate.rate_per_person_day == pytest.approx(5000 / (21 * 4))
        assert atta.pack_size == 5000  # learned the usual pack from the answer
        assert line.estimate_basis == "5 kg lasts 21 days for 4"
        assert line.line is not None
        assert not line.awaiting_confirmation

    def test_household_items_say_so(self, session: Session) -> None:
        hid = make_household(session, people=3)
        soap = items.add_item(session, hid, name="Detergent", unit="kg", per_person=False)
        estimates.apply_pack_answer(session, PackAnswer(soap.id, 2, "kg", 40), on=TODAY)
        assert soap.estimate_basis == "2 kg lasts 40 days for the household"
        assert soap.estimated_rate == pytest.approx(50)

    def test_answer_needs_people(self, session: Session) -> None:
        hid = make_household(session, people=0)
        atta = items.add_item(session, hid, name="Atta", unit="kg")
        with pytest.raises(NotReadyError):
            estimates.apply_pack_answer(session, PackAnswer(atta.id, 5, "kg", 21), on=TODAY)


class TestEstimates:
    def test_unconfirmed_estimate_waits_and_is_never_ordered(self, session: Session) -> None:
        hid = make_household(session, people=2)
        ghee = items.add_item(session, hid, name="Ghee", unit="l")
        estimate(session, ghee.id, 0.25, "l")

        [line] = build_plan(session, hid, TODAY)

        assert line.awaiting_confirmation
        assert line.estimate_basis == "test estimate"
        assert line.line is None
        assert not line.needs_info

    def test_confirmed_estimate_plans_from_zero_stock(self, session: Session) -> None:
        hid = make_household(session, people=2)
        oil = items.add_item(session, hid, name="Oil", unit="l", pack_size=1)
        estimate(session, oil.id, DAYS_PER_MONTH * 0.05, "l")
        estimates.confirm_estimates(session, hid, on=TODAY)

        [line] = build_plan(session, hid, TODAY, cover_days=10)

        assert line.rate is not None
        assert line.rate.source is RateSource.ESTIMATE
        assert line.rate.rate_per_person_day == pytest.approx(50)
        assert line.stock == 0
        assert line.line is not None
        assert line.line.packs == 1  # 10 days x 2 x 50 ml = 1 l

    def test_household_answer_corrects_the_estimate(self, session: Session) -> None:
        hid = make_household(session, people=2)
        rice = items.add_item(session, hid, name="Rice", unit="kg")
        dal = items.add_item(session, hid, name="Dal", unit="kg")
        estimate(session, rice.id, 3, "kg")
        estimate(session, dal.id, 1, "kg")

        confirmed = estimates.confirm_estimates(
            session, hid, [PackAnswer(rice.id, 5, "kg", 25)], on=TODAY
        )

        assert [i.name for i in confirmed] == ["Dal", "Rice"]
        assert rice.estimated_rate == pytest.approx(100)  # 5 kg / 25 days / 2 people
        assert rice.estimate_source is EstimateSource.HOUSEHOLD
        assert dal.estimate_source is EstimateSource.PROFILE
        assert estimates.pending_estimates(session, hid) == []

    def test_a_week_of_real_history_takes_over(self, session: Session) -> None:
        hid = make_household(session, people=2)
        milk = items.add_item(session, hid, name="Milk", unit="l")
        estimate(session, milk.id, 30, "l")
        estimates.confirm_estimates(session, hid, on=TODAY)
        stock(session, milk.id, READING, date(2026, 12, 1), 10, unit="l")
        stock(session, milk.id, READING, date(2026, 12, 8), 7.2, unit="l")

        [line] = build_plan(session, hid, TODAY)

        assert line.rate is not None
        assert line.rate.source is RateSource.READINGS
        assert line.rate.rate_per_person_day == pytest.approx(200)  # 2.8 l over 14 person-days

    def test_correction_for_another_household_is_rejected(self, session: Session) -> None:
        hid = make_household(session, people=1)
        other = make_household(session, people=1)
        salt = items.add_item(session, other, name="Salt", unit="kg")
        with pytest.raises(NotFoundError):
            estimates.confirm_estimates(session, hid, [PackAnswer(salt.id, 1, "kg", 30)], on=TODAY)

    def test_confirming_needs_people(self, session: Session) -> None:
        hid = make_household(session, people=0)
        with pytest.raises(NotReadyError):
            estimates.confirm_estimates(session, hid, on=TODAY)
