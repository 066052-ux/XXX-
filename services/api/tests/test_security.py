from uuid import uuid4

from app.security import create_access_token, decode_access_token, hash_password, verify_password


def test_password_hash_and_verify() -> None:
    encoded = hash_password("Strong-Test-Password-123!")
    assert encoded != "Strong-Test-Password-123!"
    assert verify_password("Strong-Test-Password-123!", encoded)
    assert not verify_password("wrong-password", encoded)


def test_access_token_contains_subject_and_org() -> None:
    user_id, org_id = uuid4(), uuid4()
    claims = decode_access_token(create_access_token(user_id, org_id))
    assert claims["sub"] == str(user_id)
    assert claims["org"] == str(org_id)
