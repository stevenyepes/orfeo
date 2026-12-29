# demeteo

[Demeteo](https://github.com/stevenyepes/demeteo)'s runs by voice, in Spanish or English (D-181): "¿qué
features están corriendo en Demeteo?", "¿qué está esperando mi aprobación en
Demeteo?". In a plan you can also ask "¿por qué falló la validación de la feature del
historial?", and, confirmed aloud, "reintenta ese paso". It is an MCP plugin: no code of
its own, only manifests for nine of Demeteo's MCP tools, each reviewed and pinned.

| Intent | Tool | Demeteo scope | Risk | Reached by |
|---|---|---|---|---|
| `demeteo_projects` | `list_projects` | read | green | template |
| `demeteo_features` | `list_features` | read | green | template; a project picked in a plan |
| `demeteo_gates` | `list_pending_gates` | read | green | template; a project picked in a plan |
| `demeteo_feature` | `get_feature` | read | green | a feature picked in a plan |
| `demeteo_refresh` | `refresh_run` | read | green | a feature picked in a plan |
| `demeteo_failure` | `get_failure_verdict` | read | green | a step picked in a plan; the agent answers |
| `demeteo_start` | `start_feature` | spend | **red** | a project picked in a plan |
| `demeteo_retry` | `retry_step` | spend | **red** | a step picked in a plan |
| `demeteo_rework` | `rework_from_critic` | spend | **red** | a gate picked in a plan |

Risk follows Demeteo's scope, which it prices by what a call costs you. A `read` tool
spends nothing and is green. `refresh_run` writes, but only what Demeteo's own poll
writes unasked. A `spend` tool starts or re-runs agents that cost money, so it is red:
Orfeo says the call whole ("demeteo retry_step: step_execution_id «…»") and waits for
your "confirmo". No `configure` tool is mapped (`create_workspace_project`,
`apply_run_shape_patch`), and the plugin never asks for that scope. Nothing here
approves a gate. Demeteo has no tool that does, and `demeteo_rework` only sends the
Standard pipeline's final gate back to fix what its critic found.

The listings are items (D-178): projects, features, a feature's steps, gates. A later
step of a plan picks one by number, and the intent that takes it has a `ref` slot and
no template, so the agent (`act`) reaches it. A plan picks from one list at a time:

- `demeteo_start` takes the project from `demeteo_projects`. The workflow is one of
  Demeteo's starter workflows, which every install seeds under fixed ids: `feature`
  (Standard Feature Pipeline), `bug`, `refactor`, `docs`. A workflow of your own cannot
  be started this way: no tool lists workflows, and a second id from another list
  could not be picked in the same plan. Placement, caps and attachments are left out,
  so a run uses the project's own compute and run shape.
- `demeteo_retry` takes a step from `demeteo_feature` or `demeteo_refresh`;
  `demeteo_failure` too.
- `demeteo_rework` takes a gate from `demeteo_gates`.

Every result is `external`. Feature titles, step names and logs come from Demeteo's
agents and other MCP clients, not only from you, so a value read there fills a later
slot only once you confirm it aloud (D-123).

## In Demeteo

Demeteo's MCP listener is off by default. Turn it on in Demeteo's Settings: it serves
`http://127.0.0.1:8765/mcp`, on this machine only.

## Enable it

```toml
[plugins]
enabled = ["/path/to/orfeo/contrib/plugins/demeteo"]

[layers.agent]
# The agent may use plugin intents only when named here (D-116). Leave out the red
# ones to keep the agent from proposing a run that spends, even confirmed:
tools = [
  "demeteo_projects", "demeteo_features", "demeteo_gates", "demeteo_feature",
  "demeteo_refresh", "demeteo_failure",
  "demeteo_start", "demeteo_retry", "demeteo_rework",
]
```

Slot values go only to Demeteo on this machine (`reaches = "local"`), so the default
`max_trust.plugin = "local"` allows it.

## Sign in

```sh
uv run orfeo mcp login demeteo
```

This opens Demeteo's consent screen in your browser through `xdg-open`, and also prints
the address. The screen asks for exactly `read` and `spend`. Approve it in Demeteo; the
redirect comes back to a one-off listener on 127.0.0.1. The token is kept in your
keyring (libsecret) and never on disk. Demeteo's tokens last 30 days and cannot be
refreshed: Demeteo gives no refresh token, so Orfeo's renewal (D-204) never applies.
When one ends, the daemon marks the intents idle as "needs sign-in: orfeo mcp login
demeteo", shows one toast, or one card on the DMS plugin's OSD, and waits for you to
sign in again. Each sign-in registers a new client in Demeteo.

## Pin the tools

Until the tools are pinned, every intent is idle: no model is offered it and the cheat
sheet leaves it out (D-151). With Demeteo's listener on and signed in:

```sh
uv run orfeo mcp tools demeteo    # the live tools, their arguments, pinned or not
uv run orfeo mcp pin demeteo      # checks each manifest against the live schemas
```

`pin` writes `mcp.lock.json` beside the manifests, the hash of each used tool's input
schema. When a Demeteo update changes a tool, its intents go idle with "tool
retry_step changed since pinned". Read what changed, then pin again.

## Limits

- A call waits up to 30 seconds, since a launch on another machine asks that machine
  first. A start or retry Orfeo gives up on may still have started: look in Demeteo
  before you ask again.
- What `demeteo_start` says is the feature's title and status. Demeteo marks a run it
  accepted but could not fully record (`credentials_parked`, `mirror_unrecorded`). A
  reply cannot say these only when present, so check Demeteo's Remote Runs.
- Lists carry up to 50 entries. A plan's model sees the first 20, and a reply names the
  first five.
- Not mapped: discoveries and tickets (`start_ticket`), step attempts, run events,
  machines, and `set_step_assignment`, which would need an agent and model said by name.
