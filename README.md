# abl-modernizer

Static analysis over legacy **Progress ABL (OpenEdge 4GL)** that produces the
inventory and risk list a conversion decision actually needs.

**31 tests. Standard library only.**

## What it does not do

It does not translate ABL into TypeScript. That is where modernization projects
usually go wrong — a mechanical port reproduces the legacy design in a new
language, and you end up maintaining the same awkward workflow with a larger
test surface.

What it produces instead: what a module touches, what business rules are buried
in it, and which patterns will behave *differently* once the code runs as a web
request rather than a long-lived client session. That is the input to a
conversion decision, and it is otherwise assembled by hand.

```
procedures      3
variables       3
tables touched  customer, item, order-line
business rules  2

BLOCKER (2)
  line   21  implicit-share-lock: read of 'customer' does not specify a lock
  line   27  implicit-share-lock: read of 'item' does not specify a lock

WARNING (1)
  line   27  unfiltered-scan: 'item' is read with no WHERE clause
```

## The findings carry their rationale

A rule with no reasoning attached gets waved through in review. So
`implicit-share-lock` explains itself: ABL defaults to `SHARE-LOCK` and holds it
for the transaction. That is harmless in a long-running client session and a
source of blocking once the same code runs per web request — which is precisely
what a modernization changes. There is a test asserting the explanation is
present.

`unfiltered-scan` is a warning rather than a blocker: a full-table scan that was
fine against a grower's table years ago is a timeout once the table has a decade
more data behind it.

`hardcoded-threshold` is informational. A credit limit compiled into the source
cannot change without a release, and conversion is the moment to lift it into
configuration rather than reproduce it as-is. Literal `0` and `1` are skipped —
they are structural rather than policy, and flagging them buries the real
findings.

## Two things about ABL that break a regex approach

**Block comments nest.** In C, `/* a /* b */` terminates at the first `*/`. In
ABL it does not — the inner `/*` opens another level. Developers rely on this to
comment out a block that already contains comments, so it is common in exactly
the old code a conversion has to read. A lexer that treats `*/` as an
unconditional terminator starts parsing commented-out code as live code, which
is worse than failing outright.

**The period is overloaded.** It terminates a statement *and* separates a
qualified field reference. This produced two real bugs while building:

- `order-line.order-num` was split at the period, so the clause scan thought the
  statement had ended and never saw the `NO-LOCK` that followed. The analyzer
  reported a lock problem on code that was correct. Qualified references are now
  lexed as one token, but only when a letter follows the period — `ASSIGN x = 5.`
  still terminates.
- The hardcoded-threshold regex captured `1.` from `ASSIGN y = 1.`, including the
  terminator, so it no longer matched the `0`/`1` exclusion and flagged ordinary
  code. Fixed by only consuming a period when a digit follows it.

Both were found by tests rather than by reading, and both are in the suite as
regressions.

`END PROCEDURE.` was also being counted as a new procedure declaration, which
doubled the count.

## Running it

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. python -m pytest -q
PYTHONPATH=. python -c "from ablmod.analyzer import analyze, render_report; print(render_report(analyze(open('samples/order_entry.p').read())))"
```

## Scope

A subset of ABL — enough for `DEFINE`, `PROCEDURE`, `FOR EACH`, `FIND`, and
conditional statements, which is where the inventory and the lock risks live. It
is not a compiler and does not try to be; a full ABL grammar is a much larger
project and would not change the output that matters here.

I have not worked with Progress commercially. This was written to read the
language properly rather than to claim familiarity with it.
