import pytest

from app.key_vault import decrypt_gemini_key, encrypt_gemini_key, gemini_key_summary


def test_user_key_is_encrypted_and_only_last_four_are_summarized(monkeypatch):
    monkeypatch.setenv("SECRET_KEY","unit-test-master-secret-that-is-not-a-real-key")
    key="AIzaSyTestOnlyKeyValue_0123456789"
    encrypted=encrypt_gemini_key(key)
    assert key not in encrypted
    assert decrypt_gemini_key(encrypted)==key
    assert gemini_key_summary(encrypted)=={"configured":True,"last4":"6789"}


def test_ciphertext_cannot_be_opened_after_master_secret_changes(monkeypatch):
    monkeypatch.setenv("SECRET_KEY","first-test-master-secret-long-enough")
    encrypted=encrypt_gemini_key("AIzaSyTestOnlyKeyValue_0123456789")
    monkeypatch.setenv("SECRET_KEY","different-test-master-secret-long-enough")
    with pytest.raises(RuntimeError,match="could not be decrypted"):
        decrypt_gemini_key(encrypted)
