# Making something for Ashref OS

There are three ways, from the safest to the most powerful:

| | Runs | May | For |
|---|---|---|---|
| **Extension** (`.ashx`) | shut in, a program of its own | only what the person agreed to | things you give to others |
| **The desktop's bus** | your own program | show progress in the island, say what it has open | applications |
| **Plugin** ([PLUGINS.md](PLUGINS.md)) | inside the desktop | everything the person may | your own computer |

## An extension in five minutes

```sh
ashref-dev new org.example.counter --name "Counter"
ashref-dev run org.example.counter --search "shout hello" --press more
ashref-dev pack org.example.counter
```

The last command makes one file, `org.example.counter-1.0.ashx`. It is installed in Settings, Apps, Plugins, *Install from a file*.

### manifest.json

| Key | Meaning |
|---|---|
| `api` | `1` |
| `id` | like `org.example.name`, small letters |
| `name`, `about`, `maker` | what people read; at most 40, 200 and 60 letters |
| `version` | numbers with dots; an update must be higher |
| `run` | the Python file; `""` for a theme alone |
| `provides` | some of `widget`, `search`, `toggle`, `theme` |
| `may` | some of `internet`, `notifications`, `island`, `read-documents`, `read-downloads`, `read-pictures`, `read-music`, `read-videos` |

Ask for as little as you can: the person sees each permission before anything is installed, and new ones again with each update.

### The program

```python
import ashref_sdk as ashref

@ashref.widget(every=60)            # a card on the desktop, asked for again every minute
def card():
    return {"title": "Tea", "icon": "alarm-symbolic", "value": "4 min", "text": "until it is ready",
            "progress": 0.3, "lines": [["Sort", "Green"]], "buttons": [{"id": "stop", "title": "Stop"}]}

@ashref.press                       # a button of the card, or a result with "press"
def pressed(ident): ...

@ashref.search                      # answers in the launcher
def answers(text):
    return [{"title": "Tea", "subtitle": "Start it", "press": "start"}]      # or "copy": a text, or "open": a web address

@ashref.toggle("Tea time", icon="alarm-symbolic")
def switched(on): ...

ashref.run()
```

Also: `ashref.notify(title, text)`, `ashref.island(title, text, progress)` and `ashref.island()` to end it, `ashref.refresh()` to have the card asked for
again. You describe, the desktop draws: your card looks right in every template, by day and by night. Icons are names of symbolic icons.

`print()` goes to the terminal under `ashref-dev run`. An error in one answer is printed and the extension goes on.

### What it lives in

- `/extension`, your files, to read. `ashref.DATA` (`/data`), the one folder you may write; it is deleted when the extension is removed.
- `/files/documents` and so on, to read, for each `read-` permission.
- No other files, no session bus, no display, no other programs. Without `internet` there is no network at all.
- 768 MB of memory. More than 300 messages in ten seconds end it. If it ends by itself more than three times, it stays off until it is switched on again.

### Themes

`provides: ["theme"]` and a `theme.json` with any of `scheme` (`dark`, `light`, `auto`), `accent` (a name from Settings, Appearance) and `wallpaper` (a picture in the package).

### Signatures

`ashref-dev pack` signs with your own key, made at the first use in `~/.config/ashref/maker.key`. People see its short form (`ashref-dev key`). An update is
taken only from the same key, so keep a copy of that file in a safe place and give it to nobody. A signature says who made a package and that nobody has changed it since. It
does not say that anyone has checked it.

## The desktop's bus

For programs outside a container, on the session bus.

**Progress in the island**: `org.ashrefos.Shell`, object `/org/ashrefos/Shell`

```sh
gdbus call --session -d org.ashrefos.Shell -o /org/ashrefos/Shell -m org.ashrefos.Shell.Activity copy1 org.example.App "Copying" "3 of 9" 0.33
gdbus call --session -d org.ashrefos.Shell -o /org/ashrefos/Shell -m org.ashrefos.Shell.ActivityOver copy1
```

The last number is from 0 to 1, or -1 when nobody knows. It also ends when your program leaves the bus.

**What is open**: an application that offers `org.ashrefos.Holds` at `/org/ashrefos/Holds` under its application id is brought back with its files by Moments.

- `Now() -> a(sas)`: for each window its title and the addresses in it. Leave out private windows.
- `Here() -> as`: the one that is looked at now, for *Go on with this on the phone*.
