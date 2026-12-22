from sqlalchemy import select, update

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.money import to_rupees
from home_butler.db.models import (
    AgentConfirmation,
    CheckoutStatus,
    ConfirmationStatus,
    SwiggyCheckout,
)
from home_butler.swiggy import checkout as checkout_service
from home_butler.swiggy.accounts import get_account
from home_butler.swiggy.cart import get_checkout

# Orders the agent proposes and only the household can place.
# The model calls propose; the app shows the summary with Confirm and Decline buttons, and
# confirm places the order through the guarded checkout. A proposal is decided only once:
# pending -> decided is a single UPDATE, so a double tap cannot order twice.

# The checkout is still as it was reviewed (or was replaced): nothing reached Swiggy
NOTHING_SENT = (CheckoutStatus.REVIEWED, CheckoutStatus.SUPERSEDED)
OUTCOME_LENGTH = 500


# --------------------------------------------------
# 1. THE AGENT PROPOSES AN ORDER
# --------------------------------------------------


def summary_text(checkout, address, payment):
    lines = []
    for line in checkout.lines:
        text = f"{line['quantity']} x {line['name']}"
        if line["variant"]:
            text += f" ({line['variant']})"
        lines.append(text)

    lines.append(f"Total: Rs {to_rupees(checkout.total_paise)}")
    lines.append(f"Deliver to: {address or 'the chosen Swiggy address'}")
    lines.append(f"Pay with: {payment}")
    return "\n".join(lines)


async def propose(
    session, gateway, household_id, conversation_id, checkout_id, payment_choice, now
):
    checkout = checkout_service.household_checkout(session, household_id, checkout_id)
    if checkout.status != CheckoutStatus.REVIEWED:
        raise ConflictError(f"This cart is {checkout.status}; build and review a new one")

    # The payment must be one Swiggy offers for this cart now
    choices = await checkout_service.list_payment_choices(session, gateway, household_id, now=now)
    choice = None
    for offered in choices:
        if offered["id"] == payment_choice:
            choice = offered
            break
    if choice is None:
        raise ConflictError("That payment option is not offered now; check payment_options")

    # One open proposal per household: the newest replaces the others (the agent knows)
    session.execute(
        update(AgentConfirmation)
        .where(
            AgentConfirmation.household_id == household_id,
            AgentConfirmation.status == ConfirmationStatus.PENDING,
        )
        .values(status=ConfirmationStatus.SUPERSEDED, decided_at=now, reported=True)
    )

    address = get_account(session, household_id).address_label
    proposal = AgentConfirmation(
        household_id=household_id,
        conversation_id=conversation_id,
        checkout_id=checkout.id,
        payment_choice=choice["id"],
        summary=summary_text(checkout, address, choice["label"]),
        status=ConfirmationStatus.PENDING,
        created_at=now,
    )
    session.add(proposal)
    session.flush()
    return proposal


# --------------------------------------------------
# 2. FIND PROPOSALS
# --------------------------------------------------


def get_confirmation(session, household_id, confirmation_id):
    proposal = session.get(AgentConfirmation, confirmation_id)
    if proposal is None or proposal.household_id != household_id:
        raise NotFoundError(f"Order proposal {confirmation_id} not found")
    return proposal


def pending(session, conversation_id):
    # Proposals waiting for a tap whose cart can still be ordered (a newer cart replaces it)
    return list(
        session.scalars(
            select(AgentConfirmation)
            .join(SwiggyCheckout, SwiggyCheckout.id == AgentConfirmation.checkout_id)
            .where(
                AgentConfirmation.conversation_id == conversation_id,
                AgentConfirmation.status == ConfirmationStatus.PENDING,
                SwiggyCheckout.status == CheckoutStatus.REVIEWED,
            )
            .order_by(AgentConfirmation.id)
        )
    )


# --------------------------------------------------
# 3. THE HOUSEHOLD CONFIRMS OR DECLINES
# --------------------------------------------------


def decide(session, proposal, status, now):
    # Move a pending proposal to `status` in one UPDATE; refuse if it was already decided
    decided = session.scalar(
        update(AgentConfirmation)
        .where(
            AgentConfirmation.id == proposal.id,
            AgentConfirmation.status == ConfirmationStatus.PENDING,
        )
        .values(status=status, decided_at=now)
        .returning(AgentConfirmation.id)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.refresh(proposal)
    if decided is None:
        raise ConflictError(f"This order proposal is already {proposal.status}")


async def confirm(session, gateway, household_id, confirmation_id, now):
    # The household's tap on Confirm: place the order through the guarded checkout.
    # Returns (proposal, outcome) where outcome is the checkout's {"checkout", "message"}.
    proposal = get_confirmation(session, household_id, confirmation_id)
    decide(session, proposal, ConfirmationStatus.CONFIRMED, now)

    try:
        outcome = await checkout_service.place_order(
            session,
            gateway,
            household_id,
            proposal.checkout_id,
            payment_choice=proposal.payment_choice,
            confirmed=True,
            now=now,
        )
    except BaseException as exc:
        after_failure(session, proposal, exc)
        raise

    message = outcome["message"] or f"Order {outcome['checkout'].status}"
    proposal.outcome = message[:OUTCOME_LENGTH]
    session.commit()
    return proposal, outcome


def after_failure(session, proposal, exc):
    session.rollback()
    checkout = get_checkout(session, proposal.checkout_id)

    if checkout.status not in NOTHING_SENT:
        # The order may have gone out: the proposal stays confirmed, never offered again
        message = checkout.message or checkout_service.UNCLEAR_MESSAGE
        proposal.outcome = message[:OUTCOME_LENGTH]
    elif isinstance(exc, ValueError):
        # Refused before sending (cart changed, payment no longer offered): this proposal
        # cannot be used; the agent builds a new one
        proposal.status = ConfirmationStatus.SUPERSEDED
        proposal.outcome = str(exc)[:OUTCOME_LENGTH]
    else:
        # Swiggy could not be reached before anything was sent: the household can tap again
        proposal.status = ConfirmationStatus.PENDING
        proposal.decided_at = None
    session.commit()


def decline(session, household_id, confirmation_id, now):
    proposal = get_confirmation(session, household_id, confirmation_id)
    decide(session, proposal, ConfirmationStatus.DECLINED, now)
    return proposal


# --------------------------------------------------
# 4. TELL THE AGENT WHAT THE HOUSEHOLD DECIDED
# --------------------------------------------------


def news_for_agent(session, conversation_id):
    # Decisions since the agent's last turn, as notes; each is told only once
    decided = session.scalars(
        select(AgentConfirmation)
        .where(
            AgentConfirmation.conversation_id == conversation_id,
            AgentConfirmation.status != ConfirmationStatus.PENDING,
            AgentConfirmation.reported.is_(False),
        )
        .order_by(AgentConfirmation.id)
    ).all()

    notes = []
    for proposal in decided:
        checkout = get_checkout(session, proposal.checkout_id)
        if proposal.status == ConfirmationStatus.DECLINED:
            notes.append(
                f"The household declined order proposal {proposal.id}. Nothing was ordered."
            )
        elif proposal.status == ConfirmationStatus.CONFIRMED:
            notes.append(
                f"The household confirmed order proposal {proposal.id} "
                f"(checkout {checkout.id}). Order status: {checkout.status}. "
                f"Swiggy said: {proposal.outcome or 'nothing'}"
            )
        else:
            notes.append(
                f"Order proposal {proposal.id} could not be placed: {proposal.outcome}. "
                "Nothing was ordered."
            )
        proposal.reported = True
    return notes
