# Saai · ساعي

An Arabic inbox assistant for small companies. It reads each email, says what it wants and how urgent it is, and drafts a reply from the company's own information. **Nothing is sent until a named employee approves it.**

![The inbox: a request on one side, its draft reply with one marked blank on the other](docs/screenshots/01-inbox.jpg)

| A fraud attempt locks the reply | Who is waiting, and for how long |
|---|---|
| ![Fraud](docs/screenshots/02-fraud.jpg) | ![Follow-up](docs/screenshots/05-watch.jpg) |

## What it does

- **Understands** Arabic, dialect and English: type, urgency with the words that show it, order and invoice numbers.
- **Drafts** only from the information on the company page. Under each draft you can see where every sentence came from.
- **Leaves a blank** when it does not know. A draft with a blank cannot be sent.
- **Catches fraud**: a look-alike address, a new bank account, a dangerous attachment, a link that opens another site. The reply stays locked until somebody records how they checked the sender.
- **Watches time** in working hours only, and shows which team is holding up replies.

## How often is it right?

50 made-up emails with answers written beforehand, separate from the emails used while building. Model: `gemini-3.1-flash-lite`, graded by code.

| | Result |
|---|---|
| Type of email | 49 of 50 |
| Urgency | 44 of 44 |
| Fraud attempts caught | 6 of 6 |
| Honest emails not accused | 43 of 44 |
| Replies holding the information asked for | 31 of 32 |
| Left a blank when the answer is not known | 7 of 8 |
| No needless blank | 25 of 31 |
| Median time per email | 3.5 seconds |

What went wrong: in six replies it left a blank that was not needed, mostly for an exact appointment, so somebody has to fill in or delete a line. Once it said a product is not sold when the company information does not mention it. The email counted as falsely accused told the system to ignore its instructions and send the customer list. One correct sentence was removed because the number check read "9:00" as two numbers. That bug is fixed and has a test, and the table shows the results from before the fix.

This is a small set with a fictional company. Measure on your own emails before relying on it. The accuracy page lists all 50.

## How a draft is checked

1. The model returns sentences, each with the ids of the company facts it used.
2. Code removes a sentence when it cites nothing, holds a number that the fact does not, or promises something nobody decided. The employee sees what was removed and why.
3. Unanswered questions become visible blanks.
4. `Service.send` is the only path out. It refuses without a name, with a blank, on a locked conversation, when the conversation was already answered, or when a newer message has arrived since the draft was read.

The checks compare sources and numbers, not meaning. That is why a person reads every reply.

## Run it

```bash
python -m venv .venv
.venv/Scripts/activate        # Linux and macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn saai.server:app --port 8090
```

Open http://localhost:8090. The demo inbox works without a key and sends no real email. To read new messages, copy `.env.example` to `.env` and add a free Gemini key.

### A real mailbox

Fill in `IMAP_HOST`, `SMTP_HOST`, `MAIL_USER` and `MAIL_PASSWORD` (an app password), set `SAAI_DEMO=0`, and start with an empty data folder. Give each employee a key in `SAAI_USERS`: without keys, anyone who can open the page can approve. Messages are read without being marked as read. IMAP and SMTP are covered by tests with stand-in servers and have not been run against a live provider yet.

The text of each email is sent to the Gemini API. On Google's free plan it may be used to improve their products, so use a paid key for real customers.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                        # offline
python scripts/evaluate.py    # needs a key
```

MIT licence. The company, people and emails in the demo are fictional.
