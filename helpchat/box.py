"""Locks texts with the shop's own key: AI keys on the disk, and the cards that go to the browser and come back.

Only Python's own library is used, like everywhere in StallMate. The text is mixed with a stream made by HMAC-SHA256 and then
signed with a second key, so a changed or foreign text does not open. `use` says what it is for; a text opens for that use only."""
import base64
import hashlib
import hmac
import os
import secrets


class Box:
    def __init__(self, path):
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
        key = path.read_bytes()
        if len(key) != 32:
            raise ValueError("The key of the help chat is damaged.")
        self.mix, self.sign = (hmac.digest(key, part, "sha256") for part in (b"mix", b"sign"))

    def stream(self, nonce, data):
        blocks = b"".join(hmac.digest(self.mix, nonce + number.to_bytes(8, "big"), "sha256") for number in range(len(data) // 32 + 1))
        return bytes(a ^ b for a, b in zip(data, blocks))

    def mark(self, use, sealed):
        return hmac.digest(self.sign, hashlib.sha256(use.encode()).digest() + sealed, "sha256")

    def lock(self, use, text):
        nonce = secrets.token_bytes(24)
        sealed = nonce + self.stream(nonce, text.encode())
        return base64.urlsafe_b64encode(self.mark(use, sealed) + sealed).decode()

    def unlock(self, use, token):
        """The text, or None when it was changed, is for something else or was locked elsewhere."""
        try:
            raw = base64.urlsafe_b64decode(token.encode())
        except (AttributeError, ValueError):
            return None
        mark, sealed = raw[:32], raw[32:]
        if len(raw) < 56 or not hmac.compare_digest(mark, self.mark(use, sealed)):
            return None
        return self.stream(sealed[:24], sealed[24:]).decode()
