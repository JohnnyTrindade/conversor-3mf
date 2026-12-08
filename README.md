# conversor3mf

[![testes](https://github.com/JohnnyTrindade/conversor-3mf/actions/workflows/testes.yml/badge.svg)](https://github.com/JohnnyTrindade/conversor-3mf/actions/workflows/testes.yml)

**Print MakerWorld multicolor models on an Anycubic Kobra X without recoloring anything.**
[Português](README.pt-BR.md) · [Español](README.es.md)

> [!TIP]
> **Nothing to install:** [use it in your browser](https://johnnytrindade.github.io/conversor-3mf/). Your files stay on your computer.
> The web version covers the Kobra X color conversion (page in Portuguese for now); the other
> printers, OrcaSlicer, evaluation and the Claude tools need the Python version below.

> [!WARNING]
> **Other Anycubic printers with ACE are experimental** (Kobra 3, Kobra 3 Max, Kobra S1, S1 Max,
> Kobra 4). Conversion was checked and sliced in Anycubic Slicer Next, but has not been printed on
> them yet. Check the file in the slicer before printing. Only the Kobra X is confirmed with real
> prints. Printed on one of them? Please [tell us in an issue](https://github.com/JohnnyTrindade/conversor-3mf/issues).
>
> **OrcaSlicer support is experimental too** (any printer OrcaSlicer knows: Creality K1/K2,
> Prusa, Bambu Lab, Qidi…). Conversion and slicing were checked with OrcaSlicer 2.5.3 and a
> Creality K2 Plus project, without real prints. Check the file in OrcaSlicer before printing.

Most multicolor 3MF files on MakerWorld are made for Bambu Lab printers. When you open
one in Anycubic Slicer Next, the colors come in the file's filament order, not the order
of the spools in your ACE. After syncing the ACE they end up swapped. Painted models are
the worst case: the per-object color menu only shows one color, so you end up repainting
by hand.

conversor3mf rewrites the project so that **each color of the model goes to the ACE slot
where that spool already is**. It also includes an MCP server, so you can ask Claude to do
it for you.

> Not affiliated with Anycubic or Bambu Lab. All trademarks belong to their owners.
> Respect each model's license: the tool converts files you downloaded for your own use
> and never redistributes anything.

## What it does

- **Remaps colors.** Rewrites per-triangle paint, the filament of each part and
  per-layer filament changes to your ACE slot order. It picks the closest color
  (CIEDE2000) and merges identical colors.
- **Opens as a native Kobra X project.** No "Printer parameter switching" dialog and no
  geometry-only import.
- **Keeps the designer's choices.** Layer height, walls, infill, supports, brim, ironing
  and fuzzy skin carry over. Speeds and temperatures come from the Kobra X system profile.
- **Recenters plates.** Objects on every plate are centered on the 260 mm Kobra X bed.
- **Warns you.** It flags colors with no similar spool, more colors than ACE slots, and
  PLA/PETG mixes.
- **Recolors whole regions ("islands").** Turns all holly leaves green or all stars red,
  including the side walls of raised details, without touching the paint brush.
- **Paints text, logos and marks.** Stamps text (Japanese included), circles, rectangles or
  the dark parts of an image (a logo, for example) right onto the model's surface. Only the
  surface facing the viewer gets painted, with a fine outline.
- **Tunes the purge for each color pair.** The purge table (how much filament is flushed on each
  color change) is recalculated for the spools really in your ACE, and you can calibrate each pair:
  "white came out gray after black" → more purge only for black → white.
- **Checks whether a file will print well.** Flags overhangs that need support, long bridges,
  parts that start in mid-air, little contact with the bed, weak walls, top layers and infill,
  and mixed materials. It draws a colored map of the model and, when the slicer can slice the
  file, adds print time, weight and how much support it generated.
- **Never overwrites anything.** It writes `<name>_KobraX.3mf` next to the original.

## Requirements

- Windows with **Anycubic Slicer Next** installed. It is detected automatically; if not,
  set `CONVERSOR3MF_SLICER` to its folder.
- **Python 3.10+**.
- **Or OrcaSlicer (experimental)** for printers of other brands. Installed or portable; for the
  portable version set `CONVERSOR3MF_ORCA` to its folder.
- An Anycubic **Kobra X** with ACE. **Experimental:** other Anycubic printers with ACE (Kobra 3,
  Kobra 3 Max, Kobra S1, S1 Max, Kobra 4) use the same scheme. Just save the template with your
  printer. On the Kobra S1 and Kobra 3, conversion was checked and sliced in the slicer, but nobody
  has printed yet. The file is named after the printer (`_KobraS1.3mf`, `_Kobra3.3mf`). Check it in
  the slicer before printing and, if you can, report the result in an issue.

**Tested with:** Kobra X firmware 2.0.2.8 and Anycubic Slicer Next 2.0.0.3. If you use other
versions and something behaves differently, please open an issue with your versions.

## Install

```bash
pip install conversor3mf
```

### Use with Claude (MCP)

```bash
claude mcp add conversor3mf --scope user -- conversor3mf-mcp
```

If you use [uv](https://docs.astral.sh/uv/), you can skip the `pip install` step:
`claude mcp add conversor3mf --scope user -- uvx --from conversor3mf conversor3mf-mcp`

**Claude Desktop (chat app):** open Settings → Developer → Edit Config and add the server to
`claude_desktop_config.json`, then restart the app:

```json
{
  "mcpServers": {
    "conversor3mf": { "command": "python", "args": ["-m", "conversor3mf.servidor_mcp"] }
  }
}
```

Then just ask, in any language:

> "Convert C:\Downloads\coaster.3mf for my Kobra X"
>
> "I swapped slot 4 for a yellow PLA"
>
> "In the coaster, make the holly leaves green and the stars red"
>
> "Will C:\Downloads\dragon.3mf print well?"

Claude shows where each color will go before converting. When recoloring, it looks at a
numbered map of the model.

## First-time setup: tell it what is in your ACE

1. In Anycubic Slicer Next, select the Kobra X, sync the ACE and save any project.
2. Run this command, or ask Claude to "set up my ACE from that project":

   ```bash
   conversor3mf ace setup "C:\path\to\saved_project.3mf"
   ```

This saves the printer profile and your slot colors and materials. When you only change a
spool's color, update it like this:

```bash
conversor3mf ace slot 4 --color "#FFD700" --type PLA
```

Or let the slicer tell it: sync the ACE in Anycubic Slicer Next, close the program (it writes
the list when it closes) and run:

```bash
conversor3mf ace read
```

This copies each slot's color and material from the slicer sidebar and shows what changed.

For a material that is not in any slot yet (ABS, TPU…), save a new project with it and run
`ace setup` again.

Your data lives in `%APPDATA%\conversor3mf`. Change it with `CONVERSOR3MF_DADOS`.

## Other printers with OrcaSlicer (experimental)

The same steps work with any printer OrcaSlicer supports:

1. In OrcaSlicer, pick your printer, set the filaments in the order of your spools (CFS, AMS,
   MMU or toolheads) and save any project.
2. Run `conversor3mf ace setup "C:\path\to\saved_project.3mf"`, or ask Claude to use it as the
   template.

The converted file keeps the printer, process and filament profiles of your template and is named
after the printer (`model_CrealityK2Plus.3mf`). `ace read` copies the filaments from the OrcaSlicer
sidebar (close OrcaSlicer first), `purge learn` learns from projects saved by OrcaSlicer, and
`verify` and `evaluate` open the file in OrcaSlicer from the command line. Evaluation also slices
original Bambu Lab files in OrcaSlicer, so you can check a MakerWorld model before converting.

What changes from printer to printer (purge tower, color-change G-code, multi-material unit) comes
from your template, not from the converter. That is why it is experimental: check the file in
OrcaSlicer before printing and, if you print with it, tell us in an issue.

## Step by step: talking to Claude

Write in your own language, the way you'd ask a friend. These are the prompts that work
best, in the order you'll usually need them.

**1. First time: show Claude your ACE**

Sync the ACE in Anycubic Slicer Next, save any project, then:

> "Set up my ACE using the project C:\Users\me\Documents\any_project.3mf"

Claude reads the slots and lists them back. Check that colors and materials match the
spools you actually have loaded.

**2. Whenever you swap a spool**

> "I swapped slot 4 for a yellow PLA"
>
> "What's in my ACE right now?"

Swapped several? Sync the ACE in Anycubic Slicer Next, close the slicer and ask:

> "Update my ACE from the slicer"

Claude copies each slot's color and material from the slicer sidebar and shows what changed.

For a material that isn't in any slot yet (ABS, TPU…), repeat step 1 with a project that
uses it.

**3. Converting a file**

Always give the **full path** of the file, or the folder plus the file name:

> "Convert C:\Downloads\coaster.3mf for my Kobra X"

Claude first shows **which slot each color goes to** and warns about problems. Then:

- If everything looks right: "go ahead".
- If a color has no similar spool, you can swap the spool and tell Claude ("I loaded a
  green PLA in slot 4"), or force a slot: "put the orange (filament 3) in slot 3".
- If the model has more colors than slots, tell it which ones to merge: "use the black slot
  for both the black and the dark gray".

**4. Several files at once**

> "List the 3MF files in C:\Downloads and convert the ones made for Bambu printers"

**5. Recoloring parts of a model ("islands")**

Use the converted file (`..._KobraX.3mf`) and describe **what** and **which color**:

> "In C:\Downloads\coaster_KobraX.3mf, make the holly leaves green and the stars red"

Claude draws a numbered map of every same-color region, picks the numbers and shows a
preview of the result. Tips:

- Describe the part by **shape, position or current color**: "the small white stars", "the
  leaves around the border", "the red dots on the hat".
- For 3D figures, ask for **another view**: "look from the front" (or back, left, right,
  bottom).
- If numbers are crowded, ask it to **zoom**: "zoom into the top-left corner".
- Correct it with the numbers from the map: "not island 42, I meant 32".
- Nothing is overwritten: each repaint creates a new `..._repintado.3mf` file.

**5b. Painting text, logos and marks**

For details the model's paint doesn't have yet, say **what** and **where**:

> "In C:\Downloads\caterpillar_KobraX.3mf, write セキグチ in black on the side, one character per segment"
>
> "Put the logo C:\Pictures\logo.png on both sides of the head"

Claude finds the coordinates on the map, paints, and shows a detailed preview of the paint.
It writes `..._marcas.3mf`. With a 0.4 mm nozzle, text under about 2 mm tall isn't legible.

**6. Checking before you print**

> "Check C:\Downloads\coaster_KobraX.3mf in the slicer"

For projects with more than one plate, also open the file in Anycubic Slicer Next and take
a look (see [Limitations](#limitations)).

**6b. Checking whether it will print well**

> "Evaluate C:\Downloads\dragon.3mf: will it need supports?"

Claude shows a map of the model seen from the front, the right and below:

| Map color | Meaning |
|---|---|
| Green | Touching the bed |
| Red | Overhang that needs support |
| Orange | Borderline overhang: usually prints, with a rougher underside |
| Blue | Short bridge, supported on both sides: prints without support |
| Purple | Long bridge (over 25 mm): may sag in the middle |
| Yellow circle | Part that starts in mid-air, with nothing below it |

It also lists problems and warnings, each with a suggestion: turn on support for that object,
add a brim, raise walls or top layers, keep PLA and PETG apart. Support enabled on a single
object is taken into account. It is an **estimate** based on shape and settings: it knows
nothing about filament moisture, bed leveling or your printer's calibration.

**7. Calibrating the purge (color bleeding or too much waste)**

Each color change flushes some filament. Too little and the old color stains the new one; too much
wastes filament. After a print, tell Claude what you saw:

> "The white came out grayish right after the black"
>
> "Show me how much each color change purges"
>
> "I want to save filament, use the economy purge level"

Claude raises (or lowers) only that pair, by 20% each time, and remembers it for the next
conversions. To apply it to a file you already converted: "apply the new purge to coaster_KobraX.3mf"
(it writes `..._purga.3mf`). Tip: "learn the purge from my projects in C:\Prints" teaches it the
values Anycubic Slicer Next calculated for your colors.

**What Claude can't do:** start a print, change settings inside the slicer, or download
models from MakerWorld. Download the 3MF yourself, then ask.

## Command line

```bash
conversor3mf plan    model.3mf                    # show which slot each color goes to
conversor3mf convert model.3mf --map 1=3          # convert; force filament 1 into slot 3
conversor3mf islands model_KobraX.3mf --view top  # numbered map of color regions
conversor3mf repaint model_KobraX.3mf 32=4,3=3    # recolor islands 32 and 3
conversor3mf verify  model_KobraX.3mf             # reopen in Anycubic Slicer Next and compare
conversor3mf evaluate model_KobraX.3mf            # will it print well? writes model_KobraX_avaliacao.png
```

`evaluate` slices the file in Anycubic Slicer Next (or OrcaSlicer) to get print time, weight and generated
support. With `--no-slice` it only looks at shape and settings, in seconds. `--png` sets where
the map is saved.

Every command and option also works in **Portuguese and Spanish**, so use whichever feels
natural. Help and error messages follow the language you type in, or your system language:

| English | Português | Español |
|---|---|---|
| `inspect` | `inspecionar` | `inspeccionar` |
| `plan` | `planejar` | `planificar` |
| `convert` | `converter` | `convertir` |
| `verify` | `verificar` | `verificar` |
| `islands` | `ilhas` | `islas` |
| `repaint` | `repintar` | `repintar` |
| `evaluate` `--no-slice` | `avaliar` `--sem-fatiar` | `evaluar` `--sin-laminar` |
| `ace show` / `setup` / `slot` / `read` | `ace mostrar` / `definir` / `slot` / `ler` | `ace mostrar` / `configurar` / `ranura` / `leer` |
| `--map` `--output` `--no-verify` | `--mapa` `--saida` `--sem-verificar` | `--mapa` `--salida` `--sin-verificar` |
| `--view top/bottom/front/back/left/right` | `--vista cima/baixo/frente/tras/esquerda/direita` | `--vista arriba/abajo/frente/atras/izquierda/derecha` |
| `--color` `--type` `--name` | `--cor` `--tipo` `--nome` | `--color` `--tipo` `--nombre` |
| `purge show` / `adjust 2 1 more` / `level economy` / `learn` / `apply` | `purga mostrar` / `ajustar 2 1 mais` / `nivel economia` / `aprender` / `aplicar` | `purga mostrar` / `ajustar 2 1 más` / `nivel economía` / `aprender` / `aplicar` |

Force a language with `--language en` (or `pt`, `es`) or the `CONVERSOR3MF_IDIOMA`
variable. Run `conversor3mf --help` for the full list.

## How it works

- **Color format.** A Bambu/Orca 3MF stores filament numbers, not colors. The paint of each
  triangle is a hex-encoded subdivision tree with a filament number on every leaf. The
  converter decodes that tree, swaps the numbers and encodes it back. Every other part of
  the file is left untouched.
- **Printer settings.** They come from a project saved by your own Anycubic Slicer Next,
  so no Anycubic profiles are shipped with this package.
- **Purge.** The Kobra X firmware reads the purge table (`flush_volumes_matrix`) from the G-code
  header and flushes by itself; the real purge is table × `flush_multiplier` (0.7). Each pair uses the
  value Anycubic Slicer Next calculated for it in your saved projects, or the OrcaSlicer formula plus
  the nozzle volume, times your calibration.
- **Evaluation.** The model is cut into layers, like slicing. Each downward face is measured by
  its angle and its distance to the material in the layer below: anything sticking out less than
  1.5 mm (reliefs, lips) prints without support, and a ceiling supported on both sides is a
  bridge. The angle limit is the project's own (`support_threshold_angle`, 30° by default).
  When the slicer slices the file, the G-code shows how much support, overhang wall and gap
  infill it really generated.
- **Islands.** Connected triangles of the same color, after welding duplicate vertices.
  When a triangle has several colors, recoloring only changes the leaves of that island's
  color, including on the island's border.

## Limitations

- **Verification of multi-plate projects.** Anycubic Slicer Next 2.0.0.3 crashes from the
  command line on any project with more than one plate. Those projects are only checked
  internally, so open them in the slicer before slicing.
- **Distance between plates in the slicer.** Multi-plate projects are laid out side by side
  in the slicer, with a gap between plates. The bed itself is 260 × 260 mm; the distance
  from one plate to the next (314.4 mm sideways, 328.8 mm down) was measured from projects
  saved by Anycubic Slicer Next 2.0.0.3 for the Kobra X. On other Anycubic printers
  it is calculated from the bed drawing the slicer uses (1.2 × (drawing size − 2 mm), the same
  formula that gives the Kobra X values), not measured: if parts show up a few millimeters off
  the center of a plate, please tell us. Printers from other brands fall back to 1.2 × the bed
  size, which is what Bambu Studio uses.
- **More colors than slots.** Similar colors get merged. For multi-plate projects you can
  print plate by plate and use `--map`.
- **Evaluation without slicing.** The slicer's command line doesn't slice multi-plate projects,
  files still set up for another printer, or PLA mixed with PETG. In those cases the evaluation
  uses only shape and settings, and says so.
- **OrcaSlicer.** Only the first plate of multi-plate projects is sliced in the evaluation.
  OrcaSlicer refuses a few values from Bambu Lab files (e.g. a negative raft expansion); the
  evaluation clamps them in a temporary copy and lists them. A template saved by Bambu Studio is
  refused: save it in OrcaSlicer.
- **Mesh-only 3MF files.** Files without a slicer project inside have no colors to
  convert.

## Development

```bash
python -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\python -m unittest discover -s tests
```

The tests use synthetic 3MF files built in `tests/fixtures.py` and do not need the slicer.
`ferramentas/testar_na_interface.ps1` opens a file in the slicer GUI, takes a screenshot
and closes it.

The web version lives in `web/`: `src/nucleo.js` is a JavaScript port of the conversion and
`python web/build.py` builds a single `web/dist/index.html`. `tests/test_web.py` runs the same
projects through both versions in Node and fails if the files differ. GitHub Pages publishes it
on every push to `main` that touches `web/`.

## License

MIT
