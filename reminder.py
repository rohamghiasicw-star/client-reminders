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
import json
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


def initials(name):
    """Shorten a client name so it is obvious to Roham and vague to everyone else.

    Two words or more take the initials, so Co Painting becomes CP. A single word
    takes its first two letters, so Picasshome becomes Pi. Enough to know who,
    not enough to be a client list.
    """
    parts = [p for p in name.replace("-", " ").split() if p]
    if len(parts) >= 2:
        return "".join(p[0] for p in parts).upper()
    return (parts[0][:2].capitalize() if parts else "??")


def build_public_note(rows, today):
    """The GitHub issue version. Initials and dates only, never names or money.

    This lands in a PUBLIC repo, so it must survive a competitor reading it.
    """
    active = [r for r in rows if (r.get("Status") or "").strip().lower() == "active"]
    due = []
    for r in active:
        pay_day = (r.get("Payment Day") or "").strip()
        if not pay_day.isdigit():
            continue
        d = upcoming_due(int(pay_day), today)
        if (d - today).days == PAYMENT_LEAD_DAYS:
            due.append(f"{initials((r.get('Client') or '').strip())} ({(r.get('Service') or '').strip()}) on {fmt(d)}")
    weekly = today.strftime("%A") == UPDATE_WEEKDAY
    if not due and not weekly:
        return None, None
    bits = []
    if due:
        bits.append(f"{len(due)} payment{'s' if len(due) != 1 else ''} due")
    if weekly:
        bits.append("weekly updates")
    title = f"{fmt(today)}: " + ", ".join(bits)
    body = ["Reminder from the bot. Amounts and full names stay out of this issue,",
            "check the roster for those.", ""]
    if due:
        body.append("Payments:")
        body += [f"- {d}" for d in due]
    if weekly:
        body.append("")
        body.append(f"Weekly update day. {len({(r.get('Client') or '').strip() for r in active})} active clients to send to.")
    return title, "\n".join(body)


def open_github_issue(title, body):
    """Fallback delivery. GitHub pushes new issues to the phone by itself."""
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("No GITHUB_TOKEN / GITHUB_REPOSITORY, skipping the issue fallback.", file=sys.stderr)
        return False
    # An @mention notifies directly, which does not depend on watching the repo.
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER") or repo.split("/")[0]
    body = f"@{owner}\n\n{body}"
    data = json.dumps({"title": title, "body": body, "labels": ["reminder"]}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues", data=data, method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "User-Agent": "client-reminders"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            num = json.loads(resp.read().decode()).get("number")
        print(f"Issue #{num} opened, GitHub will push it to your phone.")
        return True
    except Exception as e:
        print(f"ERROR: could not open the issue: {type(e).__name__}: {e}", file=sys.stderr)
        return False


def main():
    today = datetime.now(TZ).date()
    rows = load_rows()

    # Manual "prove it works" run. Sends on a day that would otherwise be silent.
    if os.environ.get("TEST_MODE", "").lower() == "true":
        print(f"{today}: TEST_MODE, forcing a delivery.")
        if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
            send_telegram(f"\U0001F514 Test from the reminders bot, {fmt(today)}. "
                          f"Delivery works. Next real one is Aug 16, Co Painting.")
            return
        ok = open_github_issue(
            f"Test, {fmt(today)}: delivery check",
            "Test run from the reminders bot. If this reached your phone, the "
            "no-token fallback works.\n\nNext real reminder is Aug 16.\n\n"
            "Close this issue, it is only a delivery check.")
        sys.exit(0 if ok else 1)

    msg = build_message(rows, today)
    if msg is None:
        print(f"{today}: nothing due, no message sent.")
        return
    # Counts only. The digest itself stays out of the public run log.
    print(f"{today}: digest built, {len(msg.splitlines())} lines.")

    # Telegram is the real channel and gets the full digest, since it is private.
    if os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"):
        send_telegram(msg)
        return

    # No token yet, so fall back to a GitHub issue. Obfuscated, because public.
    print("No Telegram creds, falling back to a GitHub issue.", file=sys.stderr)
    title, body = build_public_note(rows, today)
    if title and open_github_issue(title, body):
        return
    sys.exit(1)


if __name__ == "__main__":
    main()
