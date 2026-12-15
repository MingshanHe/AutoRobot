<img src="app/build/icon.svg" width="72" alt="">

# AutoRobot

AutoRobot lets an AI model design small robots that you can 3D print. You describe the robot in words. The model designs it, every version goes through the same checks and a simulation, and when all of them pass you get the files for your printer.

    description -> design -> checks and simulation -> print files

The model edits a parametric design with tools, or writes a short modelling script for each printed part. The script runs in Autodesk Fusion or in the built-in geometry kernel. The model submits the design, reads the report and tries again, until every check passes or a limit you set is reached.

[中文说明](README.zh-CN.md)

![A design in AutoRobot](docs/images/design.png)

## Start

### With an installer

The [releases](https://github.com/MingshanHe/AutoRobot/releases) have a setup program for Windows (x64) and a disk image for Macs with Apple silicon and macOS 14 or later. Both bring their own Python, so you need nothing else. Neither is signed with a certificate, so the system warns you at the first start:

- Windows shows "Windows protected your PC". Choose **More info**, then **Run anyway**.
- On a Mac, drag AutoRobot into Applications and open it. macOS refuses. Then open **System Settings > Privacy & Security**, scroll down and choose **Open Anyway**.

On Windows AutoRobot can update itself under **Settings > About**. On a Mac you put a newer disk image over the old one.

### From the source

You need Windows or macOS, [Python 3.12](https://www.python.org) and [Node.js](https://nodejs.org) 22 or later.

On Windows:

```powershell
git clone https://github.com/MingshanHe/AutoRobot
cd AutoRobot
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
.\AutoRobot.cmd
```

On a Mac:

```bash
git clone https://github.com/MingshanHe/AutoRobot
cd AutoRobot
bash scripts/setup.sh
open AutoRobot.command
```

The setup script makes a Python environment in `.venvs/autorobot` in your user folder and installs Electron for the window. Run it again after you pull a newer version. On a Mac without Python 3.12 it uses [uv](https://docs.astral.sh/uv/) to get one, when uv is installed.

The core also works without the window, in a browser or on the command line. On a Mac the Python is `~/.venvs/autorobot/bin/python`.

```powershell
$py = "$HOME\.venvs\autorobot\Scripts\python.exe"
& $py -m autorobot serve
& $py -m autorobot create "a link that one servo swings from side to side"
& $py -m autorobot run swing-link --model scripted
& $py -m autorobot --help
```

`create` goes the whole way in one call: it designs, checks and simulates what you describe, and writes the print files when the design passes. It needs a model with a key, see [Models and keys](#models-and-keys). `run` plays one of the examples in `tasks/`.

Your projects, library, modules and settings are in the folder `.autorobot` in your user folder.

## First steps

You can look around without an account or a key. Choose **Scripted replay** as the model and open the example **Swing link**. This is not AI. It plays back a finished design step by step, so you can see how a run works.

For a design of your own, connect a model under **Settings > AI models** first.

1. Describe the robot and what it must do. Add goals that can be measured, such as a path, a load, a time or a weight.
2. Start. You can watch, write to the model while it works, or do something else. Close the app and the run pauses.
3. When a check fails, the problem is marked on the part. Let the model fix it, or change the size yourself.
4. When everything passes, export the print files with a parts list and assembly notes.

## What is checked and what is not

A separate program checks every version. The model sees the report, but it cannot change the checks.

| Check | What it looks at |
| --- | --- |
| Structure | References, parameters and joint ranges are valid |
| Geometry | Every printed part is one closed solid |
| Assembly | Screw holes line up, closed loops close, nothing overlaps in the start pose |
| Printability | Wall thickness, size, support, fit clearances |
| Simulation | Torque, tracking, collisions over the whole motion, and your goals, with MuJoCo |

A passed check is not proof that the real part works. AutoRobot is tested by its automatic tests and the scripted replay. These things have **not** been tried yet, or only a little:

- Runs with real models. Claude Opus 5.5 has designed one simple robot, a one-servo swing link, in two runs. The adapters for OpenAI, Gemini and other services are only tested against simulated answers.
- The real Autodesk Fusion program. Part scripts have run there for simple parts only. The Fusion module, which builds native features, is only tested against a stand-in and is off at first.
- Real prints. The tolerances in the printer profiles are rules of thumb until you measure your printer.
- Sync with the real GitHub. It is only tested against a stand-in.
- Windows 10. So far AutoRobot was only used on Windows 11.
- The installers. The disk image for a Mac was built on one Mac, and the app in it started and played the scripted example. It was not downloaded and installed the way you would. The setup program for Windows was built by GitHub, where the packaged app started once. Nobody has installed it yet, and the update from inside the app has not been tried.
- macOS beyond a first start. On macOS 26 with Apple silicon the tests pass and the window opens. A run with a real model, Fusion and a slicer have not been tried on a Mac.

Also good to know:

- The mounting dimensions, stiffness and friction of the built-in servos are estimates. **Measure yours before you print**, and correct the entry in the library.
- Part shapes are simple. Features give boxes, plates, cylinders, links and holes. A part script joins, cuts and intersects boxes, bars and cylinders, and adds holes. STEP and STL files cannot be imported.
- Gears and belts can be placed as parts, but they are not simulated.
- There is no check of strength or stress.
- The example "Small robot" (a whole walking robot) is planned and does not run yet.

## Models and keys

Claude, OpenAI and Gemini are built in. Other services work through an OpenAI-compatible address, and local models through Ollama or vLLM. Add your key under **Settings > AI models** and press **Test** to see which models it can use.

Keys are stored in Windows Credential Manager, on a Mac in the login keychain. They are never synced, written to a log or shown again. Environment variables such as `ANTHROPIC_API_KEY` work too.

You pay your provider for what a run uses. You can set limits for money, versions, turns and time. For a model without a price, the app shows "cost unknown" and only the token limit applies.

## Harness: change how it works

Everything around the model is made of modules: the design format and the design tools, what the model reads, when a run goes on or stops, the checks and the simulation, and what you can do after a pass. You can turn each one off, edit it or replace it, also the built-in ones. Your edited copy is saved in `.autorobot/modules` and the original stays, so you can always go back. Runs with changed checks are marked.

A module is a folder with a `module.yaml` and Python files. This one limits the weight of the printed parts:

```yaml
# module.yaml
id: my-weight
version: 1.0.0
api: 1
place: checks
title: My weight limit
needs: [assembly-geometry]
settings:
  max_grams: {type: number, title: Heaviest robot, default: 300, unit: g}
```

```python
# checks.py
from autorobot.sdk import Context, Report, check, msg

@check("my-weight", stage="print", title="My weight limit")
def weight(ctx: Context) -> Report:
    r, limit = Report(), ctx.settings["max_grams"]
    if ctx.total_mass_g > limit:
        r.fail(msg("The robot is too heavy"), measured=ctx.total_mass_g, limit=limit, unit="g")
    return r
```

In the app, **Harness > Add a module** makes such a folder from a template with a test. `python -m autorobot test-module <folder>` runs its tests on the command line.

Modules run with the same rights as the app. Only install modules from people you trust.

## Sync

Sync is optional and has not been tried with the real GitHub yet, so make a backup first. Under **Settings > GitHub**, paste a token and choose a **private** repository of your own. AutoRobot refuses a public one. Settings, library, modules, projects, designs and reports are synced. Keys, meshes and simulation data stay on your computer. The full conversation with the model is only synced if you turn that on.

[Sync, backup and the trash](docs/sync.md) explains how to make the token, what is uploaded, and what happens when two computers changed the same thing.

## Privacy

- There is no AutoRobot server, no account and no usage statistics.
- A run sends your description, goals, files you attach, the draft, the reports and your messages to the model provider you chose. Keys, folder names and other projects are not sent.
- An error report is a file that you export and send yourself.

## The source

Run the tests with `& $py -m pytest -q`.

| Folder | Contents |
| --- | --- |
| `autorobot/` | The core: runs, checks, geometry, design tools, simulation, model adapters, sync |
| `app/` | The window (Electron) and the page |
| `modules/` | The built-in modules |
| `library/`, `printers/`, `tasks/` | Parts, printer profiles and examples |
| `scripts/` | Setup, the build of the installers, and small tools for people who change the source |

A report on the framework, with the examples as videos, is in [docs/report.html](docs/report.html). Download it and open it in a browser. See [CONTRIBUTING.md](CONTRIBUTING.md) if you want to change something.

## License

[Apache-2.0](LICENSE). AutoRobot uses software and fonts by other people, see [NOTICE](NOTICE).
