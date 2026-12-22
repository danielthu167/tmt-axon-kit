---
name: researching-the-web
description: Use whenever a fact has to come from outside this repository — a price, a version pin, an EOL date, a datasheet figure, a library's current API. Owns the five-rung tool ladder (recall → search → fetch → browser → ask), the safety boundary for browsing, the four confidence tiers, and the ledger every lookup must be recorded in before its result may be written anywhere.
user-invocable: false
---

# Researching the Web

Source of truth for every outside lookup AXON makes. Price research, pre-plan research, a
one-off version check — same ladder, same boundary, same ledger. Callers keep only what is
genuinely theirs (a domain vocabulary, an approval table); everything below belongs here.

## 1. The ladder — five rungs, take the highest this host can reach

| Rung | What it is |
| :---: | --- |
| **R0** | `recall` — ask the ledger first. Same topic, still fresh → reuse it and spend no lookup at all |
| **R1** | The host's web search |
| **R2** | Fetch a URL directly |
| **R3** | A browser, when the host can drive one |
| **R4** | Out of reach → print what is still missing plus suggested search terms and ask the user. **Never guess** |

Declare each rung by **host capability, never by host name**. Writing "on Claude, use the
browser" is the overclaim this skill exists to prevent: hosts change, and a rule keyed to a
name is wrong the moment one gains or loses a tool. A host that cannot reach a rung falls to
**R4** and **says so** — honest degrade, not silent substitution.

### 1.1 Escalation signals — climb immediately, do not ask

- a fetch returns 4xx/5xx or times out
- a fetch returns empty, or only a JS shell with no content
- the search snippet does not carry the number or spec actually needed
- the value appears only after the page renders
- **two sources disagree**

### 1.2 Cross-checking — two sources for anything that decides something

A deciding claim — a number, a version pin, a price, an EOL date — needs **≥2 independent
sources**. When two sources disagree, climb to R3 and read it at the source; do **not** pick
whichever one you saw first.

## 2. The boundary — hard rules

These are not preferences and they do not relax for a rung, a caller, or a deadline:

- **public pages only** · **no logging in** · never borrow the user's account or session
- no submitting forms · no adding to a cart · no payment steps · nothing that changes state on
  the site
- open a **separate tab** for the lookup and **close it** as soon as the reading is done
- **a tab the user already has open is off limits** — do not reuse it, do not navigate it, do
  not close it for them
- touching the boundary is **stop and ask**
- data visible only after logging in is **not a public source** → it **lowers** the confidence
  tier, never raises it

## 3. Confidence tiers — one vocabulary

| Tier | Meaning |
| :---: | --- |
| `VERIFIED` | confirmed by running or reading it yourself |
| `CITED` | a public source, carrying a **URL** and the **date read** |
| `INFERRED` | derived from other facts |
| `UNKNOWN` | could not be established |

Price work keeps `A`/`B`/`C`/`D` as a **money-domain alias**, mapped one to one:

| Money alias | Common tier |
| :---: | :---: |
| `A` | `VERIFIED` |
| `B` | `CITED` |
| `C` | `INFERRED` |
| `D` | `UNKNOWN` |

Customers already read the letter tiers on our quotations; renaming them would cost the reader
and buy nothing.

**Invariant across every caller: `INFERRED` and `UNKNOWN` never reach a customer-facing
surface.** They live in the internal column and in the still-to-verify section.

## 4. The R3 gate — probe, ask once, degrade honestly

Three states, not two. The middle one is the one usually missed: the host **has** the
capability but is **not connected** — extension not installed, not enabled, or **the site has
not been granted permission** (Claude in Chrome grants per site, so an installed extension can
still be blocked).

| State | What to do |
| --- | --- |
| Connected | R3 runs normally |
| **Not connected** | **Ask once**, stating what is lost if it stays uninstalled |
| Host has no such capability | Straight to R4, **do not ask** — asking for something the host cannot do is overclaim |

**The ask must name the cost as a number**, never in general terms:

> N lines need a JS-rendered page before the figure exists. The browser is not reachable
> (extension not installed / site not permitted). Connected, I can reach tier `CITED`; not
> connected, those N lines drop to `UNKNOWN` and move into the still-to-verify section.

**A refusal is a downgrade, not a failure.** With R3 off, the lines that needed it fall to
`UNKNOWN`/`INFERRED`, and all of the following are required:

- they appear in the caller's still-to-verify section
- the end-of-run report says it plainly: *"R3 unavailable — extension not connected; N lines at
  tier UNKNOWN"*
- **no filling the cell** with a dash or a general phrase, and **no guessing to cover it**

**Record the miss too.** Log an entry with `--tool ask` and a reason code
(`browser-unreachable:extension-not-installed` or `browser-unreachable:site-not-permitted`).
That is what lets the ledger answer *"how many lookups were lost because it was never
connected"* — an argument from evidence, which a reminder is not.

**A refusal lives for one run and dies with it.** Never write it to `config.json`, never turn it
into a rule, never "don't ask again". Next run, ask again — circumstances change. Within **one
run**, ask **once**: asking thirty times while pricing thirty lines wrecks the rhythm.

This gate is **deliberately not lockable**, against the grain of the approval profile. Anyone
who could lock "never ask about the extension" would kill the gate, and it would die silently.
Leave it un-lockable.

## 5. The ledger — no `RSCH-…`, no write

Every lookup is recorded through the state CLI before its result may be written into any file.
This is the mechanism that keeps the word *always* honest: a rule living only in a SKILL.md
never reaches the agent that needs it, so the enforcement is a code that has to exist.

Record a lookup:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . research log --query "<what was asked>" --topic <slug> --tool search --tier CITED --url <url> --finding "<the answer, short>" --valid-until YYYY-MM-DD
```

Ask the ledger before searching (R0):

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . research recall --topic <slug> --json
```

Review what has been looked up:

```text
<literal-axon-root>/scripts/axon-state.cmd --repo . research list --topic <slug> --limit 20 --json
```

`--url` repeats, once per source — which is how a cross-checked claim records both of them.
`--tool` is one of `search`, `fetch`, `browser`, `recall`, `ask`. `--tier` is one of the four
names in §3. `research log` prints an **`RSCH-YYYYMMDD-NNNN`** code; that code is what
authorizes writing the finding down, and callers cite it next to the claim.

### 5.1 Two destinations, for two different reasons

Research notes are exempt from the `lang.docs` scope: write the entire note — structure and
content — in the language of the search query or the source page it documents, never translated
into a project's configured document language. This preserves technical terms, prices, and quoted
figures exactly as sourced.

**Always written:** the machine-wide ledger at `$AXON_KIT_HOME` (or `~/.axon`)
`/research/history.jsonl` — append-only JSONL, one line per lookup. It sits outside every
repository and is never committed, which is precisely why it can accept **every** lookup,
including ones made from a documents repo that has no `.planning` at all.

**Written when this workspace is an initialized project:** the same entry is mirrored to
`.planning/research/SEARCH-LOG.jsonl`, and — when the entry carries both a topic and a
`--valid-until` — folded into the **existing** `RESEARCH-INDEX.json` that `/axon:plan` already
maintains. **No second index is built.** These files are committed and pushed, so they receive
only entries from real work, not every trial query.

No project → the machine ledger alone, and **that is not an error**. `/axon:explore`,
`/axon:work` and `/axon:quick` running in another repository take this path.

**Reads merge both ledgers.** `recall` and `list` read the machine ledger *and* the project one,
joined on the entry id. The machine ledger is not a superset: `SEARCH-LOG.jsonl` travels through
Git, so a teammate's lookup — or your own from another machine — arrives there and nowhere else.
Reading only the local file would report a miss for a topic the project already answered, which
is the whole reason that file is committed.

Because `SEARCH-LOG.jsonl` is committed and pushed, it is **untrusted input on the read path**:
a corrupt line costs that line, never the run.

**A lookup never re-dates someone else's research document.** When a topic's index row is backed
by a real `<topic>-RESEARCH.md` (`source: plan`), logging a lookup records `lastLookupAt` and
leaves `researchedAt`/`validUntil`/`confidence` alone. Those describe the document, and a price
check did not re-do the research behind it — refreshing them would quietly extend a stale
document's shelf life.

### 5.2 Privacy

The ledger records the query, the URLs, a short finding, the tier, the tool, and the date.
It records **no page content**, **no cookies**, and nothing from behind a login — §2 forbids
going there in the first place.

## 6. Callers

- `agents/agent-researcher.md` — pre-plan research. Uses §3's vocabulary; every `CITED` claim
  carries its `RSCH-…` code.
- `axon:agent-browser` — the execution layer for **R3**. It runs only when the host can drive a
  browser, under §2's boundary and §4's gate.
- `/axon:plan` shares R0 with `research recall`, over the same `RESEARCH-INDEX.json`.
- `/axon:debug`, `/axon:work`, `/axon:explore`, `/axon:verify` route here when they need an
  outside fact. None of them gains a mandatory step from it.

## Red flags

- Searching a topic the ledger already answered this week. R0 exists; use it.
- Writing a web-sourced number into a file with no `RSCH-…` code.
- Asking the user to install a browser extension on a host that cannot drive a browser at all.
- Recording a refusal so it "won't ask again".
- Filling a cell with a dash because the lookup failed — a dash in a scored column reads as
  *does not meet*, which erases the signal to ask.
- Picking the first of two disagreeing sources instead of climbing a rung.
