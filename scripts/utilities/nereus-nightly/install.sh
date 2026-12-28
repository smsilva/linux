#!/bin/bash
# nereus-nightly: the user timer that runs what a Nereus merge round leaves out, scripts/checks/nightly, every day at 02:00.
# Sourced by scripts/utilities/install.sh, so it resolves its own path from BASH_SOURCE. The service runs the script from
# Nereus's main clone, ~/git/getnereus/nereus; without it, nothing is installed.
nereus_nightly_directory="$(dirname "$(realpath "${BASH_SOURCE[0]}")")"
nereus_nightly_units_directory="${HOME}/.config/systemd/user"

if [[ ! -x "${HOME}/git/getnereus/nereus/scripts/checks/nightly" ]]; then
  echo "nereus-nightly: no ~/git/getnereus/nereus/scripts/checks/nightly, skipped"
else
  mkdir -p "${nereus_nightly_units_directory}"
  for nereus_nightly_unit in nereus-nightly.service nereus-nightly.timer; do
    cp "${nereus_nightly_directory}/${nereus_nightly_unit}" \
      "${nereus_nightly_units_directory}/${nereus_nightly_unit}"
  done
  systemctl --user daemon-reload
  systemctl --user enable --now nereus-nightly.timer
  echo "nightly timer: $(systemctl --user is-active nereus-nightly.timer)"
fi
