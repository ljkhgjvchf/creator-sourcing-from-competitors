# Creator sourcing from competitors

Don't pay for a creator search tool. Your competitors already found the creators who sell to your buyer.

This repo turns that into a pipeline:

1. **Find** creators who tagged a competitor on Instagram. They already sold to your buyer.
2. **Expand** with Instagram's "similar accounts" for each of them.
3. **Filter** with hard rules (followers, activity, excluded words), then review **every** row for fit.
4. **Contact**: an email sequence for creators with an email in their bio, a short DM for the rest.

I used this method to contact 625 creators. About 1 in 10 replied.

## What you need
- Python 3.9+ (standard library only, nothing to install)
- An [Apify](https://apify.com) account. The 2 scrapers used cost about $0.003 per result on the free tier (Dec 2026). `similar` prints the estimate and waits for `--yes`.
- Optional: Claude Code, to run the review step with the included skill
- Optional: any SMTP mailbox, to send the sequence

## Quick start
```bash
cp .env.example .env                  # add APIFY_TOKEN (and SMTP_* to send)
cp config.example.json config.json    # follower range, words to exclude, your offer
cp competitors.example.txt competitors.txt   # your competitors' handles

python3 creators.py find competitors.txt
python3 creators.py similar --yes
python3 creators.py filter            # -> data/review.csv
# fill fit / reason / first_name on every row (by hand or with the Claude skill)
python3 creators.py check             # fails until every row has a decision
python3 creators.py send              # dry run
python3 creators.py send --live       # sends the emails that are due today
```

Run `python3 creators.py selftest` to test the whole flow offline (no API calls, no emails).

## Files
| File | What it is |
| --- | --- |
| `creators.py` | the pipeline (find, similar, filter, check, send, selftest) |
| `skill/SKILL.md` | Claude Code skill: copy to `~/.claude/skills/creator-sourcing/` |
| `config.example.json` | rules, offer, sequence timing |
| `templates/` | 3 emails + 1 DM. Placeholders: `{name}` `{brand}` `{sender}` `{offer}` `{product}` |
| `data/` | your lists (git-ignored): seeds, candidates, review, sequence, DM queue |

## Why the `check` step exists
On long lists, Claude reviewed some accounts and silently skipped others. `check` refuses to go on until every row has `fit` and `reason`. Set precise rules in `config.json` too: when rules are vague, the model guesses.

## Rules I follow
- **DMs are sent by hand.** Instagram and TikTok ban automated messages. The tool writes the queue; you send it.
- **Email only the address the creator put in their bio for collaborations.** Every email has an opt-out line. Stop at the first "stop" or bounce.
- **EU (GDPR):** public business contact for a business offer can fall under legitimate interest, but check with your own advisor. Keep the list only as long as the campaign runs. Delete the rows of people who said no.
- **TikTok:** step 1 is Instagram only for now. For TikTok, open the competitor's tagged videos by hand and add the creators to `data/seeds.csv`.

## License
MIT
