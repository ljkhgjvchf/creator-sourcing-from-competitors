---
name: creator-sourcing
description: Find creators who already sell to your buyer by starting from a competitor's posts, not a hashtag. Runs creators.py (Apify) to collect creators who tagged a competitor plus their Instagram "similar accounts", applies hard rules, reviews EVERY row for fit, then queues an email sequence (creators with an email in bio) and short DMs (the rest). Use when the user says "find creators", "influencer list", "creator outreach", "who posted for my competitor", or "build a creator list".
---

# Creator sourcing from competitors

Repo root = the folder holding `creators.py`. Run every command from there.

## 1. Inputs (ask once, then go)
- 3 to 10 competitor Instagram handles → `competitors.txt`, one per line.
- The buyer persona in one line (who buys, what they care about).
- Follower range and words that rule a creator out → `config.json` (copy `config.example.json`).
- Brand name, sender name, offer, product line → `config.json` "brand".

## 2. Find and expand
```
python3 creators.py find competitors.txt
python3 creators.py similar          # prints the Apify cost estimate
python3 creators.py similar --yes    # only after the user OKs the cost
```

## 3. Filter, then review EVERY row
```
python3 creators.py filter
```
Open `data/review.csv`. For **every** row fill:
- `fit`: yes or no, judged against the persona (bio, category, link, recent posts if needed)
- `reason`: one short line
- `first_name`: from the bio or full name; leave blank if unknown

Rules:
- Work in batches of 25 rows. After each batch, count the rows you filled.
- Never skip a row because it "looks similar" to the last one. Claude has skipped rows on long lists before; that is why `check` exists.
- Don't guess the persona: if a rule is unclear, ask the user before reviewing.

```
python3 creators.py check     # must print PASS before step 4
```

## 4. Contact
```
python3 creators.py send          # dry run: shows who gets which email today
python3 creators.py send --live   # only after the user OKs the dry run
```
- Email lane: 3-step sequence from `templates/`, spaced by `wait_days`. When someone replies, set `replied=yes` in `data/sequence.csv` so they get no more emails.
- DM lane: `data/dm-queue.txt`. The user sends these by hand (platform rules ban automated DMs). Keep the first message short, then move the talk to email.

## 5. Report
Give the user: competitors used, seeds found, similar accounts added, rows that passed the rules, fits, email vs DM split, Apify cost. Then ask which creators replied after a week.
