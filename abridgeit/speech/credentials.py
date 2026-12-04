"""API keys for online engines, kept in Windows Credential Manager (or the platform's keyring).

Nothing is written to settings files, so keys can't end up in a backup or a git repository.
An environment variable (e.g. GOOGLE_API_KEY) works too and wins over the stored key.
"""

import os

SERVICE = "AbridgeIt"
OLD_SERVICES = ("NarrateIt",)   # keys stored before NarrateIt became part of AbridgeIt

# account -> (what it's called, environment variable)
ACCOUNTS = {
    "google": ("Google Cloud API key", "GOOGLE_API_KEY"),
}


def get(account: str) -> str:
    env = ACCOUNTS.get(account, ("", ""))[1]
    if env and os.environ.get(env):
        return os.environ[env].strip()
    try:
        import keyring
        key = (keyring.get_password(SERVICE, account) or "").strip()
        for old in OLD_SERVICES if not key else ():
            key = (keyring.get_password(old, account) or "").strip()
            if key:     # bring it over, so it's kept under AbridgeIt from now on
                keyring.set_password(SERVICE, account, key)
                break
        return key
    except Exception:
        return ""


def store(account: str, secret: str) -> None:
    import keyring
    secret = secret.strip()
    if secret:
        keyring.set_password(SERVICE, account, secret)
    else:
        forget(account)


def forget(account: str) -> None:
    import keyring
    try:
        keyring.delete_password(SERVICE, account)
    except keyring.errors.PasswordDeleteError:
        pass


def from_environment(account: str) -> bool:
    env = ACCOUNTS.get(account, ("", ""))[1]
    return bool(env and os.environ.get(env))
