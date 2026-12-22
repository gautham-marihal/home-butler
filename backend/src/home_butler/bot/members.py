import secrets
from datetime import timedelta

from sqlalchemy import select, update

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.db.models import Member, TelegramChat, TelegramInvite
from home_butler.households import service as households

# Who may talk to the bot, and which household a Telegram chat belongs to.
# A person is in a household when a member has their Telegram user id. They get in by
# starting the household (only the ids in TELEGRAM_ADMIN_IDS) or with a one-time invite.
# A family group joins when one of its members sends /link there.

INVITE_DAYS = 2  # an invite link stops working after this many days
NAME_LENGTH = 100


# --------------------------------------------------
# 1. PEOPLE
# --------------------------------------------------


def member_for_user(session, user_id):
    return session.scalar(select(Member).where(Member.telegram_user_id == user_id))


def start_household(session, user_id, user_name, household_name):
    # The first person: a new household with them as its first member
    if member_for_user(session, user_id) is not None:
        raise ConflictError("You are already in a household")
    if not household_name.strip():
        raise ValueError("Give the household a name, e.g. /newhousehold Sharma home")

    household = households.create_household(session, household_name[:NAME_LENGTH])
    return households.add_member(
        session, household.id, user_name[:NAME_LENGTH], telegram_user_id=user_id
    )


# --------------------------------------------------
# 2. INVITE LINKS
# --------------------------------------------------


def make_invite(session, member, now):
    # A code for t.me/<bot>?start=<code>: letters, digits, - and _ as Telegram allows
    invite = TelegramInvite(
        household_id=member.household_id,
        code=secrets.token_urlsafe(16),
        created_by=member.id,
        created_at=now,
        expires_at=now + timedelta(days=INVITE_DAYS),
    )
    session.add(invite)
    session.flush()
    return invite


def join(session, code, user_id, user_name, now):
    # Use an invite once. The UPDATE claims it, so two people cannot use the same link.
    if member_for_user(session, user_id) is not None:
        raise ConflictError("You are already in a household")

    household_id = session.scalar(
        update(TelegramInvite)
        .where(
            TelegramInvite.code == code,
            TelegramInvite.used_at.is_(None),
            TelegramInvite.expires_at > now,
        )
        .values(used_at=now)
        .returning(TelegramInvite.household_id)
        .execution_options(synchronize_session=False)
    )
    if household_id is None:
        raise NotFoundError("This invite link is used up or expired; ask for a new one")

    member = households.add_member(
        session, household_id, user_name[:NAME_LENGTH], telegram_user_id=user_id
    )
    session.execute(
        update(TelegramInvite)
        .where(TelegramInvite.code == code)
        .values(used_by=member.id)
        .execution_options(synchronize_session=False)
    )
    return member


# --------------------------------------------------
# 3. CHATS
# --------------------------------------------------


def get_chat(session, chat_id):
    return session.scalar(select(TelegramChat).where(TelegramChat.chat_id == chat_id))


def link_group(session, chat_id, member, now):
    # A member links a family group to their household
    chat = get_chat(session, chat_id)
    if chat is None:
        chat = TelegramChat(
            chat_id=chat_id, household_id=member.household_id, is_group=True, linked_at=now
        )
        session.add(chat)
        session.flush()
    elif chat.household_id != member.household_id:
        raise ConflictError("This group is linked to another household")
    return chat


def chat_for_message(session, chat_id, is_group, user_id, now):
    # The chat a message belongs to, or None when the bot should not answer this person.
    # Private chat: the sender must be a member. Group: the group must be linked and the
    # sender must be a member of that household.
    member = member_for_user(session, user_id)
    if member is None:
        return None

    chat = get_chat(session, chat_id)
    if is_group:
        if chat is None or chat.household_id != member.household_id:
            return None
        return chat

    if chat is None:
        chat = TelegramChat(chat_id=chat_id, household_id=member.household_id, linked_at=now)
        session.add(chat)
        session.flush()
    elif chat.household_id != member.household_id:
        # They left and joined another household: start afresh there
        chat.household_id = member.household_id
        chat.conversation_id = None
        session.flush()
    return chat
