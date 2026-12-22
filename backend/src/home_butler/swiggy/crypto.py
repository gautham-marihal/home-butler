from cryptography.fernet import Fernet, InvalidToken

from home_butler.core.errors import NotReadyError

# --------------------------------------------------
# 1. ENCRYPT SECRETS KEPT IN THE DATABASE
# --------------------------------------------------
# Swiggy tokens and PKCE verifiers are stored encrypted with TOKEN_ENCRYPTION_KEY.


def get_fernet(key):
    if not key:
        raise NotReadyError("Set TOKEN_ENCRYPTION_KEY in .env before connecting Swiggy")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise NotReadyError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key") from exc


def encrypt(key, plain):
    return get_fernet(key).encrypt(plain.encode()).decode()


def decrypt(key, sealed):
    fernet = get_fernet(key)
    try:
        return fernet.decrypt(sealed.encode()).decode()
    except InvalidToken as exc:
        raise NotReadyError(
            "Stored Swiggy login cannot be read with this TOKEN_ENCRYPTION_KEY; log in again"
        ) from exc
