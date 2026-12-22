"""One-time codes are random 6-digit strings, and only their hash is kept."""

from relay_support_agents.domain.secure_input import CODE_DIGITS, hash_code, new_code


def test_codes_are_six_digits() -> None:
    codes = {new_code() for _ in range(50)}

    assert all(len(code) == CODE_DIGITS and code.isdigit() for code in codes)
    assert len(codes) > 1


def test_only_the_hash_is_kept() -> None:
    assert hash_code("123456") != "123456"
    assert len(hash_code("123456")) == 64
