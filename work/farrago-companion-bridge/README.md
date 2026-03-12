# Farrago-Companion Bridge

A Python bridge service that connects Bitfocus Companion to Rogue Amoeba Farrago via OSC, enabling:

- **Stream Deck + rotary encoder** to scroll through Farrago soundsets (name displayed above encoder)
- **Encoder push** to load the selected set and auto-populate Stream Deck XL buttons with tile names
- **Stream Deck XL buttons** to trigger tile playback in the active set

## Architecture

```
[SD+] ↔ [Companion] ──OSC──▶ [Python Bridge :9000] ──OSC──▶ [Farrago :8090]
[SD XL] ↔ [Companion] ◀──HTTP── [Python Bridge]
                       ──OSC──▶ [Farrago :8090] (direct tile playback)
```

## Prerequisites

- Rogue Amoeba Farrago 2.x
- Bitfocus Companion 4.2.x
- Python 3.10+
- Stream Deck + and Stream Deck XL

## Setup

### 1. Install the bridge

```bash
cd farrago-companion-bridge
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Farrago

Open Farrago → Settings → Controllers tab:

- **OSC Input**: Enabled, port **8090**
- **OSC Output**: Set to manual, IP `127.0.0.1`, port **8091**

### 3. Edit `config.yaml`

**Sets are auto-discovered** from Farrago on startup. The bridge sends a `/ping` to Farrago, collects `/set/{n}/title` and `/set/{n}/position` responses, and builds the set list automatically sorted by sidebar position.

If Farrago is not running when the bridge starts, it falls back to a static `sets` list in `config.yaml` (if present). You can re-discover sets at any time by sending `/bridge/discover` from Companion.

To force a static set list instead of auto-discovery, uncomment and edit the `sets` section:

```yaml
sets:
  - name: "Intro Music"
    index: 0
  - name: "Sound Effects"
    index: 1
```

Also update the Stream Deck + location to match your Companion setup:

```yaml
companion:
  host: 127.0.0.1
  port: 8888              # Set to your Companion HTTP API port
  sd_plus_page: 4         # Page where your SD+ encoder is
  encoder_row: 3          # Row of the encoder
  encoder_col: 8          # Column of the encoder
  name_row: 2             # Row of button above encoder (displays set name)
  name_col: 8             # Column of button above encoder
```

### 4. Configure Companion

#### Add two Generic OSC connections

In Companion → Connections, add:

1. **"Farrago (direct)"** — Generic OSC
   - Target Host: `127.0.0.1`
   - Target Port: `8090`
   - *(Used by XL buttons to trigger tile playback)*

2. **"Bridge"** — Generic OSC
   - Target Host: `127.0.0.1`
   - Target Port: `9000`
   - *(Used by SD+ encoder to send scroll/push events to the bridge)*

#### Stream Deck + setup

**Button above encoder (page 4, row 2, col 8):**
- Text: `$(custom:current_set_name)`
- This displays the current soundset name, updated by the bridge

**Encoder (page 4, row 3, col 8) — enable "Rotary Actions":**

| Action | Connection | OSC Path | Argument |
|---------|------------|----------|----------|
| Rotate Left | Bridge | `/bridge/encoder/rotate` | Integer: `-1` |
|| Rotate Right | Bridge | `/bridge/encoder/rotate` | Integer: `1` |
|| Push | Bridge | `/bridge/encoder/push` | Integer: `1` |

<!-- TODO: Verify the Push encoder action above is correct -->

**Optional: Re-discover sets button:**

You can add a Companion button that sends `/bridge/discover` (Integer: `1`) to re-scan Farrago for sets without restarting the bridge.

#### Stream Deck XL setup

Map all 32 buttons (8 columns × 4 rows) to Farrago tile positions.

For each button at grid position (col, row), e.g. top-left = (0, 0):

- **Text**: `$(custom:tile_{col}_{row}_name)`
  - Example for top-left: `$(custom:tile_0_0_name)`
  - Example for second column, third row: `$(custom:tile_1_2_name)`
- **Press action**: Farrago (direct) → Send OSC
  - Path: `/set/selected/tile/{col}/{row}/play`
  - Value: Integer `1`
  - Example for top-left: `/set/selected/tile/0/0/play`

> **Tip:** Using `/set/selected/` means the buttons always target whichever set
> is currently active in Farrago. When you push the encoder to load a new set,
> only the button labels change — the actions stay the same.

**Full button mapping reference (col/row):**

```
Row 0: (0,0) (1,0) (2,0) (3,0) (4,0) (5,0) (6,0) (7,0)
Row 1: (0,1) (1,1) (2,1) (3,1) (4,1) (5,1) (6,1) (7,1)
Row 2: (0,2) (1,2) (2,2) (3,2) (4,2) (5,2) (6,2) (7,2)
Row 3: (0,3) (1,3) (2,3) (3,3) (4,3) (5,3) (6,3) (7,3)
```

### 5. Provision custom variables in Companion

The bridge stores tile names in Companion custom variables so buttons can
reference them with `$(custom:tile_0_0_name)` etc. Companion's HTTP API
can set variable values but cannot create them, so a provisioning script
writes the definitions directly into Companion's SQLite database.

Dry run (shows what would be created):

```bash
.venv/bin/python provision_variables.py
```

Apply:

```bash
.venv/bin/python provision_variables.py --apply
```

This creates 33 variables in the "Farrago Tile Variables" collection:

- `current_set_name` — the active soundset name
- `tile_{col}_{row}_name` — one per grid position (8 × 4 = 32 tiles)

The script reads `config.yaml` for the grid dimensions, so if you change
`grid_columns` or `grid_rows`, re-run the script.

> **Important:** Restart Companion after running `--apply` so it picks up
> the new variable definitions. The script is idempotent — safe to re-run.

### 6. Run the bridge

The bridge can be run directly or managed with the `bridgectl.sh` script.

#### Using `bridgectl.sh` (recommended)

```bash
./bridgectl.sh start     # start in background, log to bridge.log
./bridgectl.sh stop      # graceful shutdown
./bridgectl.sh restart   # stop + start
./bridgectl.sh status    # check if running
```

The script uses the `.venv` virtualenv automatically. Output goes to
`bridge.log` in the project directory. A PID file (`.bridge.pid`) tracks
the background process.

To enable debug logging (shows all OSC messages):

```bash
LOG_LEVEL=DEBUG ./bridgectl.sh start
```

To watch the log in real time:

```bash
tail -f bridge.log
```

#### Running directly

```bash
source .venv/bin/activate
python bridge.py
```

You should see:
```
Farrago-Companion Bridge starting
  Bridge OSC listen port : 9000
  Farrago OSC send port  : 8090
  Farrago OSC reply port : 8091
  Companion HTTP API     : 127.0.0.1:8888
  Sets configured        : 3
```

## Usage

1. Start Farrago and Companion
2. Start the bridge with `./bridgectl.sh start`
3. **Rotate** the SD+ encoder to scroll through soundsets — the name updates above the encoder
4. **Push** the encoder to load the selected set — Farrago switches sets and the XL buttons update with tile names
5. **Press** any XL button to trigger the corresponding Farrago tile

When you push the encoder, the bridge:
- Selects the set in Farrago via `/set/{n}/select`
- Pings Farrago to discover tile names
- Auto-detects linear tile layout and remaps to the 8×4 grid
- Updates the `current_set_name` and all `tile_*_name` custom variables
- Sets button text on both the SD+ name display and all 32 XL buttons

### Linear Layout Support

Farrago can display tiles linearly (single column) or in a grid. The bridge auto-detects linear layout: if all tiles are in column 0, it remaps them to fill the 8×4 XL grid left-to-right, top-to-bottom. Grid-layout sets are used as-is.

## File Reference

| File | Purpose |
|------|----------|
| `bridge.py` | Main bridge service |
| `config.yaml` | All configuration (ports, grid size, set list) |
| `bridgectl.sh` | Start/stop/restart/status control script |
| `provision_variables.py` | Creates custom variables in Companion's database |
| `requirements.txt` | Python dependencies |

## Troubleshooting

**No tile names appear on XL after loading a set:**
- Check that Farrago's OSC Output is enabled and pointed at `127.0.0.1:8091`
- Check `bridge.log` for "No tile titles received" warnings
- Try `LOG_LEVEL=DEBUG ./bridgectl.sh restart` to see all OSC traffic
- Send `/bridge/refresh` from Companion to re-query tile names

**Buttons show `$NA`:**
- The custom variables haven't been created yet. Run `provision_variables.py --apply` and restart Companion.

**Buttons show `[object Object]`:**
- The bridge was running an older version that sent variable values in the wrong format. Restart the bridge, then push the encoder to reload the set.

**Encoder rotation doesn't change the name:**
- Verify the Bridge Generic OSC connection in Companion is targeting port `9000`
- Check `bridge.log` for incoming OSC messages

**XL buttons don't trigger playback:**
- Verify the Farrago (direct) Generic OSC connection is targeting port `8090`
- Confirm Farrago's OSC Input is enabled on port `8090`
- Check that the OSC path uses `/set/selected/tile/...` (not a specific set number)

**Companion API errors in bridge log:**
- Ensure Companion is running and its HTTP API is on the configured port
- In Companion Settings → HTTP, verify the API is enabled
