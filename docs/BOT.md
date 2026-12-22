# Reminders and the Telegram bot

aquifer can tell you when to contribute, where the money goes, and when something needs a
look. There are two ways; pick one:

| | `aquifer bot` | `aquifer notify` |
|---|---|---|
| What it is | A program that stays running: answers commands and sends the scheduled messages | One message and exit |
| Schedule | Its own, in `config.toml`, with catch-up after the computer was off | Yours: cron, a systemd timer, an agent |
| Recording operations | Yes, from the phone, with confirmation buttons | No (use the CLI) |
| Needs Telegram | Yes | No: `--stdout` prints the message |

Both use the same data folder as the CLI ([`CLI.md`](CLI.md)) and the same two tasks:

- **recommend**: refresh the prices, then the orders for the plan's usual contribution.
- **check**: refresh the prices; write only if something needs attention:
  - a transfer between funds is due now;
  - a large drift that only a taxable sale would fix ([`TAX.md`](TAX.md));
  - a price that could not be fetched, that stopped changing (older than
    `max_price_age_days`), or a new price held back for a large move;
  - a transfer in transit for too long.

<img src="media/telegram.gif" width="420" alt="Telegram: /recommend sends 500 EUR to the small cap ETF; after &quot;I've executed these&quot; the bot asks what was bought and records it; /status shows the new weights; /withdraw 5000 says what to sell">

## Setting up the bot

1. **Create the bot.** In Telegram, talk to `@BotFather`, send `/newbot` and follow the
   steps. It gives you a token such as `123456:ABC-...`.
2. **Give the token to aquifer** through the environment, never in a file of the repo:

   ```
   export AQUIFER_TELEGRAM_TOKEN='123456:ABC-...'
   ```

3. **Find your chat id.** Run `aquifer bot setup` and send any message to your bot. It
   answers with your chat id and prints it:

   ```
   $ aquifer bot setup
   Send any message to your bot from Telegram; waiting up to 120 s...
     chat id 123456789  ana

   Add to ~/.aquifer/config.toml:

   [telegram]
   chat_ids = [123456789]
   ```

4. **Edit `config.toml`** in the data folder (`aquifer init` creates it):

   ```toml
   timezone = "Europe/Madrid"      # optional; default: the computer's

   [telegram]
   chat_ids = [123456789]          # only these chats are answered
   language = "es"                 # "en" (default) or "es"
   ```

5. **Run it:** `aquifer bot`. To keep it running after you log out, see
   [Running it as a service](#running-it-as-a-service).

## The schedule

Without `[[jobs]]` blocks in `config.toml`, the bot runs these two:

- **recommend**, monthly, at 09:00 on the plan's `day_of_month` (day 1 if the plan has none);
- **check**, weekly, on Monday at 09:00.

To change them, list your own jobs. Listing any replaces both defaults; `jobs = []` turns
the schedule off.

```toml
[[jobs]]
task = "recommend"
every = "month"      # "day", "week" or "month"
on = 25              # day 1-28 for "month"; "mon".."sun" for "week"; nothing for "day"
at = "19:30"

[[jobs]]
task = "check"
every = "week"
on = "fri"
at = "09:00"
```

- **The machine was off.** At the next start, a missed job runs once: the latest missed
  slot, not each one. A week away sends one check, not seven daily ones.
- **The bot starts for the first time,** or a job is new. The job only runs if its time is
  today; otherwise it waits for the next one. Starting the bot on the 19th does not send
  that month's reminder at once.
- **A check and a recommendation are due together.** Only the recommendation is sent, since
  it already holds everything the check would say.
- The bot remembers the last run of each job in `bot_state.json`, in the data folder.

## Commands

The commands exist in English and Spanish, whatever the language of the messages. The
Telegram menu shows the ones of your language.

| English | Spanish | What it does |
|---|---|---|
| `/status` | `/estado` | Value, gain, each asset against its target, and whether anything is due |
| `/recommend [EUR]` | `/recomendar [EUR]` | Orders for a contribution: the plan's, another amount, or `0` for transfers only |
| `/fetch` | `/precios` | Refresh the prices |
| `/buy ASSET UNITS EUR [DATE]` | `/compra …` | Record a purchase; EUR paid, fees included |
| `/sell ASSET UNITS EUR [DATE]` | `/venta …` | Record a sale; EUR received. Shows the gain and estimated tax |
| `/transfer out FROM TO UNITS EUR [DATE]` | `/traspaso salida …` | A fund was redeemed toward another |
| `/transfer in TO UNITS [FROM] [DATE]` | `/traspaso entrada …` | The destination fund received the units |
| `/undo` | `/deshacer` | Remove the last recorded operation |
| `/history` | `/historial` | The last 10 operations |
| `/tax ASSET UNITS` or `/tax ASSET 1000 EUR` | `/impuestos …` | Gain and estimated tax of a sale, without recording it |
| `/withdraw EUR [YEARS]` | `/retirar EUR [AÑOS]` | What to sell to have that cash free of tax, in which order ([`WITHDRAW.md`](WITHDRAW.md)); records nothing |
| `/help` | `/ayuda` | This list, and the aliases of your assets |

- Assets are named by their alias or ISIN, as in the CLI.
- Numbers take a dot or a comma for decimals: `3,5`, `1.040,50` and `1040.50` all work.
  In an amount of EUR, `1.040` is one thousand and forty; in units, `5.263` is a decimal.
- Dates are `2026-12-01` or `1/12/2026`; without one, today.

**Nothing is written without a button.** An operation, an undo, or a held-back price is
shown first, with **Record / Cancel** buttons:

```
🛒 Compra de 3,5 participaciones de world por 210,00 € el 18/12/2026
Precio por participación: 60,0000 € (último conocido 60,0000 el 17/12/2026)
world: 100 → 103,5 participaciones
[✅ Registrar] [✖️ Cancelar]
```

- The preview runs the same checks and warnings as the CLI.
- The buttons expire after 15 minutes.
- If the log changed between the preview and the button (another command, the CLI, an
  editor), nothing is written.

## Recording what you executed, step by step

A message with orders carries a **✅ I've executed these** button. It appears on the
scheduled recommendation, on `/recommend`, and on a check that advises a transfer. Press it
once you have placed the orders. The bot then asks for the real figures, one order at a
time:

```
Bot: 1/3 · world: ¿cuántas participaciones recibiste y cuánto pagaste en total?
     Recomendado: 300,00 € (~5 participaciones).
     Responde «participaciones euros», o solo las participaciones si pagaste 300,00 €.
     [⏭ Omitir] [✖️ Cancelar]
Tú:  4,9
Bot: 2/3 · trend: …
Tú:  0,99 99,50
Bot: 3/3 · scv: …
Tú:  1,25 100,3 17/12/2026
Bot: Para registrar:
     🛒 Compra de 4,9 participaciones de world por 300,00 € el 18/12/2026
     🛒 Compra de 0,99 participaciones de trend por 99,50 € el 18/12/2026
     🛒 Compra de 1,25 participaciones de scv por 100,30 € el 17/12/2026
     [✅ Registrar todo] [✖️ Cancelar]
```

- **Each answer is only numbers:** `units EUR`, or just `units` when you paid exactly the
  advised amount. A date may follow; without one, today.
- **A wrong answer is refused at once**, with the reason, and the same question is asked
  again: a typo, a future date, selling more than you hold.
- **Skip** an order you did not place, or placed differently; record that one with
  `/buy`. **Cancel** drops the whole recording.
- **Nothing is written until "Record all"**, and then everything goes in one write: all
  of it or none. The summary shows the usual warnings, such as a price far from the last
  known one.
- **The button stays valid for 14 days**, also across restarts of the bot. It works only
  once: after the orders are recorded, it answers that it has expired.
- **Unanswered for 30 minutes,** the recording is dropped; press the button again.

**Transfers between funds take two steps.** In the flow, a transfer asks for the units
redeemed from the source fund and records the *transfer out*. The money is then in transit.
When the units reach the destination fund, days later, press **📥 A transfer arrived**. It
appears in `/status` while money is in transit, and in the weekly check when a transfer has
been waiting for more than 10 days. It asks for the units received and records the
*transfer in*.

**Prices held back.** A new price more than 15 % away from the stored one is held back
([`DATA.md`](DATA.md)). The message then carries a **Accept the new prices** button, the
bot's equivalent of `aquifer fetch --accept-jumps`.

## `aquifer notify`: one message, for your own scheduler or an agent

```
aquifer notify recommend            # send the orders for the plan's contribution
aquifer notify check                # send only if something needs attention
aquifer notify check --stdout       # print instead of sending: no Telegram needed
```

| Option | Effect |
|---|---|
| `--stdout` | Print the message instead of sending it to Telegram |
| `--no-fetch` | Use the stored prices |
| `--always` | `check`: also report when nothing needs attention |
| `--lang en\|es` | Language of the message (default: `config.toml`, else English) |

It uses the token and `chat_ids` of `config.toml`, and ignores its `[[jobs]]`.

With cron (`crontab -e`), the defaults of the bot become:

```
AQUIFER_TELEGRAM_TOKEN=123456:ABC-...
0 9 1 * *  aquifer notify recommend
0 9 * * 1  aquifer notify check
```

An agent can run `aquifer notify check --stdout` and decide what to do with the text. For
recording operations it is better served by the MCP server (planned).

## Running it as a service

On Linux with systemd, as a user service that starts with the computer:

```
mkdir -p ~/.config/systemd/user ~/.config/aquifer
cp examples/systemd/aquifer-bot.service ~/.config/systemd/user/
echo "AQUIFER_TELEGRAM_TOKEN=123456:ABC-..." > ~/.config/aquifer/bot.env
chmod 600 ~/.config/aquifer/bot.env
systemctl --user daemon-reload
systemctl --user enable --now aquifer-bot
loginctl enable-linger "$USER"      # keep it running when you are logged out
journalctl --user -u aquifer-bot -f # its log
```

Edit `ExecStart` in the unit if `aquifer` is not in `~/.local/bin`. For `notify` instead,
[`examples/systemd/`](../examples/systemd/) has a service and two timers. Their
`Persistent=true` makes up for runs missed while the computer was off.

On macOS, a `launchd` agent with `KeepAlive` does the same. On Windows, use the Task
Scheduler ("at log on", restart on failure).

## Privacy and safety

- **The token is a password.** Whoever has it can impersonate your bot. It lives only in the
  environment variable, and aquifer hides it in every error. If it leaks, revoke it with
  `@BotFather` (`/revoke`).
- **Telegram sees the messages.** Bot chats are not end-to-end encrypted: your weights,
  amounts and fund names pass through Telegram's servers. Use `notify --stdout` with another
  channel if that is not acceptable.
- **Only your chats are answered.** Messages and buttons from any chat not in `chat_ids`
  are ignored, and logged with their chat id.
- **The bot never trades.** It reads and writes the same three files as the CLI, with the
  same checks, lock and `.bak` copy. It cannot reach your broker.
- Messages are in your language. Only errors in the format of a file, and what a price
  website answered, stay in English.
- **Splits** are too rare for a command here: record them with `aquifer split`, or through an
  agent ([`CLI.md`](CLI.md)).
