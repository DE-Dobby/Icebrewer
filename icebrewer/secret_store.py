"""Run keyring in a bounded subprocess. Never put credentials in argv."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


class Unavailable(ValueError):
    pass


def access(root, record, operation="get", value=None):
    # Bind the lookup to the destination, even if the JSON file is edited.
    identity = json.dumps([str(root.resolve()), record], sort_keys=True)
    account = hashlib.sha256(identity.encode()).hexdigest()
    try:
        proc = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve())],
            input=json.dumps([operation, account, value]),
            capture_output=True,
            text=True,
            timeout=6,
            check=True,
        )
        result = json.loads(proc.stdout)
        if operation != "get" or result:
            return result
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise Unavailable()


def backend():
    # Never invoke entry point discovery or accept alternate file backends.
    if os.getenv("PYTHON_KEYRING_BACKEND") or os.getenv("KEYCHAIN_PATH"):
        raise Unavailable()
    if sys.platform == "darwin":
        import ctypes

        from keyring.backends.macOS import Keyring

        security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        if security.SecKeychainSetUserInteractionAllowed(False):
            raise Unavailable()
        return Keyring()
    if sys.platform == "linux":
        import secretstorage
        from keyring.backends.SecretService import Keyring

        class Unlocked(Keyring):
            def get_preferred_collection(self):
                collection = secretstorage.Collection(
                    secretstorage.dbus_init(),
                    "/org/freedesktop/secrets/aliases/default",
                )
                self.unlock(collection)
                return collection

            def unlock(self, item):
                if item.is_locked():
                    raise Unavailable()

        return Unlocked()
    raise Unavailable()


if __name__ == "__main__":
    try:
        operation, account, value = json.load(sys.stdin)
        method = getattr(backend(), operation + "_password")
        args = [value] if operation == "set" else []
        print(json.dumps(method("Icebrewer", account, *args)))
    except Exception:
        sys.exit(1)
