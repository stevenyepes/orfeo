# SearXNG for Orfeo

A self-hosted [SearXNG](https://docs.searxng.org/) for Orfeo's web lookups
(D-127), run by rootless podman as a systemd user unit and
published on `127.0.0.1:8888` only.

| File | Installed to |
|---|---|
| `searxng.container` | `~/.config/containers/systemd/searxng.container` (a podman quadlet) |
| `settings.yml` | `~/.config/searxng/settings.yml`, mode 0600, with a new `secret_key` |

## Install

```sh
mise run searxng-install         # copies the files and reloads systemd; starts at next login
systemctl --user start searxng   # the first start pulls the pinned image
curl 'http://127.0.0.1:8888/search?q=orfeo&format=json'
```

The install never overwrites an existing `settings.yml`, so edits and the secret survive
a reinstall. The secret is generated at install time and is never in the repository.

A quadlet cannot be `systemctl enable`d: its `WantedBy=default.target` takes effect on
`daemon-reload`, so after an install SearXNG starts with every login. Remove the
`[Install]` section from the installed copy to start it only by hand.

`mise run searxng-uninstall` stops the container and removes the quadlet, and keeps
`~/.config/searxng`.

## Settings

On top of SearXNG's defaults (`use_default_settings: true`):

- `search.formats` adds `json`, the format Orfeo reads.
- `server.limiter: false`: one user on loopback needs no bot detection, so no valkey.
- `search.safe_search: 1` (moderate).
- The general engines are named, on or off, as measured (D-130): Google CSE and Yahoo
  on; Yandex (jurisdiction, though it answered), DuckDuckGo (CAPTCHA), Bing and Mwmbl
  (off-topic results), Google and Qwant (access denied), Brave (rate limited) and Yep
  (HTTP errors) off. Each has its reason
  beside it in `settings.yml`.
- Wikipedia, Wikidata and OpenStreetMap are removed: they cannot load without
  `general.contact_url`, which stays unset, since it would send a contact address to
  Wikimedia and OpenStreetMap with every query. Ahmia and Torch are removed too: they need
  a Tor proxy.

The install keeps an existing `settings.yml`, so an engine change here reaches an
installed SearXNG only by copying its `engines` sections by hand (keep your `secret_key`).

## Image

`searxng.container` pins a release tag, `docker.io/searxng/searxng:2026.11.23-a7163d091`,
the one measured. To bump it, pick a newer tag at
<https://hub.docker.com/r/searxng/searxng/tags>, set it in `Image=`, run
`mise run searxng-install` and `systemctl --user restart searxng`, then check
`journalctl --user -u searxng` for engines that fail to load and rerun a few lookups
against `/search?q=…&format=json`: the response's `unresponsive_engines` names each
engine that failed and why.

## Orfeo

A SearXNG on this machine is `trust = "local"`, which the default
`max_trust.search = "local"` allows:

```toml
[search]
kind = "searxng"
base_url = "http://127.0.0.1:8888"
trust = "local"
locales = { es = "es-CO", en = "en-US" }   # your region; a bare "es" searches as Spain
```

SearXNG sends the query to public engines from this machine: it hides you behind it from
those engines, not the words of the query.
