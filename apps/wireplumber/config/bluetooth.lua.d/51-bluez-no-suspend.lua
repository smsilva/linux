-- Keep Bluetooth outputs from suspending on pause: resuming the A2DP stream
-- after a suspend sometimes stalls in PipeWire 1.0.5 (no packets sent, silence).
table.insert(bluez_monitor.rules, {
  matches = {
    {
      { "node.name", "matches", "bluez_output.*" },
    },
  },
  apply_properties = {
    ["session.suspend-timeout-seconds"] = 0,
  },
})
