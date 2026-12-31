"""Secure local OAuth storage for the hosted Zerodha Kite MCP server."""

from __future__ import annotations

import os
import platform
import secrets
from pathlib import Path


KEYRING_SERVICE = "personal-market-chat"
KEYRING_ACCOUNT = "kite-oauth-encryption-key"


def user_data_directory() -> Path:
    """Return a per-user app-data path, outside the project directory."""
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA")
        if not root:
            raise RuntimeError("Windows LOCALAPPDATA is unavailable for OAuth storage.")
        return Path(root) / "PersonalMarketChat"
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "PersonalMarketChat"
    return Path.home() / ".local" / "share" / "personal-market-chat"


def secure_keyring_key() -> str:
    """Get or create the OAuth encryption key in a usable OS credential store."""
    import keyring

    backend_type = type(keyring.get_keyring())
    module_name = backend_type.__module__
    priority = getattr(backend_type, "priority", 0)
    if os.name == "nt":
        if module_name != "keyring.backends.Windows" or backend_type.__name__ != "WinVaultKeyring":
            raise RuntimeError(
                "Windows Credential Manager is unavailable. Install/configure a usable "
                "Windows keyring backend; OAuth tokens will not be stored unencrypted."
            )
    elif priority <= 0 or not module_name.startswith(
        (
            "keyring.backends.SecretService",
            "keyring.backends.kwallet",
            "keyring.backends.libsecret",
            "keyring.backends.macOS",
        )
    ):
        raise RuntimeError(
            "No supported secure OS credential backend is available. Configure a "
            "system keychain; OAuth tokens will not be stored unencrypted."
        )

    # A disposable round-trip proves this backend can actually save secrets.
    probe_service = f"{KEYRING_SERVICE}-probe-{secrets.token_hex(8)}"
    probe_account = secrets.token_hex(8)
    probe_value = secrets.token_hex(32)
    wrote_probe = False
    try:
        keyring.set_password(probe_service, probe_account, probe_value)
        wrote_probe = True
        if keyring.get_password(probe_service, probe_account) != probe_value:
            raise RuntimeError("The OS credential store failed its safe round-trip check.")
    except Exception as exc:
        raise RuntimeError(
            "The secure OS credential store is not usable. Configure it before "
            "connecting to Kite; no unencrypted fallback will be used."
        ) from exc
    finally:
        if wrote_probe:
            try:
                keyring.delete_password(probe_service, probe_account)
            except Exception as exc:
                raise RuntimeError(
                    "Could not remove the temporary OS credential-store check entry."
                ) from exc

    key = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    if key is None:
        key = secrets.token_hex(32)
        try:
            keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, key)
            if keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT) != key:
                raise RuntimeError("Credential store did not retain the OAuth encryption key.")
        except Exception as exc:
            raise RuntimeError(
                "Could not persist the Kite OAuth encryption key in the OS credential store."
            ) from exc
    return key
