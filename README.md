# client-reminders

Daily payment and update reminder bot. Runs on GitHub Actions, sends to Telegram.

Public repo on purpose: public repos get unlimited free Actions minutes, private
ones burn a monthly quota.

## No client data lives here

The roster is a CSV of client names, fees and payment methods. It is never
committed. It arrives at runtime in the `CLIENTS_CSV` secret, and `.gitignore`
blocks `clients.csv` so it cannot land here by accident.

Actions logs on a public repo are world readable, so `reminder.py` prints line
counts and status only. The digest itself goes to Telegram and nowhere else.

## Secrets

| Secret | What it is |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | BotFather token for the reminder bot |
| `TELEGRAM_CHAT_ID` | the chat the digest goes to |
| `CLIENTS_CSV` | full contents of `clients.csv` |

## When the roster changes

Edit your local `~/client-reminders/clients.csv`, then push it up:

```bash
gh secret set CLIENTS_CSV --repo rohamghiasicw-star/client-reminders < ~/client-reminders/clients.csv
```

## Rules

- ONE payment heads-up exactly 3 days before each due date.
- ONE weekly update digest on Monday listing every active client.
- Silent otherwise. Most days it sends nothing, and that is it working.

## Manual run

```bash
gh workflow run reminders.yml --repo rohamghiasicw-star/client-reminders
```
