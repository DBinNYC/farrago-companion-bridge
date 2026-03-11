#!/usr/bin/env bash
#
# bridgectl.sh — start/stop/restart the Farrago-Companion Bridge
#

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$SCRIPT_DIR/.bridge.pid"
LOGFILE="$SCRIPT_DIR/bridge.log"
VENV="$SCRIPT_DIR/.venv"

start() {
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
        echo "Bridge is already running (PID $(cat "$PIDFILE"))"
        return 1
    fi

    if [ ! -d "$VENV" ]; then
        echo "Error: virtualenv not found at $VENV"
        echo "Run: python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
        return 1
    fi

    echo "Starting bridge (log: $LOGFILE)..."
    "$VENV/bin/python" "$SCRIPT_DIR/bridge.py" >> "$LOGFILE" 2>&1 &
    echo $! > "$PIDFILE"
    echo "Bridge started (PID $(cat "$PIDFILE"))"
}

stop() {
    if [ ! -f "$PIDFILE" ]; then
        echo "Bridge is not running (no PID file)"
        return 1
    fi

    PID=$(cat "$PIDFILE")
    if kill -0 "$PID" 2>/dev/null; then
        echo "Stopping bridge (PID $PID)..."
        kill "$PID"
        # Wait up to 5 seconds for graceful shutdown
        for i in $(seq 1 50); do
            kill -0 "$PID" 2>/dev/null || break
            sleep 0.1
        done
        # Force kill if still running
        if kill -0 "$PID" 2>/dev/null; then
            echo "Force killing bridge..."
            kill -9 "$PID"
        fi
        echo "Bridge stopped"
    else
        echo "Bridge process $PID is not running (stale PID file)"
    fi
    rm -f "$PIDFILE"
}

status() {
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
        echo "Bridge is running (PID $(cat "$PIDFILE"))"
    else
        echo "Bridge is not running"
        [ -f "$PIDFILE" ] && rm -f "$PIDFILE"
    fi
}

case "${1:-}" in
    start)   start ;;
    stop)    stop ;;
    restart) stop; start ;;
    status)  status ;;
    *)
        echo "Usage: $0 {start|stop|restart|status}"
        exit 1
        ;;
esac
