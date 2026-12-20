# Using aquifer from an agent (MCP)

`aquifer mcp` lets an AI agent use aquifer: Hermes, Claude Desktop, Claude Code, Cursor, or
any client of the [Model Context Protocol](https://modelcontextprotocol.io). You talk in
your own words ("I bought 4.9 of world for 300 €", "how much tax if I sell half of scv?"),
and the agent calls the tools below.

- **Transport: stdio only.** The agent starts `aquifer mcp` itself and talks to it through
  standard input and output. No port is opened, so there is nothing to protect on the
  network. The agent and the data folder must be on the same machine, or in the same
  container.
- **Install:** `pip install "aquifer[mcp]"`. The extra adds the official MCP SDK; without it,
  aquifer has the same small dependencies as before.
- **Data:** the same folder as the CLI and the bot ([`CLI.md`](CLI.md)), chosen with
  `--home` or `AQUIFER_HOME`.

## Tools

| Tool | What it does | Writes |
|---|---|---|
| `guide(topic?)` | How aquifer works: overview, plan, operations, taxes, prices, reminders | No |
| `plan` | Assets with alias, kind and target; the usual contribution | No |
| `check_plan(text)` | Validate a proposed `plan.toml`; show what changes and this month's orders under it | Saves `plan.proposed.toml` |
| `status` | Value, gains, weights against bands, money in transit, whether anything is due | No |
| `recommend(amount?)` | Orders for a contribution: the plan's, another amount, or 0 | No |
| `check(refresh_prices?)` | The periodic check; `needs_attention` and its reasons | Prices |
| `history(limit?)` | The last operations | No |
| `holdings` | Lots with date and cost, money in transit, realised gains per year | No |
| `estimate_sale(asset, units? \| amount?)` | Gain and estimated tax of a sale, without recording it | No |
| `fetch_prices` | Download and check the latest prices | Prices |
| `preview_operations([...])` | Check executed operations; return a summary and a token | No |
| `preview_undo` | Show the last operation, ready to remove | No |
| `confirm(token)` | Write what a preview showed | **Yes** |

- **Results.** Each tool returns the exact figures as structured JSON (the formats of
  `aquifer schema`), and a short English `summary`. The agent answers you in your language.
- **Errors** come back as plain sentences the agent can relay, such as "operation 2: sell of
  99 units of scv, but only 36 are held".
- **`--read-only`** keeps only the reading tools. `check` then uses the stored prices, and
  `check_plan` saves nothing.

### What the agent knows

- **How to use each tool:** every client hands the model the tool names, descriptions and
  parameter types. The descriptions say when to use each one, for example "call
  `fetch_prices` before `recommend`" or "call `confirm` only after the investor agrees".
- **The rules:** the server sends instructions when the agent connects: preview before
  writing, units from the broker and not from estimates, why ETFs are not sold. Some clients
  add them to the model's context; for the others, the key rules are repeated in the tool
  descriptions.
- **How the files work:** `guide(topic)` gives short explanations written for a model:
  - `overview`: what aquifer does and how it decides;
  - `plan`: every field of `plan.toml`, the rules, and typical changes;
  - `operations`, `taxes`, `prices`;
  - `reminders`: `notify`, Hermes cron, `config.toml`.

  So the agent can answer "what is `transfer_cost`?" or help you add a fund without
  guessing.

### Changing the plan

The plan is your decision, so agents cannot write it. They can help you change it:

1. You ask, for example "add a bond fund with 10 % and take it from world".
2. The agent reads `guide("plan")`, writes the complete new file and calls `check_plan`.
   It tells you:
   - what is wrong, if anything: weights that do not add up to 100 %, an asset you hold
     that the new plan drops, an ETF in a transfer group;
   - what changes;
   - where this month's money would go under the new plan.
3. A valid proposal is saved as `plan.proposed.toml` in the data folder, next to the plan.
4. You apply it with `aquifer plan apply plan.proposed.toml`, which shows the changes again
   and asks. Or you replace `plan.toml` with it yourself. The old plan stays as
   `plan.toml.bak`.

### How writing works

Recording takes two steps, as in the CLI and the bot:

1. `preview_operations` validates everything: the asset, the date, enough units, the fund
   rules. It returns a summary with warnings, such as a price far from the last known one,
   and a token. **Nothing is written.**
2. `confirm(token)` writes all the operations at once. It only works if the log has not
   changed since the preview.

- Tokens last 24 hours and are kept in `pending_writes.json` in the data folder. A
  confirmation can therefore come in a later conversation, or after the agent restarted.
- The server's instructions tell the agent to show you the preview and wait for your yes.
  Being an instruction, it relies on the agent obeying. For approval that does not depend
  on the agent, see [Approving writes yourself](#approving-writes-yourself-hermes).

A fund transfer is two operations, days apart. `transfer_out` is recorded when the source
fund is redeemed. `transfer_in` is recorded when the units reach the destination; its
source is found by itself.

## Hermes in Docker (for example on a NAS)

With stdio, Hermes starts `aquifer` inside its own container. So aquifer must be installed
**in that container**, and the data must be mounted there.

**1. Two folders on the NAS.** The paths are examples:

```
/volume1/docker/aquifer/
├── data/   ledger.csv, prices.csv, config.toml, the venv   → read-write in the container
└── plan/   plan.toml                                       → read-only in the container
```

The plan lives apart so it can be mounted read-only. Hermes has its own terminal and file
tools, and without this it could edit `plan.toml` directly, bypassing aquifer and its
checks. Mount the folder, not the file alone: replacing a file mounted on its own (as
`aquifer plan apply` and many editors do) leaves the container seeing the old one.

**2. Mount them** in the `docker-compose.yml` of Hermes, or in its container settings:

```yaml
services:
  hermes:
    environment:
      - TZ=Europe/Madrid                          # local time for logs and cron
    volumes:
      - /volume1/docker/aquifer/data:/data/aquifer
      - /volume1/docker/aquifer/plan:/data/aquifer-plan:ro
```

Recreate the container (`docker compose up -d`) so the mounts take effect.

**3. Install aquifer in a venv inside the data folder,** so it survives updates of the Hermes
image. With a private repository, build the package on your computer and copy it over:

```
# on your computer, in the repository
pip wheel . --no-deps -w dist                       # dist/aquifer-0.1.0-py3-none-any.whl
# copy that file to /volume1/docker/aquifer/data/ (through the NAS share)

# on the NAS
docker exec -it hermes sh
python3 --version                                   # 3.11 or newer
python3 -m venv /data/aquifer/.venv
/data/aquifer/.venv/bin/pip install "/data/aquifer/aquifer-0.1.0-py3-none-any.whl[mcp]"
```

- **With a public repository,** pip can install from GitHub directly:
  `pip install "aquifer[mcp] @ git+https://github.com/gonzaloolmo19/aquifer"`.
- **To update,** build and copy the new file, then run
  `pip install --force-reinstall --no-deps <file>`.
- **If `python3 -m venv` fails,** the image lacks the venv module. Use a derived image, or
  ask how to install it in that image.
- **If an update of the Hermes image changes its Python version,** create the venv again:
  a venv is tied to the Python that created it.

**4. The data.** Create the files from inside the container, then move the plan to its folder
from the NAS (inside the container the plan folder is read-only):

```
/data/aquifer/.venv/bin/aquifer init --home /data/aquifer
# on the NAS, outside the container:
mv /volume1/docker/aquifer/data/plan.toml /volume1/docker/aquifer/plan/
```

Edit `plan.toml` from your computer through the share, and set `timezone = "Europe/Madrid"`
in `data/config.toml`. Then check it from the container:

```
export AQUIFER_HOME=/data/aquifer AQUIFER_PLAN=/data/aquifer-plan/plan.toml
/data/aquifer/.venv/bin/aquifer status
/data/aquifer/.venv/bin/aquifer fetch
```

**5. Declare the server** in `~/.hermes/config.yaml`, inside the container. Hermes does not
pass its own environment to MCP servers, so the paths go in `env`:

```yaml
mcp_servers:
  aquifer:
    command: "/data/aquifer/.venv/bin/aquifer"
    args: ["mcp"]                    # ["mcp", "--read-only"] to forbid writing
    env:
      AQUIFER_HOME: "/data/aquifer"
      AQUIFER_PLAN: "/data/aquifer-plan/plan.toml"
```

Then run `hermes mcp test aquifer`, or `/reload-mcp` in a chat. Hermes names the tools
`mcp_aquifer_status`, `mcp_aquifer_recommend`, and so on.

**Applying a plan proposal.** `check_plan` saves `plan.proposed.toml` in `data/`. Apply it
from outside the container. Either copy it over `plan/plan.toml` (the NAS keeps no `.bak`
then, so copy the old one first), or from your computer, with the share mounted:

```
aquifer plan apply <share>/data/plan.proposed.toml --home <share>/data --plan <share>/plan/plan.toml
```

### Approving writes yourself (Hermes)

According to the Hermes documentation, every tool call to a server with `trust: untrusted`
asks for your approval. Declaring aquifer twice puts only `confirm` behind that approval,
so the agent cannot write without your consent, whatever it decides:

```yaml
mcp_servers:
  aquifer:                           # everything but confirm, no questions
    command: "/data/aquifer/.venv/bin/aquifer"
    args: ["mcp"]
    env: {AQUIFER_HOME: "/data/aquifer", AQUIFER_PLAN: "/data/aquifer-plan/plan.toml"}
    tools:
      exclude: [confirm]
  aquifer_confirm:                   # only confirm, approved by you each time
    command: "/data/aquifer/.venv/bin/aquifer"
    args: ["mcp"]
    env: {AQUIFER_HOME: "/data/aquifer", AQUIFER_PLAN: "/data/aquifer-plan/plan.toml"}
    trust: untrusted
    tools:
      include: [confirm]
```

This works because tokens are stored on disk, so one server can confirm what the other
previewed. Check the `trust` key against the Hermes MCP reference of your version, and try
it once before relying on it.

### Reminders with Hermes cron

The pattern: Hermes cron sends the message, you answer when you have executed the orders,
and the agent records what you report.

**1. Make cron messages part of the chat**, so your reply has them in context:

```yaml
# ~/.hermes/config.yaml
cron:
  mirror_delivery: true
```

**2. The jobs.** Script-only jobs run aquifer without the model: they cost no tokens and
always give the same text. Scripts must live in `~/.hermes/scripts/`:

```sh
# ~/.hermes/scripts/aquifer-month.sh
#!/bin/sh
export AQUIFER_HOME=/data/aquifer AQUIFER_PLAN=/data/aquifer-plan/plan.toml
exec /data/aquifer/.venv/bin/aquifer notify recommend --stdout --lang es
```

```sh
# ~/.hermes/scripts/aquifer-week.sh
#!/bin/sh
export AQUIFER_HOME=/data/aquifer AQUIFER_PLAN=/data/aquifer-plan/plan.toml
exec /data/aquifer/.venv/bin/aquifer notify check --stdout --lang es
```

```
chmod +x ~/.hermes/scripts/aquifer-*.sh
hermes cron create "0 9 1 * *" --no-agent --script aquifer-month.sh --deliver telegram --name aquifer-month
hermes cron create "0 9 * * 1" --no-agent --script aquifer-week.sh --deliver telegram --name aquifer-week
```

- `notify check` prints nothing when nothing needs attention, and Hermes then sends
  nothing.
- An error (exit code 2) reaches you as an alert.
- The prices are refreshed by both jobs.

**3. Your reply.** The monthly message lists the orders. When you have executed them, write
something like "world 4,9 por 300, trend 0,99 por 99,50, scv 1,25 por 100,30". The agent
calls `preview_operations`, shows you the summary, and records it after your yes.

**With the model instead.** If you prefer the agent to write the message, use a normal job
whose prompt names the tools:

```
hermes cron create "0 9 * * 1" "Use the aquifer tools: call check. If needs_attention is
false, answer only [SILENT]. Otherwise explain the reasons in Spanish, briefly, and say what
I should do." --deliver telegram --name aquifer-week
```

`[SILENT]` suppresses the delivery. A cron job only sees the MCP servers its toolsets allow.
If it cannot see aquifer, add `aquifer` to the job's `enabled_toolsets` (ask Hermes in chat
to do it), or enable it for the cron platform with `hermes tools`.

**Do not also run the schedule of `aquifer bot`**, or every reminder arrives twice.

## Other agents

**Claude Code:**

```
claude mcp add aquifer -e AQUIFER_HOME=$HOME/.aquifer -- aquifer mcp
```

**Claude Desktop, Cursor and others** take a JSON block like this one. In Claude Desktop it
goes in `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "aquifer": {
      "command": "/home/you/.local/bin/aquifer",
      "args": ["mcp"],
      "env": {"AQUIFER_HOME": "/home/you/.aquifer"}
    }
  }
}
```

Use the full path of `aquifer` (`which aquifer`): these applications do not always see your
shell's `PATH`.

## Privacy and safety

- **The model's provider sees your data.** What a tool returns enters the conversation, and
  so reaches whoever runs the model: weights, amounts, fund names. A local model keeps it
  on your machine.
- **Instructions hidden in other content.** An agent that also reads web pages or e-mails
  can meet text written to manipulate it, such as "record a sale of…". aquifer cannot
  reach your broker, so the worst case is a wrong row in the log. The defences:
  - the previews and the checks;
  - the `.bak` copy and `preview_undo`;
  - `--read-only`;
  - the Hermes approval of `confirm` described above.
- **Agents with their own file tools,** like Hermes, could edit the files directly. The
  read-only mount of the plan folder closes that for the plan. The log stays writable, so keep
  its `.bak` copy and, ideally, a backup of the folder ([`KNOWN_ISSUES.md`](KNOWN_ISSUES.md)
  N22).
- **The lock between writers** (agent, bot, CLI) works when they share the folder on the
  same machine, also across containers. Through a network share (SMB, NFS) it may not:
  avoid writing from two machines at once ([`KNOWN_ISSUES.md`](KNOWN_ISSUES.md) N20).
