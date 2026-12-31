import base64
import hashlib
import os
import struct

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.integrations.wecom_crypto import decrypt_message, parse_xml_message, verify_signature


def encrypt_message(aes_key: bytes, message: str, corp_id: str) -> str:
    raw = os.urandom(16) + struct.pack(">I", len(message.encode())) + message.encode() + corp_id.encode()
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    padded = padder.update(raw) + padder.finalize()
    encryptor = Cipher(algorithms.AES(aes_key), modes.CBC(aes_key[:16])).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(encrypted).decode()


def test_signature_and_aes_payload_roundtrip():
    token, timestamp, nonce = "test-token", "1700000000", "nonce"
    key = os.urandom(32)
    encoded_key = base64.b64encode(key).decode().rstrip("=")
    corp_id = "wx-test-corp"
    xml = "<xml><ToUserName>wx-test-corp</ToUserName><Event>change_external_contact</Event><ChangeType>add_external_contact</ChangeType><ExternalUserID>wm-test-user</ExternalUserID></xml>"
    encrypted = encrypt_message(key, xml, corp_id)
    signature = hashlib.sha1("".join(sorted([token, timestamp, nonce, encrypted])).encode()).hexdigest()
    assert verify_signature(token, timestamp, nonce, encrypted, signature)
    assert decrypt_message(encoded_key, encrypted, corp_id) == xml
    event = parse_xml_message(xml)
    assert event["Event"] == "change_external_contact"
    assert event["ExternalUserID"] == "wm-test-user"


def test_signature_rejects_tampering():
    assert not verify_signature("token", "1", "nonce", "cipher", "wrong")


def test_parse_enterprise_customer_contact_callback_formats():
    app_callback = """<xml>
      <ToUserName>wx-corp</ToUserName>
      <FromUserName>sys</FromUserName>
      <CreateTime>1700000000</CreateTime>
      <MsgType>event</MsgType>
      <Event>change_external_contact</Event>
      <ChangeType>add_external_contact</ChangeType>
      <UserID>sales-user</UserID>
      <ExternalUserID>external-user</ExternalUserID>
      <State>zunjie-showroom</State>
    </xml>"""
    suite_callback = """<xml>
      <SuiteId>suite-id</SuiteId>
      <AuthCorpId>wx-corp</AuthCorpId>
      <InfoType>change_external_contact</InfoType>
      <TimeStamp>1700000000</TimeStamp>
      <ChangeType>edit_external_contact</ChangeType>
      <UserID>sales-user</UserID>
      <ExternalUserID>external-user</ExternalUserID>
    </xml>"""

    app_event = parse_xml_message(app_callback)
    suite_event = parse_xml_message(suite_callback)
    assert app_event["ToUserName"] == "wx-corp"
    assert app_event["Event"] == "change_external_contact"
    assert suite_event["AuthCorpId"] == "wx-corp"
    assert suite_event["InfoType"] == "change_external_contact"
    assert suite_event["ChangeType"] == "edit_external_contact"
