import logging

from home_butler.agent import confirmations
from home_butler.households.service import STORES, get_household, phone_label
from home_butler.swiggy import accounts as swiggy_accounts
from home_butler.swiggy import addresses as swiggy_addresses
from home_butler.zepto import accounts as zepto_accounts
from home_butler.zepto import addresses as zepto_addresses
from home_butler.zepto.checkout import COD_LABEL

# The order preview page: what an order proposal waiting for the household's OK holds,
# laid out for checking before Confirm: the items with their prices, the store's bill
# (fees, discount, amount to pay), how it is paid, and who and where it goes to.
#
# Prices and the bill are what the store showed when the cart was reviewed. The name and
# the full address are read from the store now and never stored; the phone number is the
# household's own, saved in Pantrio (the stores do not share theirs).

log = logging.getLogger("home_butler.shopping")

PAY_WITH = "Pay with: "


# --------------------------------------------------
# 1. ITEMS AND BILL
# --------------------------------------------------


def items_of(order):
    items = []
    for line in order.lines:
        price = line.get("price_paise")
        packs = int(line.get("quantity") or 0)
        items.append(
            {
                "name": line.get("name") or "Product",
                "size": line.get("size") or line.get("variant"),
                "packs": packs,
                "each_paise": price,
                "total_paise": price * packs if price is not None else None,
            }
        )
    return items


def zepto_bill(order):
    # Zepto's preview numbers; an order reviewed before the bill was kept has only the items
    if order.bill:
        rows = [{**row, "text": None} for row in order.bill["rows"]]
        return rows, order.bill["to_pay_paise"]
    rows = []
    if order.items_paise is not None:
        rows.append({"label": "Items", "paise": order.items_paise, "text": None, "kind": "items"})
    return rows, None


def swiggy_bill(checkout):
    # Swiggy's own bill rows, as it wrote them ("Item total", "₹210.00")
    rows = []
    for row in checkout.bill or []:
        rows.append({"label": row["label"], "paise": None, "text": row["value"], "kind": "fee"})
    return rows, checkout.total_paise


def payment_of(proposal):
    if proposal.store == "zepto":
        return COD_LABEL
    for line in proposal.summary.splitlines():
        if line.startswith(PAY_WITH):
            return line.removeprefix(PAY_WITH)
    return None


# --------------------------------------------------
# 2. WHO AND WHERE
# --------------------------------------------------


async def contact_of(session, gateways, household_id, store, now):
    # {"name", "phone", "address_label", "address_line", "read_failed"}
    household = get_household(session, household_id)
    contact = {
        "name": None,
        "phone": phone_label(household.phone),
        "address_label": None,
        "address_line": None,
        "read_failed": False,
    }
    if store == "zepto":
        find, read = zepto_accounts.find_account, zepto_addresses.delivery_contact
    else:
        find, read = swiggy_accounts.find_account, swiggy_addresses.delivery_contact
    account = find(session, household_id)
    if account is None:  # logged out of the store since: the Confirm will say so
        contact["read_failed"] = True
        return contact
    contact["address_label"] = account.address_label
    try:
        contact.update(await read(session, gateways[store], household_id, now))
    except Exception as exc:  # shown without them; the order itself does not need them
        log.info("Could not read the name and address from the store: %s", type(exc).__name__)
        contact["read_failed"] = True
    return contact


# --------------------------------------------------
# 3. THE PREVIEW
# --------------------------------------------------


async def order_preview(session, gateways, household_id, proposal_id, now):
    proposal = confirmations.get_confirmation(session, household_id, proposal_id)
    order = confirmations.order_of(session, proposal)
    store = proposal.store
    if store == "zepto":
        bill, total = zepto_bill(order)
    else:
        bill, total = swiggy_bill(order)
    items = items_of(order)
    return {
        "proposal_id": proposal.id,
        "proposal_status": proposal.status,
        "store": store,
        "store_name": STORES[store],
        "items": items,
        "packs": sum(item["packs"] for item in items),
        "bill": bill,
        "total_paise": total,
        # Zepto's preview in words, for an order reviewed before its numbers were kept
        "preview_words": order.preview if store == "zepto" and not order.bill else None,
        "payment": payment_of(proposal),
        "contact": await contact_of(session, gateways, household_id, store, now),
    }
