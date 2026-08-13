#!/usr/bin/env python3
"""Client update + payment reminder bot.

Runs daily (GitHub Actions) but only MESSAGES when there is something to say:
  - UPDATES: one digest on UPDATE_WEEKDAY listing every active client to update.
  - PAYMENTS: a single heads-up exactly PAYMENT_LEAD_DAYS before each due date.

No daily nagging - most days it sends nothing. Standard library only.

PUBLIC REPO. The roster never lives in this repo. It arrives at runtime in the
CLIENTS_CSV secret, and nothing that identifies a client is ever printed to
stdout, because Actions logs on a public repo are world readable.
"""

import calendar
import csv
import io
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Halifax")
CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clients.csv")

UPDATE_WEEKDAY = "Monday"     # the one day a week you send all client updates
PAYMENT_LEAD_DAYS = 3         # heads-up this many days before a payment is due

MONTHS = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def fmt(d: date) -> str:
    return f"{MONTHS[d.month]} {d.day}"


def upcoming_due(day: int, today: date) -> date:
    """Nearest date on/after today whose day-of-month is `day`
    (clamped to month length)."""
    for offset in (0, 1):
        mm = today.month + offset
        yy = today.year + (mm - 1) // 12
        mm = (mm - 1) % 12 + 1
        last = calendar.monthrange(yy, mm)[1]
        cand = date(yy, mm, min(day, last))
        if cand >= today:
            return cand
    return date(today.year, today.month, min(day, 28))


def load_rows():
    """Roster from the CLIENTS_CSV secret when set, else a local clients.csv.

    The env path is what CI uses, so the data never touches the disk or the repo.
    """
    blob = os.environ.get("CLIENTS_CSV")
    if blob:
        rows = [r for r in csv.DictReader(io.StringIO(blob))]
        if not rows:
            print("ERROR: CLIENTS_CSV is set but parsed to zero rows", file=sys.stderr)
            sys.exit(1)
        return rows
    if not os.path.exists(CSV_PATH):
        print("ERROR: no CLIENTS_CSV env var and no local clients.csv", file=sys.stderr)
        sys.exit(1)
    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f)]


def build_message(rows, today):
    active = [r for r in rows if (r.get("Status") or "").strip().lower() == "active"]

    # --- payments: single heads-up PAYMENT_LEAD_DAYS before due ---
    payments = []
    for r in active:
        pay_day = (r.get("Payment Day") or "").strip()
        if not pay_day.isdigit():
            continue
        due = upcoming_due(int(pay_day), today)
        if (due - today).days != PAYMENT_LEAD_DAYS:
            continue
        client = (r.get("Client") or "").strip()
        service = (r.get("Service") or "").strip()
        amount = (r.get("Amount") or "").strip()
        method = (r.get("Payment Method") or "").strip()
        auto = (r.get("Auto-charge") or "").strip().lower() == "yes"
        amt = f"${amount}" if amount else ""
        tail = "expect deposit (auto-charge)" if auto else (f"via {method}" if method else "")
        line = f"{fmt(due)}: {client} ({service}) {amt}"
        if tail:
            line += f" - {tail}"
        payments.append(line.replace("  ", " "))

    # --- updates: one digest on the chosen weekday ---
    update_clients = []
    if today.strftime("%A") == UPDATE_WEEKDAY:
        seen = set()
        for r in active:
            client = (r.get("Client") or "").strip()
            if client and client not in seen:
                seen.add(client)
                update_clients.append(client)

    if not payments and not update_clients:
        return None

    out = [f"\U0001F514 {today.strftime('%a')} {fmt(today)} - Client Reminders"]
    if payments:
        out.append("")
        out.append(f"\U0001F4B8 PAYMENTS - due in {PAYMENT_LEAD_DAYS} days")
        out += [f"- {p}" for p in payments]
    if update_clients:
        out.append("")
        out.append("\U0001F4E3 WEEKLY UPDATES - send to all clients today")
        out += [f"- {c}" for c in update_clients]
    return "\n".join(out)


def send_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("ERROR: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set", file=sys.stderr)
        sys.exit(1)
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as resp:
            # Never print the body. Telegram echoes the message text back.
            status = resp.status
            resp.read()
    except urllib.error.HTTPError as e:
        # 404 here means a bad bot token, 400 means a bad chat id. Say which,
        # without leaking either value.
        print(f"ERROR: Telegram rejected the send, HTTP {e.code}. "
              f"{'Bad bot token.' if e.code == 404 else 'Check TELEGRAM_CHAT_ID.'}",
              file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"ERROR: Telegram send failed: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    if status != 200:
        print(f"ERROR: Telegram returned HTTP {status}", file=sys.stderr)
        sys.exit(1)
    print("Telegram send OK.")


def main():
    today = datetime.now(TZ).date()
    msg = build_message(load_rows(), today)
    if msg is None:
        print(f"{today}: nothing due, no message sent.")
        return
    # Counts only. The digest itself stays out of the public run log.
    print(f"{today}: digest built, {len(msg.splitlines())} lines. Sending.")
    send_telegram(msg)


if __name__ == "__main__":
    main()
