#!/usr/bin/env python3
"""
Farrago-Companion Bridge

Sits between Bitfocus Companion and Rogue Amoeba Farrago to provide:
- Rotary encoder scrolling through Farrago soundsets (Stream Deck +)
- Dynamic tile-name labeling on Stream Deck XL buttons
- One-push set loading with automatic XL button mapping

OSC flow:
  [Companion] --OSC--> [Bridge :9000] --OSC--> [Farrago :8090]
  [Farrago :8091] --OSC--> [Bridge]
  [Bridge] --HTTP--> [Companion API :8000]
"""

import logging
import os
import threading
import time
from pathlib import Path

import requests
import yaml
from pythonosc import dispatcher as osc_dispatcher
from pythonosc import osc_server, udp_client, osc_message_builder

logging.basicConfig(
    level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("bridge")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

CONFIG_PATH = Path(__file__).parent / "config.yaml"


def load_config():
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# Companion HTTP API helpers (v4.2.5)
# ---------------------------------------------------------------------------

class CompanionAPI:
    """Thin wrapper around Companion's HTTP API."""

    def __init__(self, host: str, port: int):
        self.base = f"http://{host}:{port}"

    def set_button_text(self, page: int, row: int, col: int, text: str):
        """Update the text shown on a specific button."""
        url = f"{self.base}/api/location/{page}/{row}/{col}/style"
        try:
            resp = requests.post(url, json={"text": text}, timeout=2)
            if not resp.ok:
                log.warning("Companion style update failed (%s): %s", resp.status_code, resp.text)
        except requests.RequestException as exc:
            log.error("Companion API error: %s", exc)

    def set_custom_variable(self, name: str, value: str):
        """Set a Companion custom variable."""
        url = f"{self.base}/api/custom-variable/{name}/value"
        try:
            resp = requests.post(url, json=value, timeout=2)
            if not resp.ok:
                log.warning("Companion variable update failed (%s): %s", resp.status_code, resp.text)
        except requests.RequestException as exc:
            log.error("Companion API error: %s", exc)


# ---------------------------------------------------------------------------
# Bridge State
# ---------------------------------------------------------------------------

class BridgeState:
    """Holds the current scroll position and set metadata."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.sets: list[dict] = cfg.get("sets", [])  # may be replaced by discovery
        self.current_index = 0  # index into self.sets list
        self.grid_cols = cfg["farrago"]["grid_columns"]
        self.grid_rows = cfg["farrago"]["grid_rows"]
        self.tile_titles: dict[tuple[int, int], str] = {}
        self._lock = threading.Lock()

    @property
    def current_set(self) -> dict:
        return self.sets[self.current_index]

    def rotate(self, direction: int) -> bool:
        """Rotate the set selector. Returns True if the index changed."""
        with self._lock:
            new = self.current_index + direction
            # Clamp to valid range
            new = max(0, min(new, len(self.sets) - 1))
            if new == self.current_index:
                return False
            self.current_index = new
            return True


# ---------------------------------------------------------------------------
# Farrago OSC client
# ---------------------------------------------------------------------------

class FarragoOSC:
    """Send OSC messages to Farrago."""

    def __init__(self, host: str, port: int):
        self.client = udp_client.SimpleUDPClient(host, port)

    def select_set(self, farrago_index: int):
        """Make a set the active/selected set."""
        self.client.send_message(f"/set/{farrago_index}/select", 1)
        log.info("Selected Farrago set %d", farrago_index)

    def play_tile(self, x: int, y: int):
        """Trigger playback of a tile in the currently selected set."""
        self.client.send_message(f"/set/selected/tile/{x}/{y}/play", 1)

    def ping(self):
        """Request Farrago to send back current values for all controls."""
        self.client.send_message("/ping", 1)
        log.info("Sent /ping to Farrago")


# ---------------------------------------------------------------------------
# Tile title discovery
# ---------------------------------------------------------------------------

class FarragoCollector:
    """
    Listens for OSC replies from Farrago on the reply port.
    After a /ping, Farrago sends back current values for all endpoints.

    Supports two collection modes:
    - Set discovery: collects /set/{n}/title and /set/{n}/position
    - Tile titles:   collects /set/{target}/tile/{x}/{y}/title
    """

    def __init__(self, listen_port: int):
        self.listen_port = listen_port
        # Tile title collection
        self._tile_titles: dict[tuple[int, int], str] = {}
        self._collecting_tiles = False
        self._target_set: str | None = None
        # Set discovery collection
        self._set_titles: dict[int, str] = {}      # index -> name
        self._set_positions: dict[int, float] = {}  # index -> position
        self._discovering_sets = False
        self._lock = threading.Lock()

    def start(self):
        d = osc_dispatcher.Dispatcher()
        d.set_default_handler(self._handle)
        server = osc_server.ThreadingOSCUDPServer(("0.0.0.0", self.listen_port), d)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        log.info("Farrago reply listener started on port %d", self.listen_port)

    # -- Set discovery -------------------------------------------------------

    def begin_set_discovery(self):
        with self._lock:
            # Don't clear — titles and positions accumulate over time.
            self._discovering_sets = True

    def end_set_discovery(self) -> list[dict]:
        """Return discovered sets sorted by position, as [{index, name, position}]."""
        with self._lock:
            self._discovering_sets = False
            # Build from the union of all set indices seen in titles or positions
            all_indices = set(self._set_titles.keys()) | set(self._set_positions.keys())
            sets = []
            for idx in all_indices:
                name = self._set_titles.get(idx, f"Set {idx}")
                pos = self._set_positions.get(idx, float(idx))
                sets.append({"index": idx, "name": name, "position": pos})
            sets.sort(key=lambda s: s["position"])
            return sets

    # -- Tile title collection -----------------------------------------------

    def begin_tile_collection(self, farrago_set_index: int):
        with self._lock:
            self._tile_titles.clear()
            self._target_set = str(farrago_set_index)
            self._collecting_tiles = True

    def end_tile_collection(self) -> dict[tuple[int, int], str]:
        with self._lock:
            self._collecting_tiles = False
            self._target_set = None
            return dict(self._tile_titles)

    # -- OSC handler ---------------------------------------------------------

    def _handle(self, address: str, *args):
        """Parse incoming OSC from Farrago."""
        log.debug("OSC recv: %s %s", address, args)
        parts = address.strip("/").split("/")

        # Set-level messages: /set/{n}/title (always), /set/{n}/position (during discovery)
        if len(parts) == 3 and parts[0] == "set":
            try:
                set_idx = int(parts[1])
            except ValueError:
                return
            prop = parts[2]
            if prop == "title" and args:
                with self._lock:
                    old = self._set_titles.get(set_idx)
                    self._set_titles[set_idx] = str(args[0])
                    if old is None:
                        log.info("Learned set %d name: '%s'", set_idx, args[0])
            elif prop == "position" and args:
                with self._lock:
                    self._set_positions[set_idx] = float(args[0])
            return

        # Tile title messages: /set/{n}/tile/{x}/{y}/title
        if not self._collecting_tiles:
            return
        if len(parts) == 6 and parts[0] == "set" and parts[2] == "tile" and parts[5] == "title":
            set_id = parts[1]
            # Accept from the target set index or from "selected" (which
            # refers to the set we just activated via /set/{n}/select)
            if set_id != self._target_set and set_id != "selected":
                return
            try:
                x = int(parts[3])
                y = int(parts[4])
                title = str(args[0]) if args else ""
                with self._lock:
                    self._tile_titles[(x, y)] = title
                    log.debug("Collected title (%d,%d) = '%s'", x, y, title)
            except (ValueError, IndexError):
                pass


# ---------------------------------------------------------------------------
# Main Bridge
# ---------------------------------------------------------------------------

class Bridge:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.state = BridgeState(cfg)
        self.companion = CompanionAPI(cfg["companion"]["host"], cfg["companion"]["port"])
        self.farrago = FarragoOSC(cfg["farrago"]["host"], cfg["farrago"]["osc_port"])
        self.collector = FarragoCollector(cfg["farrago"]["osc_reply_port"])

    # -- Companion UI updates -----------------------------------------------

    def update_set_name_display(self):
        """Push the current set name to the SD+ button above the encoder."""
        name = self.state.current_set["name"]
        page = self.cfg["companion"]["sd_plus_page"]
        row = self.cfg["companion"]["name_row"]
        col = self.cfg["companion"]["name_col"]
        self.companion.set_button_text(page, row, col, name)
        self.companion.set_custom_variable("current_set_name", name)
        log.info("Set name display -> '%s'", name)

    def update_xl_buttons(self, titles: dict[tuple[int, int], str]):
        """Update all 32 XL button labels from discovered tile titles."""
        page = self.cfg["companion"]["sd_xl_page"]
        cols = self.state.grid_cols
        rows = self.state.grid_rows
        for y in range(rows):
            for x in range(cols):
                title = titles.get((x, y), "")
                # Companion button grid: row 0 = top row, col 0 = left
                self.companion.set_button_text(page, y, x, title)
                self.companion.set_custom_variable(f"tile_{x}_{y}_name", title)
        log.info("Updated %d XL button labels", cols * rows)

    def clear_xl_buttons(self):
        """Blank all XL button labels."""
        self.update_xl_buttons({})

    # -- Farrago interaction ------------------------------------------------

    def discover_sets(self):
        """Ping Farrago and auto-discover available sets."""
        log.info("Discovering sets from Farrago...")
        self.collector.begin_set_discovery()
        # Send multiple pings — Farrago's massive UDP dump drops packets,
        # so repeated pings give more chances to catch all set metadata.
        for i in range(3):
            self.farrago.ping()
            time.sleep(1.5)
        discovered = self.collector.end_set_discovery()

        if discovered:
            self.state.sets = discovered
            self.state.current_index = 0
            log.info("Discovered %d sets from Farrago:", len(discovered))
            for i, s in enumerate(discovered):
                log.info("    [%d] %s (Farrago index %d, position %.0f)",
                         i, s["name"], s["index"], s["position"])
        else:
            log.warning(
                "No sets discovered from Farrago. "
                "Using config fallback (%d sets).", len(self.state.sets)
            )

    @staticmethod
    def _remap_linear_titles(
        raw: dict[tuple[int, int], str], grid_cols: int
    ) -> dict[tuple[int, int], str]:
        """If all tiles are in column 0 (linear layout), remap to a grid."""
        if not raw:
            return raw
        if any(x != 0 for (x, _y) in raw):
            return raw  # already in a multi-column grid layout
        # Linear: (0, N) -> (N % cols, N // cols)
        remapped: dict[tuple[int, int], str] = {}
        for (_x, y), title in raw.items():
            new_x = y % grid_cols
            new_y = y // grid_cols
            remapped[(new_x, new_y)] = title
        log.info("Remapped %d tiles from linear to %d-column grid", len(raw), grid_cols)
        return remapped

    def load_current_set(self):
        """Select the current set in Farrago and discover tile titles."""
        farrago_idx = self.state.current_set["index"]
        set_name = self.state.current_set["name"]
        log.info("Loading set '%s' (Farrago index %d)...", set_name, farrago_idx)

        # Select the set first
        self.farrago.select_set(farrago_idx)

        # Collect tile titles over two pings within a single window.
        # Farrago's ping dump is a massive UDP burst that can drop packets,
        # so a second ping gives another chance to catch missing titles.
        self.collector.begin_tile_collection(farrago_idx)
        time.sleep(0.3)
        self.farrago.ping()
        time.sleep(1.5)
        self.farrago.ping()
        time.sleep(1.5)
        titles = self.collector.end_tile_collection()

        if titles:
            log.info("Discovered %d tile titles", len(titles))
            titles = self._remap_linear_titles(titles, self.state.grid_cols)
        else:
            log.warning(
                "No tile titles received from Farrago. "
                "Check that Farrago's OSC Output is configured to send to "
                "127.0.0.1:%d", self.cfg["farrago"]["osc_reply_port"]
            )

        self.state.tile_titles = titles
        self.update_xl_buttons(titles)

        # Refresh set names from any titles learned during this ping
        self._refresh_set_names()

    def _refresh_set_names(self):
        """Update fallback names and add any newly-discovered sets."""
        with self.collector._lock:
            known_titles = dict(self.collector._set_titles)
            known_positions = dict(self.collector._set_positions)
        existing_indices = {s["index"] for s in self.state.sets}
        updated = False

        # Update names for existing sets
        for s in self.state.sets:
            real_name = known_titles.get(s["index"])
            if real_name and s["name"] != real_name:
                log.info("Updated set name: '%s' -> '%s'", s["name"], real_name)
                s["name"] = real_name
                updated = True

        # Add any sets we've learned about since discovery
        for idx, pos in known_positions.items():
            if idx not in existing_indices:
                name = known_titles.get(idx, f"Set {idx}")
                self.state.sets.append({"index": idx, "name": name, "position": pos})
                self.state.sets.sort(key=lambda s: s.get("position", s["index"]))
                log.info("Added newly-discovered set: '%s' (Farrago index %d)", name, idx)
                updated = True

        if updated:
            self.update_set_name_display()

    # -- OSC handlers (called by Companion) ---------------------------------

    def on_encoder_rotate(self, address: str, *args):
        direction = int(args[0]) if args else 0
        if direction == 0:
            return
        changed = self.state.rotate(direction)
        if changed:
            self.update_set_name_display()
            log.info(
                "Encoder rotate %+d -> set %d/%d: '%s'",
                direction,
                self.state.current_index + 1,
                len(self.state.sets),
                self.state.current_set["name"],
            )

    def on_encoder_push(self, address: str, *args):
        log.info("Encoder push -> loading set '%s'", self.state.current_set["name"])
        # Run in a thread so OSC handler returns immediately
        threading.Thread(target=self.load_current_set, daemon=True).start()

    def on_refresh(self, address: str, *args):
        log.info("Refresh requested")
        threading.Thread(target=self.load_current_set, daemon=True).start()

    def on_discover(self, address: str, *args):
        log.info("Set discovery requested")
        threading.Thread(target=self._do_discover, daemon=True).start()

    def _do_discover(self):
        self.discover_sets()
        self.update_set_name_display()

    # -- Startup ------------------------------------------------------------

    def run(self):
        log.info("=" * 60)
        log.info("Farrago-Companion Bridge starting")
        log.info("=" * 60)
        log.info("  Bridge OSC listen port : %d", self.cfg["bridge"]["osc_port"])
        log.info("  Farrago OSC send port  : %d", self.cfg["farrago"]["osc_port"])
        log.info("  Farrago OSC reply port : %d", self.cfg["farrago"]["osc_reply_port"])
        log.info("  Companion HTTP API     : %s:%d", self.cfg["companion"]["host"], self.cfg["companion"]["port"])
        log.info("=" * 60)

        # Start Farrago reply listener
        self.collector.start()

        # Discover sets from Farrago (falls back to config if Farrago is unavailable)
        self.discover_sets()

        log.info("  Sets available         : %d", len(self.state.sets))
        for i, s in enumerate(self.state.sets):
            log.info("    [%d] %s (Farrago index %d)", i, s["name"], s["index"])
        log.info("=" * 60)

        # Set up OSC server for Companion
        d = osc_dispatcher.Dispatcher()
        d.map("/bridge/encoder/rotate", self.on_encoder_rotate)
        d.map("/bridge/encoder/push", self.on_encoder_push)
        d.map("/bridge/refresh", self.on_refresh)
        d.map("/bridge/discover", self.on_discover)

        server = osc_server.ThreadingOSCUDPServer(
            ("0.0.0.0", self.cfg["bridge"]["osc_port"]), d
        )

        # Set initial display
        self.update_set_name_display()

        log.info("Bridge ready. Listening for OSC on port %d...", self.cfg["bridge"]["osc_port"])
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            log.info("Shutting down.")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    cfg = load_config()
    bridge = Bridge(cfg)
    bridge.run()


if __name__ == "__main__":
    main()
