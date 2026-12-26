# Check the exported G-code inside a replay

For a bug that shows only in the G-code: moves in the wrong place, a wrong command, a countdown that
stalls. Look first for the number in `plate_slice` or `plate_slice_stats` (`../mcp.md`): that needs no
script.

`script_run` can't reach the sliced toolpaths, but it can export the G-code and read it. It may open files
only in OrcaSlicer's own folders, so export into the data folder. The bot records the replay for its comment, so
the script also closes the "Exported successfully" pop-up, which shows the file's full path:

```python
import os, re
from orca.host import tools

path = os.path.join(tools.call("app_state", {})["config_folder"], "check.gcode")
reply = tools.call("project_export", {"format": "gcode", "path": path, "overwrite": True, "silent": True})
while reply.get("status") == "running":
    reply = tools.call("app_wait", {"for": "job", "job": reply["job"], "timeout_s": 50})

for _ in range(8):  # one click per notification: with several open, a click without "index" is refused
    try:
        tools.call("widget_click", {"target": {"imgui_name": "Close", "index": 0}})
    except Exception:  # none is left on screen; the check goes on
        break

word = re.compile(r"([XYE])(-?\d*\.?\d+)")
x = y = feature = None
z, boxes = 0.0, {}
with open(path, encoding="utf-8", errors="replace") as f:
    for line in f:
        if line.startswith((";Z:", "; Z_HEIGHT:")):          # the second form: Bambu Lab printers
            z = float(line.split(":", 1)[1])
        elif line.startswith((";TYPE:", "; FEATURE:")):
            feature = line.split(":", 1)[1].strip()
        elif line.startswith(("G0 ", "G1 ", "G2 ", "G3 ")):
            v = {k: float(n) for k, n in word.findall(line.split(";")[0])}
            x, y = v.get("X", x), v.get("Y", y)
            if feature and v.get("E", 0) > 0 and ("X" in v or "Y" in v):  # E alone is an unretract
                # Measure here. This keeps the box, in mm, that each feature is printed in.
                lo, hi = boxes.setdefault(feature, ([x, y, z], [x, y, z]))
                lo[:], hi[:] = map(min, lo, (x, y, z)), map(max, hi, (x, y, z))
result = {name: {"min": lo, "max": hi} for name, (lo, hi) in boxes.items()}
```

1. Slice, then run it once with `script_run` to see the numbers.
2. `replay_export` keeps it as one step with its code. Make it the replay's last step and add the `expect`
   for the correct behaviour, for example support that never goes below Y 0:
   `"expect": {"/status": {"eq": "finished"}, "/result/Support/min/1": {"ge": 0}}`.

- Return a few numbers, not lists of moves, in dicts whose keys are strings.
- Only the end of each move is measured. With arc fitting on, sample `G2`/`G3` along the arc (centre =
  start + `I`,`J`): without that, an arc looks like a straight jump. (#7428, #10357, #10633, #14434)
- Compare with a case that is right (another object, layer or setting), so that the limit in `expect` isn't
  a guess. Prove the check as well: it must find the bug in the reporter's own G-code when there is one, or pass
  on the case that is right. (#10852, #12535, #13842, #17979)
- G-code X and Y aren't the scene's coordinates: plate 2 and later are shifted by the plate's stride (1.2 times
  the bed), and Bambu Lab P1S and X1C G-code sits 2 mm lower in Y. (#5621, #7115, #7654, #9663, #12837, #16189)
- A line's underside is `;Z:` minus `;HEIGHT:` (Bambu Lab: `; LAYER_HEIGHT:`), not the layer's bottom: a thick
  bridge is 0.4 mm high in a 0.2 mm layer. (#5917, #16011)
- To find what is printed in mid-air, draw each layer's extrusions on a 0.2 mm grid and look for pieces with
  nothing printed under them in the layer below. (#4355, #10473, #11362, #11607)
- To see a placeholder's value, or where a custom G-code field runs, put it into a comment in that field
  (`; check {layer_z}`), slice, and read it back. (#12815, #12837, #15847)
- What goes to the printer beside the G-code (filament, nozzle and plate data): export `sliced_3mf` into the
  config folder and read its `Metadata/` with `zipfile`; `"format":"3mf"` does the same for a saved project.
  (#11585, #13141, #17064, #17321, #17411)

Worked in #18235, #18262, #18309, #18432, #18491, #18513 and #18525, each failing at this step in the bot's
own check.
