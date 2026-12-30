# Local actions: your own script behind a row

Some updates under Other software can't be installed by Rivet: it can only show them, with Open or a command to
copy. If you have a script that can do one, Rivet can put it behind that row's button. It is optional, and Rivet
comes with no such scripts.

## Set it up

Create `~/.config/rivet/local-actions.json`:

```json
[
  {
    "match": {"entity_id": "update.desk_lamp_firmware"},
    "label": "Update with my script",
    "script": "/home/you/bin/lamp-firmware",
    "before": "Plug the lamp in and leave it switched on.",
    "minutes": 10,
    "says": "Only the maker's tool can install this; your script runs it."
  }
]
```

| key | |
|-----|---|
| `match` | Which row. Its id (`"ha:update.desk_lamp_firmware"`), or an object with `id`, or `entity_id` (Home Assistant), or `source` and `name` together. Everything you give has to match. The ids are in `~/.local/state/rivet/state.json`, under `elsewhere.items`. |
| `script` | Absolute path to an executable file. It must be yours, a regular file (not a link), and not writable by your group or others: `chmod 700` is right. |
| `label` | The button. Default: Update. |
| `before` | Optional. One sentence shown right before the script starts, with Continue and Not now. |
| `minutes` | Optional, default 15, at most 240. After that the script and everything it started is stopped. |
| `says` | Optional. The row's one sentence. |

The button appears with the next check, and only on a row Rivet can't run itself. Rows of other machines and
containers that hold data never get one. If the button does not appear, `~/.local/state/rivet/collect.log` says
what is wrong with the script; a file that is not valid JSON counts as no file.

## What the script gets

It runs as you, never as root, without a shell, arguments or a terminal, in its own folder. Beside the usual
`PATH`, `HOME` and so on it gets:

- `RIVET_ROW_ID`, `RIVET_ROW_NAME`: the row
- `RIVET_FROM`, `RIVET_TO`: the installed version and the one on offer

What it prints is shown under the row while it runs.

## What it answers

| exit code | |
|-----------|---|
| 0 | Done. Rivet then checks the row again itself: if the old version is still there, the row says so. |
| 75 | It needs you. The last line it printed is shown, so make that a plain sentence. |
| anything else | It failed. Its last lines are shown. |

```sh
#!/bin/bash
# lamp-firmware: install the version Rivet found
if ! ping -c1 -W2 desk-lamp.local >/dev/null; then
  echo "The lamp has no power. Plug it in, then try again."
  exit 75
fi
echo "Installing $RIVET_TO"
exec lamp-tool flash --version "$RIVET_TO" desk-lamp.local
```

The row can be ticked for Update now like any other. It then runs last, and asks its `before` when its turn comes;
Not now skips it and leaves it ticked. It is never part of "Update the safe ones".
