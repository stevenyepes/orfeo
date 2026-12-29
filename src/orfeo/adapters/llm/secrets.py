"""API keys from references (D-014): `env:VAR`, or `secret:attribute=value,...` looked up
in libsecret with `secret-tool`. Held in memory only; never logged, never in a message.

An MCP plugin's OAuth sign-in (D-181) is kept in libsecret the same way, stored with
`secret-tool store`, the secret on its stdin, never in its argv."""

import subprocess
from collections.abc import Mapping

from orfeo.application.ports import Failure

SECRET_TOOL_TIMEOUT = 5.0
KEYRING_PROGRAM = "secret-tool"


def resolve_key(
    reference: str, environ: Mapping[str, str], *, what: str = "api_key"
) -> str | Failure:
    """The key a reference names, or why it cannot be had, said of `what`. A locked
    keyring is a failure like any other: the provider, or the plugin (D-161), is then
    unavailable, never bypassed."""
    kind, _, rest = reference.partition(":")
    match kind:
        case "env":
            value = environ.get(rest, "")
            return value or Failure(f"{what}: environment variable {rest} is not set")
        case "secret":
            pairs = [pair.partition("=") for pair in rest.split(",")]
            found = lookup_secret({key: value for key, _, value in pairs}, what)
            if found is None:
                return Failure(f"{what}: no secret with {rest} in the keyring (or it is locked)")
            return found
        case _:
            return Failure(f"{what}: not an 'env:' or 'secret:' reference")


def lookup_secret(attributes: Mapping[str, str], what: str) -> str | Failure | None:
    """The secret stored under `attributes`; None when there is none (or the keyring is
    locked, which `secret-tool` does not tell apart)."""
    done = _secret_tool(["lookup", *_pairs(attributes)], what)
    if isinstance(done, Failure):
        return done
    secret = done.stdout.decode(errors="replace").rstrip("\n")
    if done.returncode != 0 or not secret:
        return None
    return secret


def store_secret(
    attributes: Mapping[str, str], label: str, secret: str, what: str
) -> Failure | None:
    """Keep `secret` under `attributes`, replacing what was there."""
    done = _secret_tool(["store", f"--label={label}", *_pairs(attributes)], what, secret)
    if isinstance(done, Failure):
        return done
    if done.returncode != 0:
        return Failure(f"{what}: secret-tool could not store it (is the keyring locked?)")
    return None


def clear_secret(attributes: Mapping[str, str], what: str) -> Failure | None:
    """Forget what is stored under `attributes`; nothing stored is no failure."""
    done = _secret_tool(["clear", *_pairs(attributes)], what)
    return done if isinstance(done, Failure) else None


def _pairs(attributes: Mapping[str, str]) -> list[str]:
    return [part for key, value in attributes.items() for part in (key, value)]


def _secret_tool(
    arguments: list[str], what: str, secret: str | None = None
) -> subprocess.CompletedProcess[bytes] | Failure:
    try:
        # Pipes, not the temporary files run_captured uses: the key must not touch disk.
        return subprocess.run(  # noqa: S603 - fixed program, attributes as argv
            [KEYRING_PROGRAM, *arguments],
            input=None if secret is None else secret.encode(),
            stdin=subprocess.DEVNULL if secret is None else None,
            capture_output=True,
            timeout=SECRET_TOOL_TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        return Failure(f"{what}: secret-tool not found (install libsecret)")
    except subprocess.TimeoutExpired:
        return Failure(f"{what}: secret-tool timed out (is the keyring locked?)")
    except OSError as error:
        return Failure(f"{what}: secret-tool: {error.strerror or error}")


class KeyringSecrets:
    """A provider's key kept in libsecret for Orfeo's app (D-211), under the attribute
    the references already use, `provider=<name>`: the reference it gives is
    `secret:provider=<name>`. The key goes on `secret-tool`'s stdin, never its argv, and
    is never written to disk, logged or put in a failure."""

    def store(self, provider: str, secret: str) -> str | Failure:
        attributes = {"provider": provider}
        failure = store_secret(
            attributes, f"Orfeo: {provider}", secret, f"providers.{provider}.api_key"
        )
        if failure is not None:
            return failure
        return f"secret:provider={provider}"
