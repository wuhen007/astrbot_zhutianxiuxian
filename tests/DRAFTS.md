# Parked regression drafts

Files named `draft_test_*.py` are historical assertions that pytest did not
collect because their functions are named `draft_*`, not `test_*`. They are not
part of the full-suite count or CI gate. Review each assertion against the
current core API and gameplay contract before converting it into a real
`test_*` case. Do not infer test coverage from the presence or size of these
files.

The parked modules are:

- `draft_test_faction_residual.py`
- `draft_test_gongfa_consumer_parity.py`
- `draft_test_sect_archive_parity.py`
- `draft_test_sect_pet_parity.py`

Some maintained tests still inspect `main.py` source or extract handlers with
AST. Those are wiring contracts, not full AstrBot or platform-level behavior
tests; their module documentation identifies that distinction.

`legacy_selfcheck.py` is different from the parked drafts: it executes and
passes against the current tree, and its pytest wrapper runs it as a broad
compatibility smoke for modules that do not yet have focused test coverage.
