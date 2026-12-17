"""Encryption for secrets kept in the database (Swiggy tokens and PKCE verifiers)."""

from cryptography.fernet import Fernet, InvalidToken

from home_butler.core.errors import NotReadyError


class TokenCipher:
    def __init__(self, key: str | None) -> None:
        if not key:
            raise NotReadyError("Set TOKEN_ENCRYPTION_KEY in .env before connecting Swiggy")
        try:
            self._fernet = Fernet(key.encode())
        except ValueError as exc:
            raise NotReadyError("TOKEN_ENCRYPTION_KEY is not a valid Fernet key") from exc

    def encrypt(self, plain: str) -> str:
        return self._fernet.encrypt(plain.encode()).decode()

    def decrypt(self, sealed: str) -> str:
        try:
            return self._fernet.decrypt(sealed.encode()).decode()
        except InvalidToken as exc:
            raise NotReadyError(
                "Stored Swiggy login cannot be read with this TOKEN_ENCRYPTION_KEY; log in again"
            ) from exc
