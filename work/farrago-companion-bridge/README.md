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

Update the `sets` list to match your Farrago sets. Each entry needs:

- `name`: Display name for the Stream Deck + button
- `index`: The set's 0-based position in Farrago's sidebar

```yaml
sets:
  - name: "Intro Music"
    index: 0
  - name: "Sound Effects"
    index: 1
  - name: "TODO_SET_NAME"  # TODO: Replace with actual set name
    index: 2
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
| Rotate Right | Bridge | `/bridge/encoder/rotate` | Integer: `1` |
| Push | Bridge | `/bridge/encoder/push` | Integer: `1` |

<!-- TODO: Verify the Push encoder action above is correct -->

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

### 5. Create custom variables in Companion

In Companion → Custom Variables, create:

- `current_set_name` (string, default: empty)
- `tile_0_0_name` through `tile_7_3_name` (32 variables, all string, default: empty)

> You only need to create variables for positions you use. The bridge will
> set them regardless, but Companion button text referencing undefined
> variables will show `$NA`.

### 6. Run the bridge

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

1. **Rotate** the SD+ encoder to scroll through your soundsets — the name appears above the encoder
2. **Push** the encoder to load the selected set — Farrago switches to that set and the XL buttons update with tile names
3. **Press** any XL button to trigger the corresponding tile in Farrago

## Troubleshooting

**No tile names appear on XL after loading a set:**
- Check that Farrago's OSC Output is enabled and pointed at `127.0.0.1:8091`
- Look at bridge console output for "No tile titles received" warnings
- Try sending `/bridge/refresh` from Companion to re-query

**Encoder rotation doesn't change the name:**
- Verify the Bridge Generic OSC connection in Companion is targeting port `9000`
- Check bridge console for incoming OSC messages

**XL buttons don't trigger playback:**
- Verify the Farrago (direct) Generic OSC connection is targeting port `8090`
- Confirm Farrago's OSC Input is enabled on port `8090`
- Check that the OSC path uses `/set/selected/tile/...` (not a specific set number)

**Companion API errors in bridge log:**
- Ensure Companion is running and its HTTP API is on the configured port
- In Companion Settings → HTTP, verify the API is enabled
