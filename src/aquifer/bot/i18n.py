"""Texts of the bot and of ``aquifer notify``, in English and Spanish.

Every message is a format string under the same key in both languages; a test
checks that the keys and their fields match. Numbers follow each language's
convention (``1,234.56`` / ``1.234,56``).

The core speaks English; :func:`say` translates its messages (:mod:`aquifer.notices`).
What has no code stays in English: errors in the format of a file, and what a price
website or the network answered.
"""

from __future__ import annotations

import datetime as dt
from string import Formatter
from typing import Any, Final

from aquifer.contracts.config import Language
from aquifer.notices import Notice

__all__ = ["MESSAGES", "NOTICES_ES", "money", "number", "pct", "say", "t", "units"]

MESSAGES: Final[dict[Language, dict[str, str]]] = {
    "en": {
        # status
        "status_head": "💼 {value} EUR · unrealised gain {gain} ({share})",
        "status_asset": "{mark} {label}: {weight} (target {target})",
        "status_transit": "   incl. {amount} EUR in transit",
        "action_none": "✅ Nothing to do: every asset is inside its band.",
        "action_transfer": "🔁 A transfer between funds is due: /recommend 0",
        "action_wait": "⏳ Outside a band, but only new money can fix it: /recommend",
        "nothing_held": "Nothing is held yet. Record your positions with /buy, or see the first "
                        "orders with /recommend EUR.",
        "next_contribution": "Next contribution: {amount} EUR.",
        # recommendation
        "rec_head": "📅 Contribution of {amount} EUR · {date}",
        "rec_head_none": "📅 Transfers only · {date}",
        "order_contribution": "→ {amount} EUR to {label} (~{units} units)",
        "order_transfer": "🔁 Transfer {amount} EUR: {source} → {target}",
        "no_orders": "No orders.",
        "drift": "⚠️ Large drift: {label} at {weight} (target {target}). Selling back to {to} "
                 "would cost about {tax} EUR in tax; aquifer does not sell, new money keeps "
                 "correcting it.",
        "unresolved": "Still outside the band after the orders: {labels}",
        # check
        "check_head": "🔎 Check · {date}",
        "check_ok": "✅ Nothing needs attention.",
        "plan_changed": "⚠️ plan.toml changed without `aquifer plan apply`. If you changed it, "
                        "run `aquifer plan accept`; if not, check it (the previous version may "
                        "be in plan.toml.bak).",
        "stale_transfer": "⏳ Transfer of {amount} EUR from {source} to {target} pending since "
                          "{date}: record it with /transfer in when it arrives.",
        # prices
        "prices_summary": "💶 Prices: {updated} updated, {unchanged} unchanged.",
        "price_failed": "❗ No new price for {label}: {detail}",
        "price_kept": "❗ New price of {label} held back: {detail}",
        "stale_price": "❗ The price of {label} has not changed since {date}: check that the asset "
                       "still exists and its price source.",
        "price_older": "the source has {new}, older than the stored {old}",
        "price_jump": "{price} moves {change} since {date}; check it before accepting",
        "accept_prices": "Accept the new prices",
        "prices_accepted": "New prices accepted.",
        # recording
        "op_buy": "🛒 Buy {units} units of {label} for {amount} EUR on {date}",
        "op_sell": "💰 Sell {units} units of {label} for {amount} EUR on {date}",
        "op_transfer_out": "🔁 Transfer out: {units} units of {label} redeemed for {amount} EUR "
                           "on {date}, going to {other}",
        "op_transfer_in": "🔁 Transfer in: {units} units of {label} received from {other} on "
                          "{date}",
        "op_split": "✂️ Split of {label} on {date}: {units} new units for each old one",
        "pv_price": "Price per unit: {price} EUR (last known {last} on {date})",
        "pv_price_new": "Price per unit: {price} EUR",
        "pv_position": "{label}: {before} → {after} units",
        "pv_gain": "Realised gain {gain} EUR; estimated extra tax {tax} EUR",
        "pv_warning": "⚠️ {text}",
        "mcp_question": "{summary}\n\nWrite this to your aquifer data?",
        "confirm": "✅ Record",
        "cancel": "✖️ Cancel",
        "recorded": "✅ Recorded.",
        "cancelled": "Cancelled: nothing written.",
        "expired": "This preview has expired; send the command again.",
        "undo_head": "Remove the last operation?\n{operation}",
        "undo_confirm": "🗑 Remove",
        "removed": "🗑 Removed.",
        "nothing_to_undo": "No operations to remove.",
        "history_empty": "No operations recorded.",
        "history_line": "{date} {kind} {label} {units}{amount}",
        "error": "❌ {detail}",
        # help and usage
        "usage_buy": "Usage: /buy ASSET UNITS EUR [YYYY-MM-DD]",
        "usage_sell": "Usage: /sell ASSET UNITS EUR [YYYY-MM-DD]",
        "usage_transfer": "Usage: /transfer out FROM TO UNITS EUR [YYYY-MM-DD]\n"
                          "       /transfer in TO UNITS [FROM] [YYYY-MM-DD]",
        "bad_number": "{text!r} is not a positive number.",
        "bad_date": "{text!r} is not a date (YYYY-MM-DD).",
        "unknown_command": "Unknown command. /help lists them.",
        "help": "aquifer: where your next contribution goes.\n"
                "/status – weights and whether anything is due\n"
                "/recommend [EUR] – orders for a contribution\n"
                "/fetch – refresh prices\n"
                "/buy ASSET UNITS EUR – record a purchase\n"
                "/sell ASSET UNITS EUR – record a sale\n"
                "/transfer out|in … – record a fund transfer\n"
                "/undo – remove the last operation\n"
                "/history – last operations\n"
                "/tax ASSET UNITS|EUR – tax of a sale, without recording it\n"
                "/withdraw EUR [YEARS] – what to sell to raise cash\n"
                "Assets: {assets}",
        "kind_buy": "buy",
        "kind_sell": "sell",
        "kind_transfer_out": "transfer out",
        "kind_transfer_in": "transfer in",
        "kind_split": "split",
        "chat_id": "Your chat id is {chat_id}. Add it to chat_ids in config.toml.",
        "menu_help": "what each command does",
        "menu_status": "weights and whether anything is due",
        "menu_recommend": "orders for a contribution",
        "menu_fetch": "refresh prices",
        "menu_buy": "record a purchase",
        "menu_sell": "record a sale",
        "menu_transfer": "record a fund transfer",
        "menu_undo": "remove the last operation",
        "menu_history": "last operations",
        "menu_tax": "tax of a sale, without recording it",
        "usage_tax": "Usage: /tax ASSET UNITS, or /tax ASSET 1000 EUR",
        "tax_result": "🧾 Selling {units} of {held} units of {label} at {price} EUR ({date}): "
                      "{proceeds} EUR\nCost of those units, oldest first: {cost} EUR\n"
                      "Gain: {gain} EUR (already realised this year: {prior})\n"
                      "Estimated extra tax: {tax} EUR ({rate} of the sale)",
        # raising cash
        "wd_head": "💶 To have {amount} EUR free of tax · {date}",
        "wd_transfer": "{n}. Transfer {amount} EUR: {source} → {target}",
        "wd_first": "{n}. Transfer {amount} EUR first: {source} → {target}. Wait until the units "
                    "arrive before the next step.",
        "wd_sell": "{n}. Sell {amount} EUR of {label} (~{units} units; gain {gain} EUR)",
        "wd_after": "{n}. Once sold, not before: transfer {amount} EUR, {source} → {target}",
        "wd_tax": "Tax: {tax} EUR on a gain of {gain} EUR.",
        "wd_arrives": "{arrives} EUR reach your account; keep {aside} EUR of them for your tax "
                      "return.",
        "wd_arrives_all": "{arrives} EUR reach your account; nothing left to pay.",
        "wd_refund": "{arrives} EUR reach your account; about {aside} EUR come back with your tax "
                     "return.",
        "wd_compared": "Compared with this:",
        "wd_other": "· {rule}: {tax} EUR of tax now; {cost} EUR worse in the long run",
        "wd_rule_lowest_gain": "only looking at the tax",
        "wd_rule_to_target": "selling what is above target",
        "wd_rule_proportional": "selling a bit of everything",
        "wd_patient": "⏳ If you can wait about two weeks, this is {saving} EUR better in the long "
                      "run (tax now: {tax} EUR):",
        "wd_january": "📆 Selling about {share} of it from 1 January on, instead of this year, "
                      "would save about {saving} EUR of tax.",
        "wd_contribution": "Not invested this month's contribution yet? Keep it and ask for less: "
                           "money not invested pays no tax.",
        "wd_assumes": "Assumes the rest stays invested {years} years. An estimate, not tax "
                      "advice.",
        "usage_withdraw": "Usage: /withdraw EUR [YEARS]",
        "menu_withdraw": "what to sell to raise cash",
        # guided recording
        "flow_executed": "✅ I've executed these",
        "flow_arrived": "📥 A transfer arrived",
        "flow_skip": "⏭ Skip",
        "flow_confirm": "✅ Record all",
        "step_buy": "{n}/{total} · {label}: how many units did you get, and how much did you pay "
                    "in total?\nAdvised: {amount} EUR (~{units} units).\nAnswer \"units EUR\", "
                    "or only the units if you paid {amount} EUR.",
        "step_transfer_out": "{n}/{total} · Transfer {source} → {target} of ~{amount} EUR: how "
                             "many units of {source} were redeemed, and for how much?\nAnswer "
                             "\"units EUR\", or only the units if it was {amount} EUR.",
        "step_transfer_in": "{n}/{total} · Transfer of {amount} EUR from {source} to {target}: "
                            "how many units of {target} arrived?\nAnswer with the units.",
        "answer_buy": "Answer \"units EUR\" (e.g. 5.83 350), or only the units; a date may "
                      "follow.",
        "answer_transfer_out": "Answer \"units EUR\" (e.g. 20 1259.40), or only the units; a "
                               "date may follow.",
        "answer_transfer_in": "Answer with the units received (e.g. 12.6); a date may follow.",
        "summary_head": "To record:",
        "flow_nothing": "Nothing to record.",
        "flow_no_arrivals": "No fund transfer is in transit.",
        "flow_recorded": "✅ Recorded {count} operations.",
        "flow_transit": "When the units reach {target}, press \"📥 A transfer arrived\" "
                        "(it also appears in /status).",
    },
    "es": {
        "status_head": "💼 {value} € · plusvalía latente {gain} ({share})",
        "status_asset": "{mark} {label}: {weight} (objetivo {target})",
        "status_transit": "   incl. {amount} € en tránsito",
        "action_none": "✅ Nada que hacer: todos los activos están dentro de su banda.",
        "action_transfer": "🔁 Toca un traspaso entre fondos: /recomendar 0",
        "nothing_held": "Aún no hay nada en cartera. Registra tus posiciones con /compra, o mira "
                        "las primeras órdenes con /recomendar EUROS.",
        "action_wait": "⏳ Fuera de banda, pero solo el dinero nuevo puede corregirlo: /recomendar",
        "next_contribution": "Próxima aportación: {amount} €.",
        "rec_head": "📅 Aportación de {amount} € · {date}",
        "rec_head_none": "📅 Solo traspasos · {date}",
        "order_contribution": "→ {amount} € a {label} (~{units} participaciones)",
        "order_transfer": "🔁 Traspaso de {amount} €: {source} → {target}",
        "no_orders": "Sin órdenes.",
        "drift": "⚠️ Gran desviación: {label} en {weight} (objetivo {target}). Vender hasta {to} "
                 "costaría unos {tax} € de impuestos; aquifer no vende, el dinero nuevo lo va "
                 "corrigiendo.",
        "unresolved": "Siguen fuera de banda tras las órdenes: {labels}",
        "check_head": "🔎 Revisión · {date}",
        "check_ok": "✅ Nada requiere atención.",
        "plan_changed": "⚠️ plan.toml ha cambiado sin pasar por `aquifer plan apply`. Si lo "
                        "cambiaste tú, ejecuta `aquifer plan accept`; si no, revísalo (la versión "
                        "anterior puede estar en plan.toml.bak).",
        "stale_transfer": "⏳ Traspaso de {amount} € de {source} a {target} pendiente desde "
                          "{date}: regístralo con /traspaso entrada cuando llegue.",
        "prices_summary": "💶 Precios: {updated} actualizados, {unchanged} sin cambios.",
        "price_failed": "❗ Sin precio nuevo para {label}: {detail}",
        "price_kept": "❗ Precio nuevo de {label} retenido: {detail}",
        "stale_price": "❗ El precio de {label} no cambia desde el {date}: comprueba que el activo "
                       "sigue existiendo y su fuente de precios.",
        "price_older": "la fuente tiene el {new}, anterior al guardado del {old}",
        "price_jump": "{price} supone un {change} desde el {date}; compruébalo antes de aceptarlo",
        "accept_prices": "Aceptar los precios nuevos",
        "prices_accepted": "Precios nuevos aceptados.",
        "op_buy": "🛒 Compra de {units} participaciones de {label} por {amount} € el {date}",
        "op_sell": "💰 Venta de {units} participaciones de {label} por {amount} € el {date}",
        "op_transfer_out": "🔁 Salida de traspaso: {units} participaciones de {label} "
                           "reembolsadas por {amount} € el {date}, hacia {other}",
        "op_transfer_in": "🔁 Entrada de traspaso: {units} participaciones de {label} recibidas "
                          "de {other} el {date}",
        "op_split": "✂️ Split de {label} el {date}: {units} participaciones nuevas por cada "
                    "antigua",
        "pv_price": "Precio por participación: {price} € (último conocido {last} el {date})",
        "pv_price_new": "Precio por participación: {price} €",
        "pv_position": "{label}: {before} → {after} participaciones",
        "pv_gain": "Plusvalía realizada {gain} €; impuesto adicional estimado {tax} €",
        "pv_warning": "⚠️ {text}",
        "mcp_question": "{summary}\n\n¿Guardar esto en tus datos de aquifer?",
        "confirm": "✅ Registrar",
        "cancel": "✖️ Cancelar",
        "recorded": "✅ Registrado.",
        "cancelled": "Cancelado: no se ha escrito nada.",
        "expired": "Esta vista previa ha caducado; envía el comando otra vez.",
        "undo_head": "¿Eliminar la última operación?\n{operation}",
        "undo_confirm": "🗑 Eliminar",
        "removed": "🗑 Eliminada.",
        "nothing_to_undo": "No hay operaciones que eliminar.",
        "history_empty": "No hay operaciones registradas.",
        "history_line": "{date} {kind} {label} {units}{amount}",
        "error": "❌ {detail}",
        "usage_buy": "Uso: /compra ACTIVO PARTICIPACIONES EUROS [AAAA-MM-DD]",
        "usage_sell": "Uso: /venta ACTIVO PARTICIPACIONES EUROS [AAAA-MM-DD]",
        "usage_transfer": "Uso: /traspaso salida DESDE HACIA PARTICIPACIONES EUROS [AAAA-MM-DD]\n"
                          "     /traspaso entrada HACIA PARTICIPACIONES [DESDE] [AAAA-MM-DD]",
        "bad_number": "{text!r} no es un número positivo.",
        "bad_date": "{text!r} no es una fecha (AAAA-MM-DD).",
        "unknown_command": "Comando desconocido. /ayuda los muestra.",
        "help": "aquifer: dónde va tu próxima aportación.\n"
                "/estado – pesos y si toca hacer algo\n"
                "/recomendar [EUROS] – órdenes para una aportación\n"
                "/precios – actualiza los precios\n"
                "/compra ACTIVO PARTICIPACIONES EUROS – registra una compra\n"
                "/venta ACTIVO PARTICIPACIONES EUROS – registra una venta\n"
                "/traspaso salida|entrada … – registra un traspaso\n"
                "/deshacer – elimina la última operación\n"
                "/historial – últimas operaciones\n"
                "/impuestos ACTIVO PARTICIPACIONES|EUROS – impuestos de una venta\n"
                "/retirar EUROS [AÑOS] – qué vender para sacar dinero\n"
                "Activos: {assets}",
        "kind_buy": "compra",
        "kind_sell": "venta",
        "kind_transfer_out": "salida traspaso",
        "kind_transfer_in": "entrada traspaso",
        "kind_split": "split",
        "chat_id": "Tu chat id es {chat_id}. Añádelo a chat_ids en config.toml.",
        "menu_help": "qué hace cada comando",
        "menu_status": "pesos y si toca hacer algo",
        "menu_recommend": "órdenes para una aportación",
        "menu_fetch": "actualiza los precios",
        "menu_buy": "registra una compra",
        "menu_sell": "registra una venta",
        "menu_transfer": "registra un traspaso entre fondos",
        "menu_undo": "elimina la última operación",
        "menu_history": "últimas operaciones",
        "menu_tax": "impuestos de una venta, sin registrarla",
        "usage_tax": "Uso: /impuestos ACTIVO PARTICIPACIONES, o /impuestos ACTIVO 1000 €",
        "tax_result": "🧾 Vender {units} de {held} participaciones de {label} a {price} € "
                      "({date}): {proceeds} €\nCoste de esas participaciones, las más antiguas "
                      "primero: {cost} €\nPlusvalía: {gain} € (ya realizada este año: {prior})\n"
                      "Impuesto adicional estimado: {tax} € ({rate} de la venta)",
        "wd_head": "💶 Para tener {amount} € libres de impuestos · {date}",
        "wd_transfer": "{n}. Traspasa {amount} €: {source} → {target}",
        "wd_first": "{n}. Antes, traspasa {amount} €: {source} → {target}. Espera a que lleguen "
                    "las participaciones para seguir.",
        "wd_sell": "{n}. Vende {amount} € de {label} (~{units} participaciones; ganancia {gain} €)",
        "wd_after": "{n}. Cuando se haya vendido, no antes: traspasa {amount} €, {source} → "
                    "{target}",
        "wd_tax": "Impuestos: {tax} € por una ganancia de {gain} €.",
        "wd_arrives": "Llegan a tu cuenta {arrives} €; guarda {aside} € para la declaración de la "
                      "renta.",
        "wd_arrives_all": "Llegan a tu cuenta {arrives} €; no queda nada por pagar.",
        "wd_refund": "Llegan a tu cuenta {arrives} €; unos {aside} € te vuelven con la "
                     "declaración de la renta.",
        "wd_compared": "Comparado con esto:",
        "wd_other": "· {rule}: {tax} € de impuestos ahora; {cost} € peor a largo plazo",
        "wd_rule_lowest_gain": "mirar solo los impuestos",
        "wd_rule_to_target": "vender lo que sobra",
        "wd_rule_proportional": "vender un poco de todo",
        "wd_patient": "⏳ Si puedes esperar unas dos semanas, esto es {saving} € mejor a largo "
                      "plazo (impuestos ahora: {tax} €):",
        "wd_january": "📆 Vender en torno al {share} a partir del 1 de enero, en vez de este año, "
                      "ahorraría unos {saving} € de impuestos.",
        "wd_contribution": "¿Aún no has invertido la aportación de este mes? Guárdala y pide "
                           "menos: el dinero sin invertir no paga impuestos.",
        "wd_assumes": "Supone que el resto sigue invertido {years} años. Es una estimación, no "
                      "asesoramiento fiscal.",
        "usage_withdraw": "Uso: /retirar EUROS [AÑOS]",
        "menu_withdraw": "qué vender para sacar dinero",
        "flow_executed": "✅ Ya lo he ejecutado",
        "flow_arrived": "📥 Ha llegado un traspaso",
        "flow_skip": "⏭ Omitir",
        "flow_confirm": "✅ Registrar todo",
        "step_buy": "{n}/{total} · {label}: ¿cuántas participaciones recibiste y cuánto pagaste "
                    "en total?\nRecomendado: {amount} € (~{units} participaciones).\nResponde "
                    "«participaciones euros», o solo las participaciones si pagaste {amount} €.",
        "step_transfer_out": "{n}/{total} · Traspaso {source} → {target} de ~{amount} €: "
                             "¿cuántas participaciones de {source} se reembolsaron y por "
                             "cuánto?\nResponde «participaciones euros», o solo las "
                             "participaciones si fueron {amount} €.",
        "step_transfer_in": "{n}/{total} · Traspaso de {amount} € de {source} a {target}: "
                            "¿cuántas participaciones de {target} han llegado?\nResponde con "
                            "las participaciones.",
        "answer_buy": "Responde «participaciones euros» (p. ej. 5,83 350), o solo las "
                      "participaciones; puedes añadir una fecha.",
        "answer_transfer_out": "Responde «participaciones euros» (p. ej. 20 1259,40), o solo "
                               "las participaciones; puedes añadir una fecha.",
        "answer_transfer_in": "Responde con las participaciones recibidas (p. ej. 12,6); puedes "
                              "añadir una fecha.",
        "summary_head": "Para registrar:",
        "flow_nothing": "Nada que registrar.",
        "flow_no_arrivals": "No hay ningún traspaso en tránsito.",
        "flow_recorded": "✅ Registradas {count} operaciones.",
        "flow_transit": "Cuando las participaciones lleguen a {target}, pulsa «📥 Ha llegado un "
                        "traspaso» (también aparece en /estado).",
    },
}


#: Spanish for every message of the core, with the fields of :data:`aquifer.notices.NOTICES`.
NOTICES_ES: Final[dict[str, str]] = {
    "in_transit": "{amount:,.2f} € en tránsito de {source} a {target} desde el {date}; cuentan "
                  "en {target}",
    "transfer_pending": "el traspaso de {source} a {target} del {date} sigue pendiente después "
                        "de {days} días: registra la entrada si ya ha llegado",
    "price_old": "el precio de {isin} es del {date}, {days} días antes del {as_of}",
    "nothing_held": "aún no hay nada en cartera: registra las posiciones con una compra, o pide "
                    "una recomendación con un importe para ver las primeras órdenes",
    "held_not_in_plan": "tienes {isin} ({units:g} participaciones), pero no está en el plan",
    "target_not_in_plan": "traspaso de {source} a {target}: {target} no está en el plan",
    "held_without_price": "tienes {isin}, pero no hay ningún precio del {date} o anterior",
    "etf_transfer": "{kind} del {date} entre {isin} y {other}: un ETF no se puede traspasar sin "
                    "tributar (art. 94.1.a LIRPF); registra una venta y una compra",
    "group_transfer": "{kind} del {date} entre {isin} y {other}: el plan los pone en grupos de "
                      "traspaso distintos («{group}» y «{other_group}»)",
    "not_settled": "el traspaso de {amount:,.2f} € desde {source} aún no se puede ordenar "
                   "entero: allí solo hay {settled:,.2f} €, el resto sigue en tránsito",
    "loss_deferred": "{isin} se vendió con pérdidas el {date}: comprarlo antes de {months} meses "
                     "aplaza esa pérdida (art. 33.5 LIRPF)",
    "price_gap": "{price:,.4f} € por participación es un {gap:+.1%} respecto al último precio "
                 "conocido, {last:,.4f} ({date}): comprueba las participaciones y el importe",
    "units_gap": "{units:,.4f} participaciones recibidas por {amount:,.2f} € en tránsito: al "
                 "último precio conocido, {last:,.4f} ({date}), serían unas {expected:,.4f} "
                 "({gap:+.1%}); comprueba las participaciones",
    "repeated": "ya hay una operación idéntica en el registro: ¿es una repetición?",
    "back_dated": "es anterior a la última operación ({date}); el registro se lee por orden de "
                  "fecha",
    "until_transfer_in": "el dinero cuenta como en tránsito hasta que registres la entrada del "
                         "traspaso",
    "split_price": "el último precio conocido, {last:,.4f} del {date}, es anterior al split: "
                   "cuenta como {price:,.4f} por participación hasta que haya uno más nuevo",
    "loss_rule": "una pérdida solo cuenta si no se compran participaciones del mismo activo en "
                 "los dos meses anteriores o posteriores a la venta (un año en fondos no "
                 "cotizados; art. 33.5 LIRPF)",
    "loss_refill": "{isin} se vende con pérdidas: el traspaso que lo rellena, o una aportación, "
                   "puede aplazar esa pérdida, y entonces se pagaría más",
    "unknown_asset": "no hay ningún activo «{ref}» en el plan; usa uno de estos: {names}",
    "not_in_plan": "{isin} no está en el plan",
    "future_date": "la fecha {date} es futura",
    "log_problem": "el registro ya tiene un problema: {detail}",
    "more_than_held": "{kind} de {units:g} participaciones de {isin}, pero solo hay {held:g}",
    "no_transfer_out": "la entrada de un traspaso a {target} desde {source} no tiene una salida "
                       "anterior entre esos fondos",
    "split_not_held": "split de {isin} el {date}, pero entonces no había participaciones",
    "none_in_transit": "no hay ningún traspaso a {target} en tránsito",
    "several_in_transit": "hay traspasos a {target} desde {names}: indica cuál",
    "no_known_price": "no se conoce ningún precio de {isin}; actualiza antes los precios",
    "none_held": "no hay participaciones de {isin}",
    "sell_not_positive": "el importe de la venta debe ser positivo",
    "bad_years": "los años deben ser un número, 0 o más",
    "cannot_raise": "no se pueden obtener {amount:,.2f} € después de impuestos: vendiendo todo lo "
                    "que se puede vender quedan {most:,.2f}",
    "sell_too_many": "vender {units:,.6g} participaciones, pero solo hay {held:,.6g}",
    "no_assets": "{file} aún no tiene activos: añade tus fondos y ETF, como en "
                 "examples/plan.toml",
    "no_trading_cost": "en el plan, operar con {assets} no cuesta nada, así que cualquier "
                       "desviación, por pequeña que sea, pediría una operación. Añade un "
                       "pequeño coste fijo a plan.toml: fixed_cost = 2.0 en [policy]",
    "transfer_defers": "un traspaso a otro fondo aplaza este impuesto",
    "sale_price_old": "el precio es del {date}, de hace {days} días",
}


class _Spanish(Formatter):
    """``str.format`` with ``1.234,56``, ``+5,0 %`` and ``31/12/2026``."""

    def format_field(self, value: Any, format_spec: str) -> str:
        if isinstance(value, dt.date):
            return f"{value:%d/%m/%Y}"
        text = str(format(value, format_spec))
        if isinstance(value, (int, float)):
            text = text.translate(str.maketrans(",.", ".,")).replace("%", " %")
        return text


def say(lang: Language, text: str) -> str:
    """A message of the core in ``lang``; a text without a code is returned as it is."""
    if lang == "en" or not isinstance(text, Notice):
        return text
    fields = {k: say(lang, v) if isinstance(v, str) else v for k, v in text.fields.items()}
    if "kind" in fields:
        fields["kind"] = t(lang, f"kind_{fields['kind']}")
    return _Spanish().vformat(NOTICES_ES[text.code], (), fields)


def t(lang: Language, key: str, **fields: object) -> str:
    """The message ``key`` in ``lang``, with its fields filled in."""
    return MESSAGES[lang][key].format(**fields)


def number(lang: Language, value: float, decimals: int = 2) -> str:
    """``1,234.56`` in English, ``1.234,56`` in Spanish."""
    text = f"{value:,.{decimals}f}"
    if lang == "es":
        text = text.replace(",", "\0").replace(".", ",").replace("\0", ".")
    return text


def money(lang: Language, value: float, signed: bool = False) -> str:
    text = number(lang, abs(value) if signed else value)
    if signed:
        text = ("+" if value >= 0 else "−") + text
    return text


def pct(lang: Language, value: float, signed: bool = False) -> str:
    text = number(lang, abs(value) * 100 if signed else value * 100, 1) + " %"
    if signed:
        text = ("+" if value >= 0 else "−") + text
    return text if lang == "es" else text.replace(" %", "%")


def units(lang: Language, value: float) -> str:
    """Units with up to 6 significant decimals, trailing zeros removed."""
    text = f"{value:,.6f}".rstrip("0").rstrip(".")
    if lang == "es":
        text = text.replace(",", "\0").replace(".", ",").replace("\0", ".")
    return text
