from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from home_butler.db.models import (
    AgeGroup,
    AgentItemKind,
    CheckoutStatus,
    ConfirmationStatus,
    Diet,
    EstimateSource,
    PurchaseSource,
    Staple,
    StockEventKind,
)
from home_butler.pantry.units import BaseUnit
from home_butler.pantry.usage import RateSource

# Request and response shapes for the API. Money is in rupees here and in paise in the database.

# --------------------------------------------------
# 1. SHARED FIELD TYPES
# --------------------------------------------------

Rupees = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Name = Annotated[str, Field(min_length=1, max_length=100)]


# Response models read straight from database rows
class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------
# 2. HOUSEHOLDS
# --------------------------------------------------


class HouseholdIn(BaseModel):
    name: Name
    timezone: str | None = Field(default=None, description="IANA name, default Asia/Kolkata")


class HouseholdUpdate(BaseModel):
    """Settings, budget and profile answers. Only the fields sent are changed."""

    name: Name | None = None
    timezone: str | None = None
    order_every_days: int | None = Field(default=None, ge=1, le=60)
    buffer_days: int | None = Field(default=None, ge=0, le=30)
    weekly_budget: Rupees | None = None
    home_meals_per_day: int | None = Field(default=None, ge=0, le=6)
    staple: Staple | None = None
    meals_out_per_week: int | None = Field(default=None, ge=0, le=42)
    phone: str | None = Field(
        default=None,
        max_length=20,
        description="Mobile number shown on order previews (10 digits, +91 optional)",
    )


class HouseholdOut(BaseModel):
    id: int
    name: str
    timezone: str
    order_every_days: int | None
    buffer_days: int
    weekly_budget: Decimal | None
    home_meals_per_day: int | None
    staple: Staple | None
    meals_out_per_week: int | None
    phone: str | None


class MemberIn(BaseModel):
    name: Name
    telegram_user_id: int | None = None
    age_group: AgeGroup | None = None
    diet: Diet | None = None


class MemberUpdate(BaseModel):
    name: Name | None = None
    telegram_user_id: int | None = None
    age_group: AgeGroup | None = None
    diet: Diet | None = None


class MemberOut(Orm):
    id: int
    household_id: int
    name: str
    telegram_user_id: int | None
    age_group: AgeGroup | None
    diet: Diet | None


class HeadcountChangeIn(BaseModel):
    start: date
    end: date
    delta: int = Field(description="Guests as a positive number, people away as negative")
    note: str | None = Field(default=None, max_length=200)


class HeadcountChangeOut(HeadcountChangeIn, Orm):
    id: int
    household_id: int


# --------------------------------------------------
# 3. ITEMS AND STOCK
# --------------------------------------------------


class ItemIn(BaseModel):
    name: Name
    unit: str = Field(description="Unit the amounts below are in, e.g. kg, l, pcs")
    category: str | None = Field(default=None, max_length=50)
    pack_size: float | None = Field(default=None, gt=0, description="In `unit`")
    per_person: bool = Field(default=True, description="False for detergent, cleaners and such")
    shelf_life_days: int | None = Field(default=None, ge=1, le=3650)


class ItemUpdate(BaseModel):
    name: Name | None = None
    category: str | None = Field(default=None, max_length=50)
    pack_size: float | None = Field(default=None, gt=0)
    pack_unit: str | None = None
    per_person: bool | None = None
    shelf_life_days: int | None = Field(default=None, ge=1, le=3650)


class AliasIn(BaseModel):
    alias: Name


class AliasOut(Orm):
    id: int
    item_id: int
    alias: str


class ItemOut(Orm):
    id: int
    household_id: int
    name: str
    category: str | None
    unit: BaseUnit
    pack_size: float | None
    per_person: bool
    shelf_life_days: int | None
    estimated_rate: float | None = Field(description="Per person (or household) per day")
    estimate_source: EstimateSource | None
    estimate_confirmed: bool
    estimate_basis: str | None
    estimate_set_on: date | None
    aliases: list[AliasOut]


class StockEventIn(BaseModel):
    kind: StockEventKind
    day: date
    amount: float = Field(ge=0)
    unit: str
    source: str = Field(default="manual", max_length=30)


class StockEventOut(Orm):
    id: int
    item_id: int
    kind: StockEventKind
    day: date
    amount: float
    source: str
    purchase_line_id: int | None


# --------------------------------------------------
# 4. STARTING ESTIMATES
# --------------------------------------------------


class EstimateIn(BaseModel):
    monthly_amount: float = Field(
        ge=0, description="Per person, or per household if not per person"
    )
    unit: str
    basis: str = Field(min_length=1, max_length=300, description="Shown to the household")


class PackAnswerIn(BaseModel):
    """ "A pack of this size lasts us N days." """

    pack_amount: float = Field(gt=0)
    unit: str
    lasts_days: int = Field(ge=1, le=365)


class PackAnswerForItemIn(PackAnswerIn):
    item_id: int


class PendingEstimateOut(BaseModel):
    item_id: int
    name: str
    unit: BaseUnit
    basis: str | None
    household_monthly_amount: float = Field(description="For everyone at home, base units")
    pack_lasts_days: float | None = Field(description="How long one usual pack would last")


class ConfirmEstimatesIn(BaseModel):
    corrections: list[PackAnswerForItemIn] = Field(default_factory=list)


# --------------------------------------------------
# 5. PLAN
# --------------------------------------------------


class PlanLineOut(BaseModel):
    item_id: int
    name: str
    category: str | None
    unit: BaseUnit
    per_person: bool
    stock: float | None
    rate_per_day: float | None = Field(description="Per person, or per household if not per person")
    rate_source: RateSource | None
    days_left: float | None
    cover_days: int
    need: float | None
    order_amount: float | None
    packs: int | None
    awaiting_confirmation: bool
    estimate_basis: str | None
    check_due: bool = Field(
        description="Still on a starting estimate after a week: ask for a photo"
    )
    needs_info: bool


# --------------------------------------------------
# 6. SPENDING
# --------------------------------------------------


class PurchaseLineIn(BaseModel):
    description: str = Field(min_length=1, max_length=200)
    price: Rupees
    item_id: int | None = None
    amount: float | None = Field(default=None, gt=0, description="In `unit`; restocks the item")
    unit: str | None = None
    category: str | None = Field(default=None, max_length=50)


class PurchaseIn(BaseModel):
    source: PurchaseSource
    bought_on: date
    total: Rupees = Field(description="What was paid, fees and discounts included")
    store: str | None = Field(default=None, max_length=100)
    external_id: str | None = Field(default=None, max_length=100)
    lines: list[PurchaseLineIn] = Field(default_factory=list)


class PurchaseLineOut(BaseModel):
    id: int
    item_id: int | None
    description: str
    category: str | None
    amount: float | None
    price: Decimal | None = Field(description="None when the source gave only the total")


class PurchaseOut(BaseModel):
    id: int
    household_id: int
    source: PurchaseSource
    external_id: str | None
    store: str | None
    bought_on: date
    total: Decimal
    lines: list[PurchaseLineOut]


class WeekSpendOut(BaseModel):
    week_start: date
    total: Decimal
    by_category: dict[str, Decimal]
    budget: Decimal | None
    over_budget: bool


# --------------------------------------------------
# 7. SWIGGY INSTAMART
# --------------------------------------------------


class ZeptoStatusOut(BaseModel):
    connected: bool
    address_id: str | None = None
    address_label: str | None = None
    login_expires_at: datetime | None = None
    orders_imported: int = 0  # delivered Zepto orders in spending


class ZeptoLoginOut(BaseModel):
    login_url: str = Field(description="Open in a browser: phone + OTP on Zepto's own page")


class ZeptoAddressOut(BaseModel):
    id: str
    label: str | None
    line: str = Field(description="Shown so the household can choose; not stored")


class ZeptoAddressesOut(BaseModel):
    addresses: list[ZeptoAddressOut]
    chosen_id: str | None


class ZeptoAddressIn(BaseModel):
    address_id: str = Field(min_length=1, max_length=100)


class SwiggyStatusOut(BaseModel):
    connected: bool
    address_id: str | None = None
    address_label: str | None = None
    login_expires_at: datetime | None = None


class SwiggyLoginOut(BaseModel):
    login_url: str = Field(description="Open in a browser: phone + OTP on Swiggy's own page")


class SwiggyAddressOut(BaseModel):
    id: str
    label: str | None
    line: str = Field(description="Shown so the household can choose; not stored")


class SwiggyAddressesOut(BaseModel):
    addresses: list[SwiggyAddressOut]
    suggested_id: str | None
    chosen_id: str | None


class SwiggyAddressIn(BaseModel):
    address_id: str = Field(min_length=1, max_length=100)


class SwiggyProductChoiceOut(BaseModel):
    spin_id: str
    sku_id: str
    name: str
    brand: str | None
    size: str | None = Field(description="Swiggy's size text, e.g. '500 ml'")
    pack_amount: float | None = Field(description="In pack_unit; None when the size is unclear")
    pack_unit: BaseUnit | None
    price: Decimal | None
    mrp: Decimal | None
    in_stock: bool
    max_quantity: int | None


class SwiggyProductLinkIn(BaseModel):
    name: str = Field(min_length=1, max_length=200, description="Swiggy's product name")
    pack_amount: float = Field(gt=0)
    pack_unit: str
    spin_id: str | None = Field(default=None, max_length=100)
    sku_id: str | None = Field(default=None, max_length=100)


class SwiggyProductOut(Orm):
    id: int
    item_id: int
    name: str
    spin_id: str | None
    sku_id: str | None
    pack_amount: float
    preferred: bool


class SwiggyLinkOut(BaseModel):
    product: SwiggyProductOut
    restocked_lines: int = Field(description="Past order lines that now restock the item")


class SwiggyUnlinkedOut(BaseModel):
    name: str
    lines: int
    packs: float


class SwiggyCartLineIn(BaseModel):
    spin_id: str = Field(min_length=1, max_length=100)
    sku_id: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=1, le=50)


class SwiggyCartIn(BaseModel):
    lines: list[SwiggyCartLineIn] | None = Field(
        default=None, description="Leave out to fill the cart from the plan"
    )
    cover_days: int | None = Field(default=None, ge=1, le=60)


class SwiggyCartLineOut(BaseModel):
    spin_id: str
    sku_id: str
    name: str | None
    variant: str | None
    quantity: int
    in_stock: bool
    mrp: Decimal | None
    price: Decimal | None
    item_id: int | None


class SwiggyBillRowOut(BaseModel):
    label: str
    value: str


class SwiggyCartReviewOut(BaseModel):
    checkout_id: int | None = Field(description="None when there was nothing to order")
    address_label: str | None
    lines: list[SwiggyCartLineOut]
    bill: list[SwiggyBillRowOut]
    to_pay: str | None = Field(description="Swiggy's own text")
    total: Decimal | None
    warnings: list[str]
    not_linked: list[str] = Field(description="Plan items with no Swiggy product linked")


class SwiggyPaymentChoiceOut(BaseModel):
    id: str
    label: str
    kind: str


class SwiggyPlaceIn(BaseModel):
    payment_choice: str = Field(min_length=1, max_length=200)
    confirmed: bool = Field(
        description="True only after the household saw the items, total and address and chose "
        "to order"
    )


class SwiggySettleIn(BaseModel):
    placed: bool = Field(description="What the household saw in its Swiggy orders")
    order_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="The Swiggy order it was, when placed: it then goes into spending and the "
        "pantry",
    )


class SwiggyOrderLineOut(BaseModel):
    name: str
    quantity: float | None


class SwiggyPossibleOrderOut(BaseModel):
    order_id: str
    created_at: datetime
    minutes_apart: int = Field(description="From when the order attempt went out")
    status_text: str | None = Field(description="Swiggy's own words")
    cancelled: bool
    total: Decimal | None
    lines: list[SwiggyOrderLineOut]
    same_order_id: bool
    same_total: bool
    same_items: bool
    likely: bool = Field(description="Same order id, or the same total and items")


class SwiggyCheckoutOut(BaseModel):
    id: int
    status: CheckoutStatus
    total: Decimal
    payment_method: str | None
    order_ids: list[str]
    payment_url: str | None = Field(description="UPI: open to scan or tap and pay")
    poll_interval_ms: int | None
    message: str | None = Field(description="Swiggy's words, to show as given")
    purchase_id: int | None


class SwiggyDeliveryOut(BaseModel):
    order_id: str
    eta_text: str | None
    delivery_by: datetime | None
    status_text: str | None
    delivered: bool
    cancelled: bool
    live_eta_available: bool
    poll_interval_s: int | None


class SwiggyImportOut(BaseModel):
    imported: int
    already_recorded: int
    still_active: int
    cancelled: int
    unreadable: int
    unlinked_names: list[str]


# --------------------------------------------------
# 8. AGENT
# --------------------------------------------------


class AgentMessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = Field(default=None, description="None starts a new one")


class AgentProposalOut(Orm):
    """An order the agent proposed: show `summary` with Confirm and Decline buttons."""

    id: int
    store: str
    checkout_id: int | None
    zepto_order_id: int | None
    summary: str
    status: ConfirmationStatus
    outcome: str | None
    created_at: datetime


class AgentReplyOut(BaseModel):
    conversation_id: int
    reply: str
    cut_short: bool
    proposals: list[AgentProposalOut]


class AgentMessageOut(BaseModel):
    role: AgentItemKind = Field(description="user or assistant")
    text: str
    created_at: datetime


class AgentConversationOut(BaseModel):
    id: int
    created_at: datetime
    messages: list[AgentMessageOut]
    proposals: list[AgentProposalOut] = Field(description="Waiting for Confirm or Decline")


class ZeptoOrderOut(BaseModel):
    id: int
    status: CheckoutStatus
    items_total: Decimal | None = Field(description="the items at Zepto's prices, before fees")
    order_ref: str | None
    message: str | None = Field(description="Zepto's words, to show as given")


class AgentConfirmOut(BaseModel):
    proposal: AgentProposalOut
    checkout: SwiggyCheckoutOut | None = None
    zepto_order: ZeptoOrderOut | None = None
