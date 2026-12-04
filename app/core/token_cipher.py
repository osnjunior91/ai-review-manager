from cryptography.fernet import Fernet, InvalidToken


class TokenCipher:
    def __init__(self, key: str | None):
        if not key or key.startswith("replace_"):
            raise ValueError("IFOOD_TOKEN_ENCRYPTION_KEY is not configured")
        try:
            self.fernet = Fernet(key.encode())
        except ValueError as error:
            raise ValueError(
                "IFOOD_TOKEN_ENCRYPTION_KEY must be a Fernet key"
            ) from error

    def encrypt(self, value: str) -> str:
        return self.fernet.encrypt(value.encode()).decode()

    def decrypt(self, value: str) -> str:
        try:
            return self.fernet.decrypt(value.encode()).decode()
        except InvalidToken as error:
            raise ValueError("Stored iFood token cannot be decrypted") from error
