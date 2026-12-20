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

With stdio, Hermes starts `aquifer` inside its own container, so aquifer and the data must
be there. `aquifer deploy` prepares a folder with everything, and its `install.sh` does the
rest inside the container. Three steps:

**1. On your computer,** with the NAS folder reachable (a mounted share):

```
aquifer deploy /mnt/nas/docker/aquifer
```

This copies the code, your plan and your data (from `~/.aquifer`, or `--home`). Running it
again updates the code and never touches the data on the NAS.

**2. Mount the folder in the Hermes container,** in its `docker-compose.yml`, then run
`docker compose up -d`:

```yaml
    volumes:
      - /volume1/docker/aquifer:/data/aquifer
      - /volume1/docker/aquifer/plan:/data/aquifer/plan:ro
```

The second line makes the plan read-only for Hermes. Hermes has its own terminal and file
tools, and without this line it could edit `plan.toml` directly, bypassing aquifer and its
checks.

**3. Install:**

```
docker exec hermes sh /data/aquifer/install.sh
```

`install.sh` does the following:
- creates a venv in the folder and installs the dependencies (it needs Python 3.11 or newer
  in the container);
- declares the `aquifer` MCP server and `cron.mirror_delivery` in the Hermes `config.yaml`,
  keeping a `.bak`;
- writes the reminder scripts and creates their cron jobs ([below](#reminders-with-hermes-cron));
- runs `hermes mcp test aquifer`.

Every step is skipped when already done. A step it cannot do is printed with what to do by
hand. Then restart Hermes, or send `/reload-mcp` in a chat. Hermes names the tools
`mcp_aquifer_status`, `mcp_aquifer_recommend`, and so on.

**Notes:**
- **To update aquifer,** run `aquifer deploy` again, then step 3. Step 3 also repairs the
  venv when an update of the Hermes image changes its Python.
- **No environment variables are needed.** The launcher `/data/aquifer/bin/aquifer` sets
  the data and plan paths. Use it for anything by hand in the container, such as
  `docker exec hermes /data/aquifer/bin/aquifer status`.
- **Set `timezone = "Europe/Madrid"`** in `data/config.toml`, since the container usually
  runs in UTC. Add `TZ=Europe/Madrid` to the container's `environment` so the cron jobs run
  at your local time as well.
- **Read-only server:** to forbid writing, change `args` to `["mcp", "--read-only"]` in
  `config.yaml`.

**Applying a plan proposal.** `check_plan` saves `plan.proposed.toml` in `data/`. Apply it
from your computer through the share:

```
aquifer plan apply <share>/data/plan.proposed.toml --home <share>/data --plan <share>/plan/plan.toml
```

You can also copy it over `plan/plan.toml` by hand, but then no `.bak` is kept unless you
make one first.

### Approving writes yourself (Hermes)

According to the Hermes documentation, every tool call to a server with `trust: untrusted`
asks for your approval. Declaring aquifer twice puts only `confirm` behind that approval,
so the agent cannot write without your consent, whatever it decides:

```yaml
mcp_servers:
  aquifer:                           # everything but confirm, no questions
    command: "/data/aquifer/bin/aquifer"
    args: ["mcp"]
    tools:
      exclude: [confirm]
  aquifer_confirm:                   # only confirm, approved by you each time
    command: "/data/aquifer/bin/aquifer"
    args: ["mcp"]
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

`install.sh` sets this up. What it does, in case you set it up by hand:

**1. It makes cron messages part of the chat,** so your reply has them in context:

```yaml
# ~/.hermes/config.yaml
cron:
  mirror_delivery: true
```

**2. It creates two script-only jobs.** They run aquifer without the model, so they cost no
tokens and always give the same text. Scripts live in `~/.hermes/scripts/`:

```sh
# ~/.hermes/scripts/aquifer-month.sh   (aquifer-week.sh runs `notify check` instead)
#!/bin/sh
exec /data/aquifer/bin/aquifer notify recommend --stdout --lang es
```

```
hermes cron create "0 9 1 * *" --no-agent --script aquifer-month.sh --deliver telegram --name aquifer-month
hermes cron create "0 9 * * 1" --no-agent --script aquifer-week.sh --deliver telegram --name aquifer-week
```

- **To change when they run,** edit the jobs with `hermes cron`. `install.sh` will not
  recreate a job that already exists.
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
