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
import threading
import time
from pathlib import Path

import requests
import yaml
from pythonosc import dispatcher as osc_dispatcher
from pythonosc import osc_server, udp_client, osc_message_builder

logging.basicConfig(
    level=logging.INFO,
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
            resp = requests.post(url, json={"value": value}, timeout=2)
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
        self.sets = cfg["sets"]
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
        """Make a set the active/selected set by selecting its first tile."""
        self.client.send_message(f"/set/{farrago_index}/tile/0/0/select", 1)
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

class TitleCollector:
    """
    Listens for OSC replies from Farrago on the reply port.
    After a /ping, Farrago sends back current values for all endpoints,
    including /set/{n}/tile/{x}/{y}/title with string values.
    """

    def __init__(self, listen_port: int, state: BridgeState):
        self.listen_port = listen_port
        self.state = state
        self._collected: dict[tuple[int, int], str] = {}
        self._collecting = False
        self._lock = threading.Lock()

    def start(self):
        d = osc_dispatcher.Dispatcher()
        # Catch all messages — we filter for title endpoints
        d.set_default_handler(self._handle)
        server = osc_server.ThreadingOSCUDPServer(("0.0.0.0", self.listen_port), d)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        log.info("Farrago reply listener started on port %d", self.listen_port)

    def begin_collection(self):
        with self._lock:
            self._collected.clear()
            self._collecting = True

    def end_collection(self) -> dict[tuple[int, int], str]:
        with self._lock:
            self._collecting = False
            return dict(self._collected)

    def _handle(self, address: str, *args):
        """Parse incoming OSC from Farrago looking for tile title messages."""
        if not self._collecting:
            return
        # Expected format: /set/{n}/tile/{x}/{y}/title
        parts = address.strip("/").split("/")
        if len(parts) == 6 and parts[0] == "set" and parts[2] == "tile" and parts[5] == "title":
            try:
                x = int(parts[3])
                y = int(parts[4])
                title = str(args[0]) if args else ""
                with self._lock:
                    self._collected[(x, y)] = title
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
        self.collector = TitleCollector(cfg["farrago"]["osc_reply_port"], self.state)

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

    def load_current_set(self):
        """Select the current set in Farrago and discover tile titles."""
        farrago_idx = self.state.current_set["index"]
        set_name = self.state.current_set["name"]
        log.info("Loading set '%s' (Farrago index %d)...", set_name, farrago_idx)

        # Select the set
        self.farrago.select_set(farrago_idx)

        # Give Farrago a moment to switch, then ping for tile data
        time.sleep(0.3)
        self.collector.begin_collection()
        self.farrago.ping()

        # Wait for replies to arrive
        time.sleep(0.5)
        titles = self.collector.end_collection()

        if titles:
            log.info("Discovered %d tile titles", len(titles))
        else:
            log.warning(
                "No tile titles received from Farrago. "
                "Check that Farrago's OSC Output is configured to send to "
                "127.0.0.1:%d", self.cfg["farrago"]["osc_reply_port"]
            )

        self.state.tile_titles = titles
        self.update_xl_buttons(titles)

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

    # -- Startup ------------------------------------------------------------

    def run(self):
        log.info("=" * 60)
        log.info("Farrago-Companion Bridge starting")
        log.info("=" * 60)
        log.info("  Bridge OSC listen port : %d", self.cfg["bridge"]["osc_port"])
        log.info("  Farrago OSC send port  : %d", self.cfg["farrago"]["osc_port"])
        log.info("  Farrago OSC reply port : %d", self.cfg["farrago"]["osc_reply_port"])
        log.info("  Companion HTTP API     : %s:%d", self.cfg["companion"]["host"], self.cfg["companion"]["port"])
        log.info("  Sets configured        : %d", len(self.state.sets))
        for i, s in enumerate(self.state.sets):
            log.info("    [%d] %s (Farrago index %d)", i, s["name"], s["index"])
        log.info("=" * 60)

        # Start Farrago reply listener
        self.collector.start()

        # Set up OSC server for Companion
        d = osc_dispatcher.Dispatcher()
        d.map("/bridge/encoder/rotate", self.on_encoder_rotate)
        d.map("/bridge/encoder/push", self.on_encoder_push)
        d.map("/bridge/refresh", self.on_refresh)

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
