from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Enum,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from home_butler.db.base import Base
from home_butler.db.columns import UTCDateTime
from home_butler.pantry.units import BaseUnit

# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def _now():
    return datetime.now(UTC)


def _enum(enum, length=12):
    # Enums are stored as plain text columns, not database enum types
    return Enum(enum, native_enum=False, length=length)


# --------------------------------------------------
# 2. HOUSEHOLD AND PANTRY CHOICES
# --------------------------------------------------


class StockEventKind(StrEnum):
    READING = "reading"  # "this is how much we have now"
    RESTOCK = "restock"  # "we just added this much"


class AgeGroup(StrEnum):
    CHILD = "child"  # under 10
    TEEN = "teen"  # 10-17
    ADULT = "adult"
    SENIOR = "senior"  # 60+


class Diet(StrEnum):
    VEG = "veg"
    EGGETARIAN = "eggetarian"
    NON_VEG = "non_veg"
    VEGAN = "vegan"


class Staple(StrEnum):
    RICE = "rice"
    ROTI = "roti"
    BOTH = "both"


class EstimateSource(StrEnum):
    HOUSEHOLD = "household"  # "a 5 kg bag lasts us 3 weeks": their own answer, no OK needed
    PROFILE = "profile"  # estimate from the household profile (published figures): needs their OK


class PurchaseSource(StrEnum):
    SWIGGY = "swiggy"
    BILL = "bill"  # a shop bill read from a photo
    MANUAL = "manual"


# --------------------------------------------------
# 3. HOUSEHOLD AND PANTRY TABLES
# --------------------------------------------------


class Household(Base):
    __tablename__ = "household"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(default=_now)
    timezone: Mapped[str] = mapped_column(String(50), default="Asia/Kolkata")
    # Order schedule: the plan covers order_every_days + buffer_days.
    order_every_days: Mapped[int | None]
    buffer_days: Mapped[int] = mapped_column(default=0, server_default="0")
    weekly_budget_paise: Mapped[int | None]
    # Profile for first-time estimates; None until the household tells us.
    home_meals_per_day: Mapped[int | None]
    staple: Mapped[Staple | None] = mapped_column(_enum(Staple))
    meals_out_per_week: Mapped[int | None]

    members: Mapped[list["Member"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )
    items: Mapped[list["Item"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )
    headcount_changes: Mapped[list["HeadcountChangeRow"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )
    purchases: Mapped[list["Purchase"]] = relationship(
        back_populates="household", cascade="all, delete-orphan"
    )


class Member(Base):
    __tablename__ = "member"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    telegram_user_id: Mapped[int | None] = mapped_column(unique=True)
    age_group: Mapped[AgeGroup | None] = mapped_column(_enum(AgeGroup))
    diet: Mapped[Diet | None] = mapped_column(_enum(Diet))

    household: Mapped[Household] = relationship(back_populates="members")


class Item(Base):
    __tablename__ = "item"
    __table_args__ = (UniqueConstraint("household_id", "name_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    name_key: Mapped[str] = mapped_column(String(100))  # lower-case, single-spaced
    category: Mapped[str | None] = mapped_column(String(50))
    unit: Mapped[BaseUnit] = mapped_column(_enum(BaseUnit))
    pack_size: Mapped[float | None]
    # Rates are per person per day, or per household per day when this is False
    # (detergent, dish soap, cleaners).
    per_person: Mapped[bool] = mapped_column(default=True, server_default=true())
    # How long it keeps once bought; caps how much one order buys. None = keeps well.
    shelf_life_days: Mapped[int | None]
    # Starting usage (base units per person or household per day) until real history.
    estimated_rate: Mapped[float | None]
    estimate_confirmed: Mapped[bool] = mapped_column(default=False, server_default=false())
    estimate_source: Mapped[EstimateSource | None] = mapped_column(_enum(EstimateSource))
    estimate_basis: Mapped[str | None] = mapped_column(String(300))  # shown to the household
    estimate_set_on: Mapped[date | None]

    household: Mapped[Household] = relationship(back_populates="items")
    stock_events: Mapped[list["StockEvent"]] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )
    aliases: Mapped[list["ItemAlias"]] = relationship(
        back_populates="item", cascade="all, delete-orphan"
    )


# Other names for an item ("wheat flour" for "Atta"), unique within a household
class ItemAlias(Base):
    __tablename__ = "item_alias"
    __table_args__ = (UniqueConstraint("household_id", "alias_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id", ondelete="CASCADE"), index=True)
    alias: Mapped[str] = mapped_column(String(100))
    alias_key: Mapped[str] = mapped_column(String(100))

    item: Mapped[Item] = relationship(back_populates="aliases")


class StockEvent(Base):
    __tablename__ = "stock_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id", ondelete="CASCADE"), index=True)
    kind: Mapped[StockEventKind] = mapped_column(_enum(StockEventKind))
    day: Mapped[date]
    amount: Mapped[float]
    source: Mapped[str] = mapped_column(String(30), default="manual")
    # Set when the restock came from a recorded purchase, so undoing it removes both.
    purchase_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("purchase_line.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(default=_now)

    item: Mapped[Item] = relationship(back_populates="stock_events")


class HeadcountChangeRow(Base):
    __tablename__ = "headcount_change"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    start: Mapped[date]
    end: Mapped[date]
    delta: Mapped[int]
    note: Mapped[str | None] = mapped_column(String(200))

    household: Mapped[Household] = relationship(back_populates="headcount_changes")


# One order or bill. Money is kept in paise so totals are exact.
class Purchase(Base):
    __tablename__ = "purchase"
    __table_args__ = (UniqueConstraint("household_id", "source", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[PurchaseSource] = mapped_column(_enum(PurchaseSource))
    external_id: Mapped[str | None] = mapped_column(String(100))  # e.g. the Swiggy order id
    store: Mapped[str | None] = mapped_column(String(100))
    bought_on: Mapped[date]
    # What was paid in total, fees and discounts included; lines may not add up to it.
    total_paise: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=_now)

    household: Mapped[Household] = relationship(back_populates="purchases")
    lines: Mapped[list["PurchaseLine"]] = relationship(
        back_populates="purchase", cascade="all, delete-orphan"
    )


class PurchaseLine(Base):
    __tablename__ = "purchase_line"

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_id: Mapped[int] = mapped_column(
        ForeignKey("purchase.id", ondelete="CASCADE"), index=True
    )
    # None for things we buy but do not track in the pantry (a one-off snack).
    item_id: Mapped[int | None] = mapped_column(
        ForeignKey("item.id", ondelete="SET NULL"), index=True
    )
    description: Mapped[str] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(50))
    amount: Mapped[float | None]  # base units bought, when known
    # Packs bought, when the source counts packs (Swiggy). Kept so that linking the product
    # to a pantry item later can still restock it.
    packs: Mapped[float | None]
    # What this line cost; None when the source gives only the total (Swiggy order history).
    price_paise: Mapped[int | None]

    purchase: Mapped[Purchase] = relationship(back_populates="lines")
    stock_events: Mapped[list[StockEvent]] = relationship(cascade="all, delete-orphan")


# --------------------------------------------------
# 4. SWIGGY INSTAMART TABLES
# --------------------------------------------------

# Only ids, items, amounts and totals are kept. No phone numbers or address text
# (Swiggy's data rules). Tokens and PKCE verifiers are stored encrypted.


# The client id Swiggy gave us through Dynamic Client Registration, one per redirect URI
class SwiggyOAuthClient(Base):
    __tablename__ = "swiggy_oauth_client"

    id: Mapped[int] = mapped_column(primary_key=True)
    redirect_uri: Mapped[str] = mapped_column(String(300), unique=True)
    client_id: Mapped[str] = mapped_column(String(200))
    registered_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)


# A login started in the browser (phone + OTP on Swiggy's page) and not finished yet
class SwiggyLogin(Base):
    __tablename__ = "swiggy_login"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    state: Mapped[str] = mapped_column(String(100), unique=True)
    code_verifier: Mapped[str] = mapped_column(Text)  # encrypted
    client_id: Mapped[str] = mapped_column(String(200))
    redirect_uri: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger)  # told when it finishes


# The household's Swiggy login and chosen delivery address
class SwiggyAccount(Base):
    __tablename__ = "swiggy_account"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), unique=True
    )
    client_id: Mapped[str] = mapped_column(String(200))
    user_hash: Mapped[str | None] = mapped_column(String(64))  # sha256 of Swiggy's user id
    access_token: Mapped[str] = mapped_column(Text)  # encrypted
    refresh_token: Mapped[str | None] = mapped_column(Text)  # encrypted; rotates on refresh
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    address_id: Mapped[str | None] = mapped_column(String(100))
    address_label: Mapped[str | None] = mapped_column(String(50))  # "Home", "Work"
    connected_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    refreshed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# A Swiggy product the household buys, linked to a pantry item and its pack size.
# Products from order history have only a name; ones picked from search also have the
# ids update_cart needs. The preferred product is the one a cart uses for its item.
class SwiggyProduct(Base):
    __tablename__ = "swiggy_product"
    __table_args__ = (UniqueConstraint("household_id", "name_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    name_key: Mapped[str] = mapped_column(String(200))
    spin_id: Mapped[str | None] = mapped_column(String(100))
    sku_id: Mapped[str | None] = mapped_column(String(100))
    pack_amount: Mapped[float]  # base units of the item in one pack
    preferred: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    item: Mapped[Item] = relationship()


class CheckoutStatus(StrEnum):
    REVIEWED = "reviewed"  # cart shown to the household, nothing placed
    SUPERSEDED = "superseded"  # a newer review replaced it
    PLACING = "placing"  # checkout sent; stays like this if the answer never came
    AWAITING_PAYMENT = "awaiting_payment"  # UPI order waiting for the payment
    PLACED = "placed"
    FAILED = "failed"  # Swiggy said no; nothing was placed
    UNKNOWN = "unknown"  # the answer was lost: check the Swiggy app before ordering again


# One reviewed cart, and what happened when the household chose to order it.
# The fingerprint covers the items, quantities, total and address the household saw;
# an order is placed only while the live cart still has the same fingerprint.
class SwiggyCheckout(Base):
    __tablename__ = "swiggy_checkout"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[CheckoutStatus] = mapped_column(_enum(CheckoutStatus, 16))
    address_id: Mapped[str] = mapped_column(String(100))
    fingerprint: Mapped[str] = mapped_column(String(64))
    total_paise: Mapped[int]
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    payment_method: Mapped[str | None] = mapped_column(String(30))
    order_ids: Mapped[list[str] | None] = mapped_column(JSON)
    paas_id: Mapped[str | None] = mapped_column(String(100))
    transaction_id: Mapped[str | None] = mapped_column(String(100))
    payment_url: Mapped[str | None] = mapped_column(String(500))
    poll_interval_ms: Mapped[int | None]
    poll_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    placing_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    message: Mapped[str | None] = mapped_column(String(500))  # Swiggy's own words
    purchase_id: Mapped[int | None] = mapped_column(
        ForeignKey("purchase.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now, onupdate=_now)


class PickState(StrEnum):
    TO_BUY = "to_buy"  # not at home: a product to add
    AT_HOME = "at_home"  # the pantry has some
    ON_LIST = "on_list"  # the week's plan already buys it
    NOT_FOUND = "not_found"  # Swiggy had nothing for it


# One Swiggy product shown on the board for something the household asked about
# ("what do I need for white sauce pasta?"): one row per thing wanted. Tapping Add puts it
# on the list (added_at); the next cart includes it (checkout_id) and once that order is
# placed it is bought. Only the newest board is shown; rows never added are dropped with it.
class SwiggyPick(Base):
    __tablename__ = "swiggy_pick"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(120))  # what was asked, e.g. "White sauce pasta"
    wanted: Mapped[str] = mapped_column(String(120))  # the thing needed, e.g. "Butter"
    state: Mapped[PickState] = mapped_column(_enum(PickState))
    note: Mapped[str | None] = mapped_column(String(120))  # e.g. "About 1 l at home"
    item_id: Mapped[int | None] = mapped_column(
        ForeignKey("item.id", ondelete="SET NULL"), index=True
    )
    spin_id: Mapped[str | None] = mapped_column(String(100))
    sku_id: Mapped[str | None] = mapped_column(String(100))
    name: Mapped[str | None] = mapped_column(String(200))  # Swiggy's product name
    brand: Mapped[str | None] = mapped_column(String(120))
    size: Mapped[str | None] = mapped_column(String(60))  # Swiggy's text, e.g. "500 g"
    pack_amount: Mapped[float | None]  # base units of the item in one pack, when known
    price_paise: Mapped[int | None]
    mrp_paise: Mapped[int | None]
    image_url: Mapped[str | None] = mapped_column(String(500))
    in_stock: Mapped[bool] = mapped_column(default=False, server_default=false())
    quantity: Mapped[int] = mapped_column(default=1, server_default="1")  # packs
    shown: Mapped[bool] = mapped_column(default=True, server_default=true())
    added_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    checkout_id: Mapped[int | None] = mapped_column(
        ForeignKey("swiggy_checkout.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    checkout: Mapped[SwiggyCheckout | None] = relationship()


# --------------------------------------------------
# 5. AGENT TABLES
# --------------------------------------------------


class AgentItemKind(StrEnum):
    USER = "user"  # what the household wrote
    ASSISTANT = "assistant"  # the agent's reply text
    NOTE = "note"  # something the app tells the agent (an order confirmed in the app)
    TOOL_CALL = "tool_call"
    TOOL_OUTPUT = "tool_output"
    OTHER = "other"  # model-specific items kept only to continue the conversation


# One chat with the agent. Its items are in the model provider's own format, so a
# conversation continues only with the provider that started it.
class AgentConversation(Base):
    __tablename__ = "agent_conversation"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    items: Mapped[list["AgentItem"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="AgentItem.id"
    )


class AgentItem(Base):
    __tablename__ = "agent_item"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("agent_conversation.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[AgentItemKind] = mapped_column(_enum(AgentItemKind))
    text: Mapped[str | None] = mapped_column(Text)  # readable form, for showing the chat
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)  # what is sent back to the model
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)

    conversation: Mapped[AgentConversation] = relationship(back_populates="items")


class ConfirmationStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    SUPERSEDED = "superseded"  # a newer proposal replaced it


# An order the agent proposed that only the household can place.
# The model never places an order; the household's own tap on Confirm does.
class AgentConfirmation(Base):
    __tablename__ = "agent_confirmation"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_conversation.id", ondelete="SET NULL"), index=True
    )
    checkout_id: Mapped[int] = mapped_column(
        ForeignKey("swiggy_checkout.id", ondelete="CASCADE"), index=True
    )
    payment_choice: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)  # what the household is asked to confirm
    status: Mapped[ConfirmationStatus] = mapped_column(_enum(ConfirmationStatus))
    outcome: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Whether the agent has been told how it was decided (at the start of its next turn).
    reported: Mapped[bool] = mapped_column(default=False, server_default=false())


# --------------------------------------------------
# 6. TELEGRAM TABLES
# --------------------------------------------------


# A Telegram chat the bot answers in: someone's private chat or a family group.
# It keeps the chat's current conversation with the agent.
class TelegramChat(Base):
    __tablename__ = "telegram_chat"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)  # Telegram's chat id
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_conversation.id", ondelete="SET NULL")
    )
    is_group: Mapped[bool] = mapped_column(default=False, server_default=false())
    linked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)


# A one-time invite link into a household (t.me/<bot>?start=<code>)
class TelegramInvite(Base):
    __tablename__ = "telegram_invite"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("member.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    used_by: Mapped[int | None] = mapped_column(ForeignKey("member.id", ondelete="SET NULL"))


class ReadingStatus(StrEnum):
    PENDING = "pending"  # shown to the household, nothing saved
    SAVED = "saved"
    CANCELLED = "cancelled"


# What was read from a photo or video, waiting for the household's Save or Cancel
class PhotoReading(Base):
    __tablename__ = "photo_reading"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        ForeignKey("household.id", ondelete="CASCADE"), index=True
    )
    member_id: Mapped[int | None] = mapped_column(ForeignKey("member.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(10))  # shelf or bill
    reading: Mapped[dict[str, Any]] = mapped_column(JSON)  # see inputs/photos.py
    status: Mapped[ReadingStatus] = mapped_column(_enum(ReadingStatus))
    outcome: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# --------------------------------------------------
# 7. WEB APP SIGN-IN
# --------------------------------------------------


# A one-time browser login: the page holds the code, the bot approves it (see web/auth.py).
# Only a hash of the code is stored.
class WebLogin(Base):
    __tablename__ = "web_login"

    id: Mapped[int] = mapped_column(primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=_now)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    approved_by: Mapped[int | None] = mapped_column(BigInteger)  # Telegram user id
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
