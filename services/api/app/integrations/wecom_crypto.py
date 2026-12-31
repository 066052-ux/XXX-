import base64
import hashlib
import hmac
import struct
from xml.etree import ElementTree

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


class WeComSignatureError(ValueError):
    pass


class WeComPayloadError(ValueError):
    pass


def verify_signature(token: str, timestamp: str, nonce: str, encrypted: str, signature: str) -> bool:
    parts = sorted([token, timestamp, nonce, encrypted])
    expected = hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()
    return hmac.compare_digest(expected, signature)


def decrypt_message(encoded_key: str, encrypted: str, expected_corp_id: str) -> str:
    try:
        key = base64.b64decode(encoded_key + "=")
        if len(key) != 32:
            raise ValueError("invalid AES key length")
        ciphertext = base64.b64decode(encrypted)
        decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
        padded = decryptor.update(ciphertext) + decryptor.finalize()
        unpadder = padding.PKCS7(algorithms.AES.block_size).unpadder()
        plaintext = unpadder.update(padded) + unpadder.finalize()
        if len(plaintext) < 20:
            raise ValueError("payload too short")
        message_length = struct.unpack(">I", plaintext[16:20])[0]
        message_end = 20 + message_length
        message = plaintext[20:message_end]
        corp_id = plaintext[message_end:].decode("utf-8")
        if corp_id != expected_corp_id:
            raise ValueError("corp id mismatch")
        return message.decode("utf-8")
    except Exception as exc:
        raise WeComPayloadError("Invalid encrypted WeCom payload") from exc


def decrypt_echo(encoded_key: str, encrypted: str, expected_corp_id: str) -> str:
    return decrypt_message(encoded_key, encrypted, expected_corp_id)


def parse_xml_message(xml_text: str) -> dict[str, str]:
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise WeComPayloadError("Invalid XML callback payload") from exc
    return {child.tag: (child.text or "") for child in root}
