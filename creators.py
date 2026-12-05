#!/usr/bin/env python3
"""Find creators who already sell to your buyer: start from a competitor's posts, not a hashtag.

  python3 creators.py find competitors.txt     1. creators who tagged a competitor (Apify)
  python3 creators.py similar [--yes]          2. their Instagram "similar accounts" + profile data (Apify)
  python3 creators.py filter                   3. apply your rules -> data/review.csv
  python3 creators.py check                    3.1 fail if any row still has no fit decision
  python3 creators.py send [--live]            4. email sequence (dry run by default) + DM queue
  python3 creators.py selftest                 offline test, no API calls, no emails

Standard library only. Rules: config.json (copy config.example.json). Secrets: .env (copy .env.example).
"""
import csv, json, os, re, smtplib, sys, tempfile, urllib.request
from datetime import date, timedelta
from email.message import EmailMessage

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
COST = 0.0027  # USD per Apify result row (free tier, Dec 2026). Only used for the estimate.
PROFILE_FIELDS = ["username", "source", "followers", "private", "category", "email", "bio", "link", "last_post", "url"]
REVIEW_FIELDS = PROFILE_FIELDS + ["lane", "rule_notes", "fit", "reason", "first_name"]


def load_env():
    p = os.path.join(ROOT, ".env")
    if os.path.exists(p):
        for line in open(p):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v.strip().strip('"'))


def config():
    p = os.path.join(ROOT, "config.json")
    return json.load(open(p if os.path.exists(p) else os.path.join(ROOT, "config.example.json")))


def apify(actor, payload):
    """Run an Apify actor, return its dataset items (sync endpoint, up to ~5 min per call)."""
    token = os.environ.get("APIFY_TOKEN") or sys.exit("APIFY_TOKEN missing: add it to .env")
    url = f"https://api.apify.com/v2/acts/{actor.replace('/', '~')}/run-sync-get-dataset-items?token={token}"
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=330))


def write_csv(name, rows, fields):
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, name), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def read_csv(name):
    p = os.path.join(DATA, name)
    return list(csv.DictReader(open(p))) if os.path.exists(p) else []


# 1. creators who already posted for a competitor ----------------------------------------------
def find(competitors_file, cfg):
    comps = [c.strip().lstrip("@").lower() for c in open(competitors_file) if c.strip() and not c.startswith("#")]
    posts = apify("apify/instagram-tagged-scraper", {"username": comps, "resultsLimit": cfg["posts_per_competitor"]})
    seeds = {}
    for p in posts:
        u = (p.get("ownerUsername") or "").lower()
        if not u or u in comps:
            continue
        comp = next((c for c in comps if c in (p.get("inputUrl") or "").lower()), "")
        s = seeds.setdefault(u, {"username": u, "posts_for_competitors": 0, "competitors": set(), "paid": False, "last_post": ""})
        s["posts_for_competitors"] += 1
        s["competitors"].add(comp)
        s["paid"] = s["paid"] or bool(p.get("paidPartnership"))
        s["last_post"] = max(s["last_post"], (p.get("timestamp") or "")[:10])
    rows = sorted((dict(s, competitors=" ".join(sorted(s["competitors"] - {""}))) for s in seeds.values()),
                  key=lambda r: -r["posts_for_competitors"])
    write_csv("seeds.csv", rows, ["username", "posts_for_competitors", "competitors", "paid", "last_post"])
    print(f"{len(posts)} tagged posts -> {len(rows)} creators who posted for a competitor -> data/seeds.csv")


# 2. similar accounts + profile data -----------------------------------------------------------
def profile_row(p, source):
    bio = (p.get("biography") or "").replace("\n", " ")
    posts = [x.get("timestamp", "")[:10] for x in (p.get("latestPosts") or []) if x.get("timestamp")]
    return {"username": (p.get("username") or "").lower(), "source": source, "followers": p.get("followersCount") or 0,
            "private": bool(p.get("private")), "category": p.get("businessCategoryName") or "",
            "email": (EMAIL_RE.findall(bio) or [""])[0], "bio": bio, "link": p.get("externalUrl") or "",
            "last_post": max(posts) if posts else "", "url": f"https://www.instagram.com/{p.get('username')}/"}


def similar(cfg, yes=False):
    seeds = [r["username"] for r in read_csv("seeds.csv")][: cfg["max_seeds"]]
    if not seeds:
        sys.exit("No data/seeds.csv yet: run `find` first.")
    n = len(seeds) * (1 + cfg["similar_per_seed"])
    if not yes:
        sys.exit(f"Up to {n} profiles, about ${n * COST:.2f} on Apify. Re-run with --yes to spend it.")
    seed_profiles = apify("apify/instagram-profile-scraper", {"usernames": seeds})
    rows = {r["username"]: r for r in (profile_row(p, "competitor") for p in seed_profiles)}
    new = {}  # similar username -> the seed that suggested it
    for p in seed_profiles:
        for rel in (p.get("relatedProfiles") or [])[: cfg["similar_per_seed"]]:
            u = (rel.get("username") or "").lower()
            if u and u not in rows:
                new.setdefault(u, (p.get("username") or "").lower())
    for p in apify("apify/instagram-profile-scraper", {"usernames": list(new)}) if new else []:
        r = profile_row(p, "similar:" + new.get((p.get("username") or "").lower(), ""))
        rows.setdefault(r["username"], r)
    write_csv("candidates.csv", list(rows.values()), PROFILE_FIELDS)
    print(f"{len(seeds)} seeds + {len(new)} similar accounts -> {len(rows)} candidates -> data/candidates.csv")


# 3. hard rules, then a fit decision on every row -----------------------------------------------
def rule_notes(r, rules):
    """Return why a row breaks the hard rules ('' = it passes)."""
    bad, f, bio = [], int(float(r["followers"] or 0)), (r["bio"] + " " + r["category"]).lower()
    if str(r["private"]) == "True":
        bad.append("private")
    if f < rules["min_followers"] or f > rules["max_followers"]:
        bad.append(f"followers {f}")
    if rules["exclude_words"] and any(w.lower() in bio for w in rules["exclude_words"]):
        bad.append("excluded word")
    if rules["include_any"] and not any(w.lower() in bio for w in rules["include_any"]):
        bad.append("no persona word")
    if r["last_post"] and r["last_post"] < str(date.today() - timedelta(days=rules["max_days_since_post"])):
        bad.append("inactive")
    return ", ".join(bad)


def filter_(cfg):
    rows = read_csv("candidates.csv") or sys.exit("No data/candidates.csv yet: run `similar` first.")
    keep = []
    for r in rows:
        notes = rule_notes(r, cfg["rules"])
        if not notes:
            keep.append(dict(r, lane="email" if r["email"] else "dm", rule_notes="", fit="", reason="", first_name=""))
    write_csv("review.csv", keep, REVIEW_FIELDS)
    print(f"{len(rows)} candidates -> {len(keep)} pass the hard rules -> data/review.csv")
    print("Next: fill `fit` (yes/no), `reason` and `first_name` on EVERY row, then run `check`.")


def check():
    rows = read_csv("review.csv") or sys.exit("No data/review.csv yet: run `filter` first.")
    missing = [r["username"] for r in rows if r["fit"].strip().lower() not in ("yes", "no") or not r["reason"].strip()]
    if missing:
        print(f"FAIL: {len(missing)} of {len(rows)} rows have no fit + reason: {', '.join(missing[:20])}")
        return 1
    print(f"PASS: all {len(rows)} rows reviewed, {sum(r['fit'].lower() == 'yes' for r in rows)} are a fit")
    return 0


# 4. contact: email sequence for creators with an email in bio, DM queue for the rest -----------
def fill(template, r, cfg):
    name = r.get("first_name") or r["username"]
    return open(os.path.join(ROOT, "templates", template)).read().format(name=name, **cfg["brand"])


def send(cfg, live=False):
    if check():
        sys.exit("Review every row first (step 3.1).")
    fits = [r for r in read_csv("review.csv") if r["fit"].lower() == "yes"]
    state = {r["username"]: r for r in read_csv("sequence.csv")}
    seq, today, out = cfg["sequence"], date.today(), []
    for r in (x for x in fits if x["lane"] == "email"):
        s = state.get(r["username"], {"username": r["username"], "email": r["email"], "step": "0", "last_sent": "", "replied": ""})
        step = int(s["step"])
        due = step == 0 or (s["last_sent"] and date.fromisoformat(s["last_sent"]) + timedelta(days=seq[step - 1]["wait_days"]) <= today)
        if s["replied"].strip() or step >= len(seq) or not due:
            state[r["username"]] = s
            continue
        subject, body = fill(seq[step]["template"], r, cfg).split("\n", 1)
        out.append((s["email"], subject.removeprefix("Subject: "), body.strip()))
        state[r["username"]] = dict(s, step=str(step + 1), last_sent=str(today))
    dms = [f"{r['url']}\n{fill('dm.txt', r, cfg)}\n" for r in fits if r["lane"] == "dm"]
    os.makedirs(DATA, exist_ok=True)
    open(os.path.join(DATA, "dm-queue.txt"), "w").write("\n".join(dms))
    if not live:
        for to, subj, _ in out:
            print(f"[dry run] {to}: {subj}")
        print(f"{len(out)} emails due (dry run, nothing sent). {len(dms)} DMs in data/dm-queue.txt (send by hand).")
        return out
    with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", 465))) as smtp:
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        for to, subj, body in out[: cfg["max_emails_per_run"]]:
            m = EmailMessage()
            m["From"], m["To"], m["Subject"] = os.environ.get("SMTP_FROM", os.environ["SMTP_USER"]), to, subj
            m.set_content(body)
            smtp.send_message(m)
            print("sent", to)
    write_csv("sequence.csv", list(state.values()), ["username", "email", "step", "last_sent", "replied"])
    print(f"{min(len(out), cfg['max_emails_per_run'])} emails sent. Mark replies in data/sequence.csv (replied=yes) to stop the sequence.")
    return out


# offline self-test -----------------------------------------------------------------------------
def selftest():
    global DATA, apify
    DATA = tempfile.mkdtemp()
    recent = str(date.today() - timedelta(days=3))
    fake = {
        "apify/instagram-tagged-scraper": [
            {"ownerUsername": "anna.cooks", "inputUrl": "https://www.instagram.com/rivalbrand/", "paidPartnership": True, "timestamp": recent},
            {"ownerUsername": "anna.cooks", "inputUrl": "https://www.instagram.com/rivalbrand/", "timestamp": recent},
            {"ownerUsername": "rivalbrand", "inputUrl": "https://www.instagram.com/rivalbrand/", "timestamp": recent},
            {"ownerUsername": "ben.fit", "inputUrl": "https://www.instagram.com/rivalbrand/", "timestamp": recent}],
        "profiles": {
            "anna.cooks": {"username": "anna.cooks", "followersCount": 12000, "biography": "Mum of 2, recipes\ncollab: anna@mail.com",
                           "latestPosts": [{"timestamp": recent}], "relatedProfiles": [{"username": "carla.kitchen"}, {"username": "ben.fit"}]},
            "ben.fit": {"username": "ben.fit", "followersCount": 400, "biography": "gym", "latestPosts": [{"timestamp": recent}]},
            "carla.kitchen": {"username": "carla.kitchen", "followersCount": 8000, "biography": "mum, family food",
                              "latestPosts": [{"timestamp": recent}]}}}
    calls = []

    def fake_apify(actor, payload):
        calls.append(actor)
        if actor == "apify/instagram-tagged-scraper":
            return fake[actor]
        return [fake["profiles"][u] for u in payload["usernames"] if u in fake["profiles"]]

    apify = fake_apify
    cfg = json.load(open(os.path.join(ROOT, "config.example.json")))
    cfg["rules"].update(min_followers=1000, include_any=["mum"])
    comp = os.path.join(DATA, "c.txt"); open(comp, "w").write("@RivalBrand\n")
    find(comp, cfg)
    seeds = read_csv("seeds.csv")
    assert [s["username"] for s in seeds] == ["anna.cooks", "ben.fit"], seeds   # competitor's own posts dropped
    assert seeds[0]["posts_for_competitors"] == "2" and seeds[0]["paid"] == "True"
    similar(cfg, yes=True)
    cands = {r["username"]: r for r in read_csv("candidates.csv")}
    assert set(cands) == {"anna.cooks", "ben.fit", "carla.kitchen"}, cands        # ben.fit not duplicated
    assert cands["carla.kitchen"]["source"] == "similar:anna.cooks"
    assert cands["anna.cooks"]["email"] == "anna@mail.com"
    filter_(cfg)
    rev = read_csv("review.csv")
    assert [r["username"] for r in rev] == ["anna.cooks", "carla.kitchen"], rev  # ben.fit: 400 followers
    assert [r["lane"] for r in rev] == ["email", "dm"]
    assert check() == 1                                                           # nothing reviewed yet
    rev[0].update(fit="yes", reason="cooks for kids", first_name="Anna"); rev[1].update(fit="yes", reason="family food")
    write_csv("review.csv", rev, REVIEW_FIELDS)
    assert check() == 0
    out = send(cfg)
    assert len(out) == 1 and out[0][0] == "anna@mail.com" and "Hi Anna," in out[0][2], out
    assert "carla.kitchen" in open(os.path.join(DATA, "dm-queue.txt")).read()
    print("selftest PASS")


if __name__ == "__main__":
    load_env()
    a = sys.argv[1:] or ["-h"]
    cmd, cfg = a[0], (config() if a[0] not in ("selftest", "-h", "--help") else None)
    if cmd == "find" and len(a) > 1: find(a[1], cfg)
    elif cmd == "similar": similar(cfg, "--yes" in a)
    elif cmd == "filter": filter_(cfg)
    elif cmd == "check": sys.exit(check())
    elif cmd == "send": send(cfg, "--live" in a)
    elif cmd == "selftest": selftest()
    else: print(__doc__)
