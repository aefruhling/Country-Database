# Country Feature Database

A database that tracks what each country has and is doing — its
**features** — and keeps a dated history of every one of them. So you can
ask both *"what is the situation now?"* and *"how has this changed since
March?"*

It reads from a list of approved sources you control, works out what each
document is about, spots when two sources are reporting the same thing,
and records every conclusion with a citation and a date.

**Nothing about this needs you to be technical.** The two things you will
actually do — adding sources and adding PDF reports — are both edits to
one plain text file, and there is a command that checks your work and
tells you in ordinary words if something is wrong.

---

## The short version

Already set up? Then the four commands worth knowing are:

```bash
python -m scrapers check     # did I edit the source list correctly?
python -m scrapers list      # what are we reading, and when did we last?
python -m scrapers apply     # put my changes into the database
python backfill.py status    # what work is outstanding?
```

To add a website or a PDF report, edit **`scrapers/sources.yaml`**. It has
step-by-step instructions written inside it. Then run
`python -m scrapers check`.

---

## What is in here

```
scrapers/sources.yaml     THE LIST OF SOURCES. This is the file you edit.
sources/uploads/          Drop PDF reports in here.
.env                      Settings and passwords. Never shared.

db/                       The database: tables, history, queries
funnel/                   The two models that work out what things are about
scrapers/                 Reading websites and PDFs
tests/                    Automated checks that all of this still works

model.onnx                The fast reader (90MB, copied by hand)
cross_encoder_model.onnx  The careful checker (91MB, copied by hand)
tokenizer.json            The shared word list both models use
```

---

## How the information is organised

```
Country
  └─ Silo                 a category: military, technology, agriculture
       └─ Sub-silo        naval, air, land
            └─ Feature    the thing we actually track:
                          "submarine fleet tonnage"
                            └─ Entry   one dated observation of it
```

**A feature is a thing we track. An entry is one dated observation of it.**

The rule everything else rests on: **entries are never edited.** New
information means a *new dated entry* that records which earlier one it
replaces. "What is the situation now" is a question we ask — give me the
most recent entry — not a value we keep painting over.

That means:

- The full history comes for free.
- Nobody can accidentally destroy last quarter's figure while correcting
  this quarter's.
- When a source turns out to be wrong, we withdraw the entry rather than
  deleting it. *"We said this in March and took it back in June"* is
  exactly the kind of thing a history is for.

The database itself refuses to change an existing entry, so this holds
even if a piece of code tries.

Two special cases:

- **Facts that belong to nobody.** A step forward in chip manufacturing
  is not Chinese or American, it just happened. Those are recorded once
  with no country attached, and each country's entries *point at* them
  rather than keeping their own copy.
- **Things in two categories at once.** A hypersonic missile story is
  genuinely both military and technology, and gets filed under both
  rather than forced into one.

---

## Setting up a new machine

Five steps. Nothing installs itself.

### 1. Install the two prerequisites

```bash
brew install python@3.11
brew install --cask docker      # then open Docker Desktop once
```

Python 3.11 specifically — some of the code will not run on 3.9, which is
what macOS comes with.

### 2. Set up the project

```bash
cd Country-Database
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

You need to run `source .venv/bin/activate` each time you open a new
terminal window.

### 3. Start the database

```bash
docker run -d --name country_db \
  -p 5433:5432 \
  -e POSTGRES_USER=country_db \
  -e POSTGRES_PASSWORD=local_dev_only \
  -e POSTGRES_DB=country_db \
  -v country_db_data:/var/lib/postgresql/data \
  --restart unless-stopped \
  pgvector/pgvector:pg17
```

Afterwards it starts by itself when Docker starts. To control it by hand:
`docker start country_db` and `docker stop country_db`.

> **Why 5433 and not the usual 5432?** Because the war-timeline project's
> database is already using 5432 on this machine. Ours sits in the slot
> next door so the two never interfere.

### 4. Copy the two model files

`model.onnx` and `cross_encoder_model.onnx` are about 90MB each and are
deliberately **not** shared through version control — a repository is the
wrong place for files that size. Copy both into the project folder from
another machine that has them.

`tokenizer.json` **is** shared, so you do not need to copy that one.

If a model is missing you get a message saying exactly which file, where
it should go, and what stops working without it. Nothing carries on
silently producing nonsense.

### 5. Fill in the settings, then build the database

```bash
cp .env.example .env        # then open .env and read it — it explains itself
python -m db.schema         # create all the tables
python -m db.seed_pilot     # load the starting countries and categories
python backfill.py all      # get the models ready
```

`python -m db.schema` is safe to run again at any time. It only adds what
is missing, which is also how you pick up new tables after an update.

### Check it worked

```bash
python backfill.py status
```

---

## Adding a source

Open **`scrapers/sources.yaml`**. The instructions are at the top of the
file. In short:

```yaml
  - name: CSIS China Power Project
    url: https://chinapower.csis.org/
    countries: [China]        # or the single word:  all
    reliability: 2            # 1 = most trusted ... 5 = least
    needs_javascript: false   # true if the page loads blank
    wait_seconds: 3
    active: true
```

Then:

```bash
python -m scrapers check     # tells you if anything is wrong
python -m scrapers apply     # puts it into the database
```

`check` never changes anything, so run it as often as you like. If
something is wrong it names the line and says what to write instead:

```
  x line 34: "reliability" should be a whole number from 1 to 5,
             but it says "high".
      Use:  1 = official figures, 2 = major institutions,
            3 = solid reporting, 4 = needs corroborating,
            5 = context only
```

### About the reliability number

This is a judgement call and it is meant to be. It is never calculated.
When two sources disagree about the same thing, this is what decides
which one we lead with — so it is worth a moment's thought.

### Sources that will not let us read them automatically

Some organisations block automated reading of their site. That is their
call, and we respect it — we do not disguise ourselves as a browser to get
around it.

**RAND is one of these.** Every page on their site is blocked, not just
some, so pointing at a different section does not help.

Mark such a source like this:

```yaml
  - name: RAND Corporation
    url: https://www.rand.org/research-commentary.html
    countries: [China]
    reliability: 2
    read_by_hand: true      # <- never visited automatically
    active: true
```

We then never visit it, and it never counts as a failing source. Its
reports come in the way anything else does:

1. Open their site in your own browser — ordinary, permitted use.
2. Download the report you want.
3. Drop it into `sources/uploads/`.
4. Add a block under `pdfs:` naming the source it came from:

```yaml
  - file: rand-china-naval-2026.pdf
    name: Chinese Naval Modernisation
    from_source: RAND Corporation      # <- files it under RAND
    countries: [China]
    reliability: 2
    published: 2026-02-11
    active: true
```

`from_source` keeps the report under that source's name and trust rating
instead of inventing a separate one-report source, so ten RAND reports
stay one source rather than becoming ten.

Use the same setting for anything else we may read but not crawl —
subscription newsletters, paywalled journals.

It is also worth asking. Most research organisations have a permissions
contact, and many will grant access for non-commercial research. That is
the only route that ends with us being able to read them automatically.

### Removing a source

Delete its block, or change `active: true` to `active: false`. Then run
`python -m scrapers apply`.

**Nothing is deleted.** We stop reading from that source, and everything
ever saved from it stays exactly where it is — because our entries *cite*
those documents, and deleting the source would leave older entries
pointing at nothing. Removing a source changes what happens from now on,
not what already happened.

---

## Adding a PDF report

1. Put the PDF into **`sources/uploads/`**
2. Add a short block under `pdfs:` in `scrapers/sources.yaml`:

```yaml
  - file: naval-review-2026.pdf     # the file name, exactly
    name: PRC Naval Review 2026
    countries: [China]
    reliability: 2
    published: 2026-03-14           # blank if you do not know
    active: true
```

3. Run:

```bash
python -m scrapers check
python -m scrapers apply
python -m scrapers pdfs      # actually read them
```

From then on the report is treated **exactly** like a website. Same
summarising, same duplicate-checking, same citations. Nothing further
along cares which it came from.

### Two things it will tell you about

**"There is a file here nobody described."** You put a PDF in the folder
but did not add a block for it. We will not guess: without a reliability
number we could not weigh it against other sources, and without a country
we would not know where to file it. The message gives you a block ready
to paste in.

**"This PDF is a scan, we cannot read it."** Some official reports are
photographs of pages rather than text, so there is nothing in the file to
read. We tell you and import **nothing** — a blank document would look
like a real source with nothing in it, and would confuse the
duplicate-checking. Reading scanned pages is something we may add later;
these files are on the list for when we do.

The PDFs themselves stay on your machine and are never shared, because
many reports are not ours to redistribute. The list that *describes* them
is shared with the team.

---

## The two models

Both run **entirely on this machine**. No internet, no API calls, no cost
per use, and nothing we read is sent anywhere.

**The fast reader** turns text into 384 numbers that capture what it is
about, so two documents on the same subject come out looking similar. It
runs on everything, and it is deliberately generous — it would rather put
something forward for a second look than miss it.

**The careful checker** reads two pieces of text *together* and says how
well they go with each other. Far more accurate and far slower, so it only
looks at what the fast reader has already shortlisted.

Here is the pair of them working on the one real report in the database —
a purely naval document:

| Category | Fast reader | Careful checker |
|---|---|---|
| **Naval** | **0.4550** | **0.3025** |
| Land | 0.3120 | 0.0005 |
| Air | 0.3046 | 0.0009 |
| Military | 0.2861 | — |
| Technology | 0.1808 | — |

The fast reader put three categories forward, two of them wrong. The
careful checker separated them by a factor of six hundred. That is the
two-tier design doing precisely what it is for, and it is why there are
two models rather than one.

### The cut-off numbers are not settled yet

The numbers that decide *"is this a good enough match"* are **placeholders**
and are marked as such in `config.py`. They come out of running the pilot,
not out of anyone's judgement. The table above already shows the current
one is too generous — it files a naval report under three categories.

It has been left generous on purpose: an extra category is visible and
easy to correct, while a document wrongly dropped into the `other` pile is
neither.

---

## Every decision records how close it was

Not just *what* was decided but *how close the call was*: what was
compared, what the cut-off was, how far over or under it landed, and
whether that counts as a near-miss.

```
Decided by category_match: measured 0.455, needed 0.3,
so it cleared by 0.1550.
```

Two reasons this matters. Near-misses are what should get a second
opinion, rather than being settled silently by a hair. And when somebody
asks *"why is this filed under technology?"*, there is a real answer on
the record.

Two related habits, both carried over from an earlier project that learned
them the hard way:

- **What the model measured and what a person confirmed are stored
  separately, never added together into one number.** Once merged, nothing
  can ever tell them apart again.
- **"We don't know" is a real answer.** When the checker cannot score
  something it says so, and that goes to a person. It is never quietly
  rounded up to a pass. And "nobody has checked yet" is stored as
  genuinely blank, which is different from "we checked and the answer is
  no". Blank never counts in anyone's favour.

---

## Everyday commands

| What you want | Command |
|---|---|
| Check the source list | `python -m scrapers check` |
| See what we are reading | `python -m scrapers list` |
| Apply source list changes | `python -m scrapers apply` |
| Read waiting PDF reports | `python -m scrapers pdfs` |
| Go and read the websites | `python -m scrapers read` |
| See what work is outstanding | `python backfill.py status` |
| Catch up on outstanding work | `python backfill.py all` |
| See the categories we track | `python -m db.seed_pilot` |
| Check everything still works | `pytest` |

`backfill.py` is safe to run as often as you like — each pass only touches
what still needs doing. Run it after loading anything in bulk, and after
rewording a category description.

---

## If something looks wrong

**"Data is missing that I know we had."** Check which database you are
connected to. It is printed every time anything starts:

```
Using database: local  postgresql://***@localhost:5433/country_db
```

If there is a shared team database configured and it cannot be reached, we
fall back to the one on your computer and say so. Nothing was deleted —
you are most likely looking at the other database.

**"Nothing can be found by searching."** Run `python backfill.py status`.
Documents cannot be found by similarity until they have been read by the
fast reader, so this is the thing to run after loading anything in bulk.

**"I edited the source list and nothing changed."** Two possibilities:
you have not run `python -m scrapers apply` yet, or the check found a
problem and stopped. Run `python -m scrapers check`.

**"A source has stopped working."** `python -m scrapers list` shows a
count of consecutive failures next to each source. One failure is
weather; nine in a row usually means the site changed and nobody noticed.

---

## What is built, and what is not

**Built and tested** (122 automated checks):

- Reading websites: finding the articles on a page, keeping the writing
  and discarding the menus, obeying each site's own rules about what we
  may read and how fast
- Sources that must be read by hand, for sites that block automated
  reading

- The database, its tables, and the rules it enforces itself
- Dated history, withdrawal, and telling a real change from a repeat
- Live citation ranking that reshuffles when a better source appears
- The editable source list, with checks written for a non-technical editor
- PDF intake, including scan detection and undescribed-file reporting
- Both models, and the recording of how close each decision was

**Not built yet:**

- The router that files documents into categories automatically
- Duplicate-and-merge across sources
- The AI summary writer
- Translation for non-English sources
- Working out the real cut-off numbers from the pilot

The last one should come before trusting anything the router says.

---

## For anyone working on the code

Some background worth having:

- **Two earlier projects were harvested for this one** — a war-timeline
  scraper and a skills dashboard. Where their code solved the same kind of
  problem, the mechanism was reused and the judgement calls were left
  behind, since those were tuned to their data. The reasoning is recorded
  in comments at the top of each file that borrowed something.
- **The comments explain *why*, not *what*.** Several of them record a
  measurement — a threshold that was tried and rejected, an ordering that
  turned out to matter by a factor of a hundred. Those are the expensive
  parts to rediscover.
- **Run `pytest` before and after any change.** The tests encode the rules
  that make the database trustworthy — that history cannot be rewritten,
  that removing a source destroys nothing, that a scan imports nothing.
