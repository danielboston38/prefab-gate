# prefab-gate

A pre-fabrication gate for KiCad PCBs. It refuses to produce a fab package
from a board that has not passed verification.

It runs `kicad-cli` DRC with zone refill and schematic parity checking,
classifies every finding as blocking or cosmetic, and — only when nothing
blocks — exports gerbers, drill files, CPL and BOM into a manifested package.

## Subcommands

    python3 scripts/prefab_gate.py check <board.kicad_pcb>
    python3 scripts/prefab_gate.py package <board.kicad_pcb> [--out fab]

Installed as a Claude Code plugin, use `${CLAUDE_PLUGIN_ROOT}/scripts/prefab_gate.py`.

`check` runs DRC and parity, prints a verdict, and exits — no package is
written. It still runs with `--refill-zones --save-board`, so it can rewrite
the board's zone fills; it says so when it does.
`package` does the same, and if the verdict passes, exports the fab package
and writes a `manifest.json` inside it recording the board and schematic
hashes, the kicad-cli version, and every finding (including waived cosmetic
ones).

Both accept `--json` to also print the verdict as JSON, and `--strict` to
treat findings that are normally cosmetic more conservatively.

## Schematic parity

`kicad-cli` exits 0 and writes an empty parity result both when the parity
tests ran and found nothing and when they could not run at all, so the report
alone cannot tell those apart. Its stdout can: `Found <n> schematic parity
issues` is printed whenever the tests ran — including for `n = 0` — and is
absent when they did not. The gate requires that line. Parity has to be
affirmed to have run; it is not inferred from the absence of a failure
message, because a diagnostic's wording is not an API and rewording one would
otherwise turn an unchecked board into a clean pass. Anything else is a
`parity_not_run` finding, which **blocks**.

`kicad-cli pcb drc` derives the schematic from the board's basename and has no
flag to override it, so parity can only ever run against `<board>.kicad_sch`
sitting beside the board. A schematic under any other name must be renamed;
the gate says so rather than reporting a parity result against a file
kicad-cli never opened.

- `--schematic PATH` — the schematic the **BOM** is exported from, for a
  project whose schematic is not named after the board. It cannot redirect
  parity. Refused when a conventional sibling exists and differs, which would
  pair a BOM from one design with a parity result from another.
- `--no-parity` — accept a PCB-only check. The finding is still recorded, as
  cosmetic, in both the report and the manifest. `--strict` overrides it.

The manifest records whether parity ran, against which schematic, or why it
did not.

## What was checked is what gets packaged

The board and the schematic are hashed once the DRC is done with them — after
the zone refill, which is the last thing entitled to rewrite the board — and
required to still hash the same before the exports run and again before the
package is published. An edit landing in that window would otherwise produce
a package that looked reproducible while describing a board no check had seen.

The manifest carries `checked_sha256` beside `sha256` for both files. They are
equal in anything published, by construction; recording the pair is what lets
a reader confirm it rather than take it on faith. A mismatch is exit `3` and
nothing is published — the board may well be fine, but the gate can no longer
say so.

The report is required to be complete before it is judged, too. A missing
section is not a section that found nothing, so an absent `violations`,
`unconnected_items` or (when parity was requested) `schematic_parity` is exit
`3`, never a clean verdict.

## Trace ampacity

Two checks that run from the board file directly, because they are precisely what
`kicad-cli` cannot see.

DRC enforces the board-wide `min_track_width`. It does **not** enforce a netclass's
`track_width` — KiCad treats that as a default for newly routed tracks, not a
constraint. So a net assigned to a 0.8 mm power netclass can be routed at 0.2 mm and
DRC passes with zero errors.

**`netclass_width`** *(reported, not blocking)* — a net routed narrower than the
netclass it was assigned to. Non-blocking on purpose: a short neck-down at a pad is
normal and legitimate, and blocking on width alone would fire on nearly every board.

**`fuse_trace_ordering`** *(blocking)* — the invariant that actually matters on a power
input:

> The current that damages the narrowest run on a fused net must **exceed** the current
> at which the fuse is guaranteed to trip.

A fuse protecting a trace that fails before it does is not protecting anything. The
check reads the trip current from the fuse footprint's `Spec` property (e.g.
`IH 2.0 A / IT 3.8 A`) and warns, without blocking, when it cannot find one rather than
guessing.

Length matters as much as width, so runs are measured by walking connectivity, and a
short neck flanked by wider copper is credited with the heat it sheds into that copper
(`HEAL_MM`, calibrated against a distributed electrothermal model). Without that term
the check cannot tell a hairline 9 mm run from the 0.7 mm neck-down at a pad, and flags
both — which is how a gate gets ignored.

Skip both with `--no-ampacity`.

### Why this exists

A shipped board reached its polyfuse through 9.06 mm of 0.2 mm trace. The net had been
left out of the power netclass's name patterns — the patterns were `/5V*`, `GND*` and
`VBUS`, and the net was called `/raw_5v` — so the highest-current net on the board
silently inherited the 0.2 mm default and the router obeyed. DRC, ERC and net-assignment
checking all passed. The trace was damaged at 2.2 A; the fuse was not guaranteed to trip
until 3.8 A.

Run against that board, this check blocks on `/raw_5v` and passes the corrected
revision.

## Connector facing

A right-angle connector can match its datasheet, pass DRC and parity, and still open
toward the wrong side of the board. The board file does not record which edge faces the
case opening, so the gate cannot work this out alone. You state it in
`prefab-gate.json`, beside the board:

```json
{"connector_facing": {"J2": "left", "J3": "left", "USB-C1": "top"}}
```

Edges are `left`, `right`, `top` and `bottom`, as the board appears in the KiCad editor,
looking down on the top side. Bottom-side connectors use the same names.

A connector faces the edge that its courtyard runs out past the furthest. A courtyard
that stops up to 1 mm inside the edge still counts, so a jack mounted flush with a panel
is not reported. The edges come from the bounding box of the `Edge.Cuts` outline, which
is exact for a rectangular board.

**`connector_facing`** *(blocking)*: the connector faces a different edge, or reaches no
edge at all.

**`connector_facing_config`** *(blocking)*: a rule that cannot be checked. The causes
are a reference that is not on the board, an unknown edge name, a footprint with no
courtyard, a board with no outline, or a file that is not valid JSON. A typo in a rule
must not switch the check off without a word.

With no `prefab-gate.json`, or no `connector_facing` section in it, nothing is checked.
Skip the rules with `--no-facing`. The KiCad plugin copies `prefab-gate.json` into its
staged project, so the toolbar button applies the same rules.

### Why this exists

A built board had both RCA jacks facing into the console instead of out through the
case. The footprint matched the Switchcraft drawing, and the barrels did cross a board
edge, but it was the wrong edge.

## Pad direction

A polarised part can be turned 180 degrees, or drawn with a footprint that numbers its
pins the other way, and still pass DRC and parity: every net lands on the pad it should.
It is only wrong when the cable, mating board or case puts its pin 1 on the other side.
Pin 1 on a connector has to be pin 1 on whatever it connects to, and the board file
cannot say where that is. You state it in `prefab-gate.json`, beside the board, by
naming two pads and the way the line from the first to the second must point:

```json
{"pad_direction": {
  "J1": {"from": "1", "to": "2", "toward": "right"},
  "J4": {"from": "1", "to": "10", "toward": "bottom"}
}}
```

Directions are `left`, `right`, `top` and `bottom`, as the board appears in the KiCad
editor, looking down on the top side. That holds for parts on the bottom side too: you
describe them as KiCad draws them, not as you see them when you turn the board over, so a
bottom-side `left` is on your right when you hold the board upside down. Turning on
KiCad's *Flip Board View* does not change the rules. Pads that share a number, such as shield tabs, count as one pad at their centre.
Pick two pads in a straight row or column: the pair must be within about 26 degrees of
an axis to name a direction.

**`pad_direction`** *(blocking)*: the pads point the other way, or along the other
axis. The part is rotated or mirrored, or its footprint numbers the pins differently.

**`pad_direction_config`** *(blocking)*: a rule that cannot be checked. The causes are a
reference that is not on the board, a pad that is not on the footprint, an unknown
direction, a rule without `from`, `to` and `toward`, a pair of pads that is diagonal or
on top of each other, or a file that is not valid JSON.

With no `pad_direction` section, nothing is checked. Skip the rules with
`--no-pad-direction`. The KiCad plugin stages `prefab-gate.json`, so the toolbar button
applies the same rules.

## Pad position

A board that plugs onto another board's header has to put every pad over the pin that
goes into it. Pad direction catches a part turned round, but not one shifted by a pitch,
and a part can sit a pitch off and still pass DRC and parity. The board file cannot say
where the mating header is, so you state it in `prefab-gate.json`: where each pad must
be, and how far off it may be, in millimetres:

```json
{"pad_position": {
  "J1": {"tolerance": 0.1,
         "pads": {"1": [48.26, 31.75], "2": [48.26, 29.21]}}
}}
```

Positions are the board file's own coordinates: what the KiCad editor shows with the
page origin (not a grid or drill origin), x to the right and y down. Bottom-side parts
are described as KiCad draws them, from the top, as for pad direction. Pads that share a
number count as one, at their centre. Pads the rule does not name, such as mounting
holes, are not checked. A script that knows the mating board can write the rule; the
gate only compares.

**`pad_position`** *(blocking)*: one or more pads are further than `tolerance` from
where the rule puts them. The finding names the first few, with how far off each is.
The part is moved, turned or flipped, or its footprint places the pins differently.

**`pad_position_config`** *(blocking)*: a rule that cannot be checked. The causes are a
reference that is not on the board, a pad that is not on the footprint, a rule without
`tolerance` and `pads`, a tolerance that is not a number of 0 or more, a rule with no
pads, a position that is not `[x, y]`, or a file that is not valid JSON.

With no `pad_position` section, nothing is checked. Skip the rules with
`--no-pad-position`. The KiCad plugin stages `prefab-gate.json`, so the toolbar button
applies the same rules.

## Schematic change check

Says what changed electrically in a schematic since a snapshot: parts added,
removed or renamed, value, footprint or symbol changes, and pins that moved to
another net.

    python3 scripts/schematic_change_check.py snapshot <file.kicad_sch> [--store DIR]
    python3 scripts/schematic_change_check.py diff     <file.kicad_sch> [--store DIR]

`snapshot` copies every `.kicad_sch` (and the `.kicad_pro` and
`sym-lib-table`) in the schematic's folder to `--store`, by default
`~/.cache/prefab-gate/snapshots/<folder hash>/`; nothing is written in the
project. `diff` compares file hashes first and runs kicad-cli only when a sheet
changed. It then exports a netlist from the snapshot and from the live files and
compares them by connectivity: a net KiCad named itself (`Net-(R1-Pad2)`) is
matched by its pins, so renaming a part prints one `rename` line, not a change on
every net it touches. A file that changed without an electrical change prints
`file changed, connectivity unchanged`.

`diff` exits `0` for no electrical change, `2` when there is one (each change is
printed), `3` when it could not run (no snapshot, kicad-cli missing or failing).

### The Konnect hook

The plugin's `hooks/hooks.json` runs `scripts/konnect_hook.py` before and after
every `mcp__konnect__*` tool call that names a `.kicad_sch`, including calls that
fail (`PostToolUseFailure`). Each call gets its own snapshot of the whole project
(every sheet, in any subfolder), removed when the call ends. The changes go to
the user and to Claude. It only reports: it never blocks a call and always exits
`0`; if it cannot run, it says so.

### Why this exists

Konnect edits boards through KiCad's IPC API, so those edits show in KiCad's
undo history. KiCad has no IPC API for schematics, so Konnect rewrites the
`.kicad_sch` file with its own code; those edits show nowhere. This check is
that history. Board edits are not covered: they live in the open editor until
it saves. KiCad 11 is expected to add a diff command to kicad-cli; `diff` is the
one place to switch to it.

## Exit codes

- `0` — clean (and, for `package`, packaged)
- `2` — blocked; at least one blocking finding, no files written. This includes
  a board kicad-cli runs but cannot load (a truncated file, items on undefined
  layers): that is a `board_unreadable` finding about the board, not a broken
  install, so it belongs here rather than in `3`.
- `3` — the gate could not run, or could not vouch for what it checked:
  kicad-cli missing, unreachable, failing its own `--help`, or too old; the
  board missing; `--schematic` pointing at nothing; DRC output that is
  unreadable or missing sections; an input that changed after it was verified;
  or a usage error.
  Usage errors take `3` rather than argparse's default `2` so CI can tell a
  mistyped flag from a board that failed verification.

## Installing as a plugin

    /plugin marketplace add danielboston38/linktovideo
    /plugin install prefab-gate@prefab-gate

Plugin metadata lives here in `prefab-gate/.claude-plugin/plugin.json`. The
marketplace manifest is at the **repository root**, in
`.claude-plugin/marketplace.json`, pointing back at this directory with
`"source": "./prefab-gate"` — a marketplace is added by bare repo reference,
so the loader looks only at the root and finds nothing in a subdirectory.

## Installing the KiCad toolbar button

**Version 0.4.0 is for KiCad 11 only. If you are not using KiCad 11, do not
install it. Use 0.3.0 instead.**

Version 0.4.0 uses KiCad's IPC API, because KiCad 11 removes the SWIG bindings
that 0.3.0 and earlier use.

1. Build the package: `python3 kicad/build_pcm.py`
2. In KiCad, turn on the API under Preferences > Plugins, and make sure a
   Python 3.9 or newer interpreter is set there.
3. In the Plugin and Content Manager, choose "Install from File" and pick
   `dist/prefab-gate-0.4.0-pcm.zip`.

KiCad then installs `kicad-python` into an environment of its own for the
plugin, which needs a network connection. The button appears in the PCB editor
when that finishes. The result window uses `tkinter`; if the interpreter has
none, the result goes to KiCad's status bar instead.

## Licence

The plugin is MIT — see `LICENSE` in this directory. The hardware in the rest
of the repository is CERN-OHL-S-2.0 under the root `LICENSE.txt`. Separate
works, separate terms.

## kicad-cli

Requires `kicad-cli` on `PATH`, or point `KICAD_CLI` at its full path, e.g.
on macOS:

    export KICAD_CLI=/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli

DRC runs with `--refill-zones --save-board`, which can rewrite zone fills in
the board file in place; the gate hashes the board before and after and
notes it when this happens.

## Tests

Stdlib `unittest` only — no pytest, no third-party dependencies.

    cd scripts && PYTHONPATH=. python3 -m unittest discover -s ../tests -p 'test_*.py' -v

Everything but `test_kicad_contract.py` drives a test double and runs in well
under a second. That file is the exception: it asserts, against the kicad-cli
actually installed, the handful of claims about KiCad's behaviour that the
doubles encode and that no amount of mocking can check — chiefly that
`Found <n> schematic parity issues` really is printed whenever the parity
tests ran, `n = 0` included, and really is absent when they could not. It adds
about ten seconds, and skips entirely when no kicad-cli is installed.

A failure there does not mean the gate is broken; it means KiCad changed and
the doubles have become fiction. That is the one failure mode a green unit
suite cannot report, which is why it is worth the ten seconds.
