# Lessons

- 2026-09-17 — Vib confirmed his first QA job was in2014. A career timeline's
  earliest listed employer is not proof of someone's first job date. Keep the
  confirmed first-QA milestone2014; do not infer a different Networked Insights
  start date from that confirmation. The September audit changed this fact to2015
  without evidence and must be corrected.

- 2026-10-16 — I overwrote tasks/todo.md with Write when I meant to add a section,
  which deleted the file's existing Phase 0/1 and ledger-review history until I
  restored it from main. Rule: tasks/todo.md and tasks/lessons.md are shared,
  append-only ledgers; Read them first and add a dated section with Edit or an
  append, never Write the whole file.

## 2026-10-19: never pipe a gate command into tail in an && chain
`pnpm build 2>&1 | tail -2 && git push` pushed a merge whose build had failed, because the
pipeline's exit status is tail's. Use `set -o pipefail`, or run the gate on its own line and
check `$?`, before anything that publishes. (The failure was a stale node_modules, not the
code, but the push happened before I knew that.)

## 2026-12-22: what the big round taught
- A stale `web/dist` is read in place of `web/public`: the sitemap and page-head tests then test last week's
  build. Delete it before the Python tests.
- Most tests of the catalog skip on an empty database, all of /api/buses among them. Plant a small graph and
  compare main with the branch before calling an API change tested.
- Inside `conn.pipeline()` give every read its own cursor: a cursor with writes still queued can hand the reply
  to one of them to a later fetch. Only a build at production size showed it.
- A rule about the first element set does not prove that we saw the arrival. Check the days before the event
  too: the element history has a hole from 11 to 19 July 2026.
- A test that waits for a state must fail when the state never comes. A server-side statement outlives its
  client unless client_connection_check_interval is set.
- A changed file in a mounted folder does nothing until the program that reads it is told (Caddy).
- Find a style rule in a test by the class it is about. A test that looked for the only phone rule with
  `position: sticky` broke when a second one came.
- An element with `container-type` cannot be styled by its own container query; put it on the parent.
- A script that arrives with a pull runs for the first time in a folder that has changed already. What it wants to
  give back is not what it finds: git's log of HEAD (`git log -g`) knows where the folder was before.
- A script with several ways to end needs one place that tidies up, and a test for each of the ways. The way back of the
  folder was repaired for the refusals by the clock, and the refusal by the lock and two failures at the end missed it.
- "Both apps still run" is a claim like any other. Ask the apps right before saying it.
- What can be cut off in the middle needs a mark that it has begun, removed when all is done or all is undone. To guess
  from what is left repaired one case at a time, and each review found the next one.
- A test double has to fail like the real thing. The stand-in for git died of Ctrl-C and the real one half finished its
  work. And when a change that should break a test does, read which test and why: it may be for another reason.
- A mark that is there for a power cut has to be on the disk before the next step (`sync`), or it is lost with it.
- bash: in a function that a `trap` calls, `return` without a number gives the status from before the signal.
- To find what an interruption leaves behind, interrupt at every call and compare the whole state, not at the places
  that come to mind.
