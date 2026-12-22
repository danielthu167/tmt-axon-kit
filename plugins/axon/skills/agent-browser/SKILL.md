---
name: agent-browser
description: Use for browser automation - verify a running dev server visually, navigate pages, fill forms, click, take screenshots/PDFs, extract data, inspect network, or run JS in a page. Also triggers when a dev server starts and you should confirm it works.
user-invocable: false
---

# Agent Browser

Drive a real browser to verify and interact with web UIs. Use this whenever a change is
only truly verified by *seeing it in a browser* — a dev server you just started, a form
flow, a rendered page, a visual regression — rather than by tests alone.

This skill has **two callers**, and they carry different rules:

- **Verification** (below) — driving *our own* running app. Full interaction: click, type,
  submit, evaluate JS.
- **Research** — this skill is the execution layer for rung **R3** of
  `axon:researching-the-web`, reading a public page whose figure only exists after render.
  There the boundary in that skill's §2 governs and is **not** negotiable: public pages
  only, no logging in, no forms, no cart, no payment step, nothing that changes state on
  the site; a separate tab, closed when the reading is done; the user's own tabs untouched.
  Most of the *Capabilities* below are therefore off-limits on that path — you are reading,
  not interacting.

> **Requirement:** this skill needs a host that can drive a browser, declared by
> **capability, not by host name**. Three states, per `axon:researching-the-web` §4:
> connected → run; **not connected** (extension not installed, not enabled, or this site
> not yet permitted) → ask **once**, naming what is lost in numbers; host has no such
> capability at all → do not ask, fall back and say so. Fallback for verification is
> non-browser evidence (curl the endpoint, read server logs, run the test suite); for
> research it is rung R4. Never pretend a browser check ran when it didn't — that violates
> `axon:verification-before-completion`.

## When to use

- A dev server just started (`npm run dev`, `next dev`, etc.) → open it and confirm it
  renders, not just that the process is up.
- Verifying a UI change end-to-end: navigate, interact, assert what's on screen.
- Capturing a screenshot/PDF as evidence for a review or a report.
- Reproducing a UI bug before `:systematic-debugging`.

## Capabilities

- **Navigate:** open a URL, follow links, go back/forward, reload, wait for load/network-idle.
- **Snapshot:** capture the accessibility/DOM snapshot to reason about page structure
  without screenshotting.
- **Interact:** click, type, select, hover, scroll, submit — prefer **semantic locators**
  (role + accessible name, label text, placeholder) over brittle CSS/XPath.
- **Capture:** screenshot (full page or element), PDF, and video of a flow.
- **Inspect:** read network requests/responses, console logs, and page errors.
- **Execute JS:** evaluate expressions in page context to read state or set up fixtures.
- **Frames / tabs / dialogs:** switch frames, manage multiple tabs, accept/dismiss dialogs.

## Workflow

1. **Resolve the target URL.** For a dev server, get the actual bound port from the
   server's startup output — don't assume 3000. Wait until it's reachable before driving.
2. **Navigate** to the page and **snapshot** it first — understand structure before acting.
3. **Interact** using semantic locators; after each meaningful action, snapshot or assert
   the expected result rather than blindly chaining steps.
4. **Capture evidence** (screenshot/PDF) when the result is the deliverable or feeds a
   review/report. Hand large artifacts over as files, not inline.
5. **Report** what you observed against what was expected — concrete, with the URL and the
   element/text you checked. A bare "looks good" is not verification.

## Red flags

- "The process started, so the page works." → Starting ≠ rendering. Open it.
- Brittle selectors (`div > div:nth-child(3)`) when a role/label locator exists.
- Driving the browser to "confirm" a claim you haven't actually loaded.
- Leaving a long-running dev server orphaned — stop what you started when done.

## Integration

- Pairs with `axon:verification-before-completion` — a browser check is one of the
  fresh verification commands you run before claiming a UI change is done.
- Used inside `/axon:verify`, `/axon:do`, and `/axon:debug` when the change is visual/interactive.
- **Rung R3 of `axon:researching-the-web`.** On that path, log the lookup with
  `research log --tool browser` and cite the returned `RSCH-…` code beside the figure; a
  reading that never reached the ledger may not be written down. When the browser turns out
  to be unreachable, log the miss too (`--tool ask` with a
  `browser-unreachable:…` reason) — that is what makes the cost of never connecting it
  countable instead of anecdotal.
