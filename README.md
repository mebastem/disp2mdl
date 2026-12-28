# disp2mdl

disp2mdl takes the displacements (the terrain) out of a compiled Source map and turns them into GoldSrc models. You can then place those models in a Half-Life or Counter-Strike 1.6 map.

It is made for people who port Source maps to GoldSrc. GoldSrc has no displacements, so terrain usually has to be rebuilt by hand or dropped. Here you open the `.bsp`, check how it will look, and export.

![disp2mdl with de_aztec open. The left half shows the Source map, the right half shows the models it will export.](docs/screenshot.png)

## What it does

- Opens the `.bsp` directly. You don't need to decompile the map or extract any files.
- Paints the textures, the blends between them and the map's own lighting into the model skins.
- Shows the Source terrain and the finished models side by side before you export.
- Closes small cracks between neighbouring displacements.
- Splits the terrain into as many models as GoldSrc's limits require.
- Writes a small `.map` file with every model already in the right position.

## What you need

- Windows
- [Python](https://www.python.org/downloads/) 3.10 or newer. Tick "Add python.exe to PATH" in the installer.
- Edge or Chrome, which is used to show the window
- The Source game the map was made for, installed through Steam. The textures come from there.

## Install

1. Download `disp2mdl-v0.1.2.zip` from the [latest release](../../releases/latest) and unzip it.
2. Open a terminal in that folder and run:

   ```
   python -m pip install -r requirements.txt
   ```

3. Double-click `disp2mdl.bat`. You can also drop a `.bsp` file on it.

Everything runs on your own PC. Nothing is uploaded.

## How to use it

1. Pick a map from the list, or drop a `.bsp` into the window.
2. Look around. Drag to turn, and use W A S D to fly. Press 1, 2 or 3 to switch between the comparison, the Source view and the GoldSrc view.
3. Set the quality on the right. More sharpness means bigger files. If you have a size in mind, type it into "Fit to a size".
4. Click a piece of terrain to change only that piece. You can make it sharper, give it another material or leave it out.
5. Look at the Issues tab. It lists materials that have a problem, such as a missing texture.
6. Press Export and choose a folder.

Your settings are saved for each map, so you can close the window and continue later.

## Using the models in your map

The export folder contains:

| File | What it is |
|---|---|
| `models/<name>/disp00.mdl` and so on | The terrain. Copy the folder into your mod, for example `cstrike/models/`. |
| `<name>_displacements.map` | One entity for each model. Open it next to your map and copy the entities across without moving them. |
| `lprobe.wad` | Only needed with REMEC. Add it to your map's WAD list. |

You choose how the models are placed when you export:

- `env_sprite` works with any compiler.
- `remec_lit_model` is for maps that go through REMEC before CSG. It also adds a light probe under each model.

If you export again, only files that disp2mdl wrote itself are replaced. For any other file it asks first and keeps a copy of the old one.

## Limits

- **The models have no collision.** Players fall through them until you add clip brushes to your map.
- Skins are 8-bit and at most 512 x 512 pixels, so large pieces look softer than they do in Source.
- Bump maps and reflections are not copied.
- It reads BSP versions 19 to 21. That covers most Source games, but only Counter-Strike: Source maps have been tested.
- This is an early version. The exported files pass the checks in `tests`, but they have had very little testing in the game itself. If something looks wrong, please open an issue and name the map.

## For developers

The program is in `disp2mdl/`. `bsp.py` reads the map, `bake.py` paints the skins, `mdl.py` writes the models and `export.py` puts everything in place. The window is a local web page in `disp2mdl/web/`.

The checks in `tests/` run on a real map:

```
python tests/check_models.py path/to/map.bsp
python tests/check_export_files.py path/to/map.bsp
```

`check_with_studiomdl.py` compares the result with Valve's compiler. Set the `STUDIOMDL` environment variable to your `studiomdl.exe` before you run it.

## Authors

Made by [mebastem](https://github.com/mebastem) and Claude (Anthropic).

The window uses the Archivo font, which is under the [SIL Open Font License](disp2mdl/web/fonts/OFL.txt).
