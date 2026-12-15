# WirePlumber

Rules for WirePlumber 0.4 (Ubuntu 24.04, PipeWire 1.0.5), written in its Lua configuration format.

## What is versioned

- `config/bluetooth.lua.d/51-bluez-no-suspend.lua`: Bluetooth outputs (`bluez_output.*`) never suspend.

## Why Bluetooth outputs never suspend

With Samsung Galaxy Buds Core, a video paused in Chrome stayed silent on play until the buds were disconnected and connected again. On pause, PipeWire suspended the output after 5 seconds and released the A2DP transport. On play, the buds accepted AVDTP START, yet PipeWire sent no media packets and logged `out of buffers`. Chrome then gave up on the output and kept the video playing in silence until it saw a new device (a reconnect) or was restarted.

With `session.suspend-timeout-seconds = 0`, the transport stays open through a pause and the failing resume never happens. The cost is a little battery on the buds, which receive silence while paused.

If the sound is already gone when the rule is installed, restart Chrome: it does not come back to an output it gave up on.

## Restore

```bash
apps/wireplumber/install
```

It links each rule into `~/.config/wireplumber/` and restarts WirePlumber. Check it applied:

```bash
wpctl inspect <bluez_output node id> | grep suspend-timeout
```

To undo, delete the link in `~/.config/wireplumber/bluetooth.lua.d/` and run `systemctl --user restart wireplumber`.

WirePlumber 0.5 (Ubuntu 25.04 and later) reads `.conf` files from `~/.config/wireplumber/wireplumber.conf.d/` instead and ignores these Lua files.
