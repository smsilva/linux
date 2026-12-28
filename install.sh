#!/bin/bash
scripts_location="${PWD}/scripts"
user_scripts_location="${HOME}/.scripts"
current_username="${USER##*\\}"

bash_aliases_file="${HOME}/.bash_aliases"
bash_config_file="${HOME}/.bash_config"
bash_functions_file="${HOME}/.bash_functions"

git_global_templates="${HOME}/.git-templates"
claude_global_md_file="${HOME}/.claude/CLAUDE.md"
claude_settings_file="${HOME}/.claude/settings.json"
claude_statusline_file="${HOME}/.claude/statusline.sh"
claude_skills_dir="${HOME}/.claude/skills"
claude_agents_dir="${HOME}/.claude/agents"
claude_rules_dir="${HOME}/.claude/rules"

chmod +x ${scripts_location}/*

if [[ ! -e "${user_scripts_location}" ]]; then
  ln --symbolic "${scripts_location}/bin/" "${user_scripts_location}" &> /dev/null
fi

if [[ ! -e "${git_global_templates}" ]]; then
  ln --symbolic "${scripts_location}/git" "${git_global_templates}"

  git config --global init.templatedir "${git_global_templates}"
fi

mkdir --parents "${HOME}/.claude"

[[ -f "${claude_global_md_file}" ]] && rm "${claude_global_md_file}"

if [[ ! -e "${claude_global_md_file}" ]]; then
  ln --symbolic "${PWD}/claude/CLAUDE.md" "${claude_global_md_file}" &> /dev/null
fi

# A plain file, which keeps what only this machine holds (its own env) and gets the repository's entries it lacks, but on
# a machine where `claude-settings-sync link` was run (claude/settings-sync/README.md)
if [[ -L "${claude_settings_file}" && ! -e "${XDG_STATE_HOME:-${HOME}/.local/state}/claude-settings-sync/linked" ]]; then
  cp --remove-destination "$(realpath "${claude_settings_file}")" "${claude_settings_file}"
fi

"${scripts_location}/bin/claude-settings-sync" sync

[[ -f "${claude_statusline_file}" ]] && rm "${claude_statusline_file}"

if [[ ! -e "${claude_statusline_file}" ]]; then
  ln --symbolic "${PWD}/scripts/bin/claude-status-line" "${claude_statusline_file}" &> /dev/null
fi

[[ -d "${claude_skills_dir}" ]] && rm --recursive --force "${claude_skills_dir}"

if [[ ! -e "${claude_skills_dir}" ]]; then
  ln --symbolic "${PWD}/claude/skills" "${claude_skills_dir}" &> /dev/null
fi

[[ -d "${claude_agents_dir}" ]] && rm --recursive --force "${claude_agents_dir}"

if [[ ! -e "${claude_agents_dir}" ]]; then
  ln --symbolic "${PWD}/claude/agents" "${claude_agents_dir}" &> /dev/null
fi

[[ -d "${claude_rules_dir}" ]] && rm --recursive --force "${claude_rules_dir}"

if [[ ! -e "${claude_rules_dir}" ]]; then
  ln --symbolic "${PWD}/claude/rules" "${claude_rules_dir}" &> /dev/null
fi

if [[ ! -e "${bash_aliases_file}" ]]; then
  ln --symbolic "${scripts_location}/bash_aliases" "${bash_aliases_file}" &> /dev/null
fi

if [[ ! -e "${bash_config_file}" ]]; then
  ln --symbolic "${scripts_location}/bash_config" "${bash_config_file}" &> /dev/null
fi

if [[ ! -e "${bash_functions_file}" ]]; then
  ln --symbolic "${scripts_location}/bash_functions" "${bash_functions_file}" &> /dev/null
fi

if ! grep --quiet --extended-regexp ".bash_config" "${HOME}/.bashrc"; then
  cat <<EOF >> ~/.bashrc

if [[ -f ~/.bash_config ]]; then
  . ~/.bash_config
fi
EOF
fi

# US International keyboard to work with cedilla
if ! grep --quiet --extended-regexp "GTK_IM_MODULE=cedilla" /etc/environment; then
  echo "export GTK_IM_MODULE=cedilla" | sudo tee --append /etc/environment
fi

if ! grep --quiet --extended-regexp "QT_IM_MODULE=cedilla" /etc/environment; then
  echo "export QT_IM_MODULE=cedilla" | sudo tee --append /etc/environment
fi

if [[ ! -f "${HOME}/.XCompose" ]]; then
  cat <<EOF > "${HOME}/.XCompose"
# UTF-8 (Unicode) compose sequences

# Overrides C acute with Ccedilla:
<dead_acute> <C> : "Ç" "Ccedilla"
<dead_acute> <c> : "ç" "ccedilla"
EOF
fi

mkdir --parents ${HOME}/bin

source ${HOME}/.bashrc

scripts/sudoers/setup.sh "${current_username?}"
scripts/vscode/install.sh
scripts/utilities/install.sh

# Closing the laptop lid does nothing (only on machines with a lid)
if compgen -G "/proc/acpi/button/lid/*" > /dev/null; then
  scripts/bin/lid-close-ignore
fi

source ${HOME}/.bashrc

echo "Done"
