import secrets


def generate_reference(prefix, length=40):
    """Return a fixed-length, high-entropy reference including its prefix."""
    separator = f"{prefix}-"
    entropy_length = length - len(separator)
    if entropy_length < 8:
        raise ValueError("Reference length is too short for the requested prefix")
    token = secrets.token_hex((entropy_length + 1) // 2).upper()
    return f"{separator}{token[:entropy_length]}"
