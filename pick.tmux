#!/usr/bin/env bash
# pick.tmux - TPM plugin entry point

CURRENT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Default key binding
default_key="u"
key_binding=$(tmux show-option -gqv @pick-key)
key_binding=${key_binding:-$default_key}

# @pick-config is optional; if unset Python falls back to ~/.config/tmux-pick.toml
# then to the bundled default config
config_path=$(tmux show-option -gqv @pick-config)
# display-popup, not run-shell: run-shell gives the command no controlling
# terminal, so fzf (invoked by $CURRENT_DIR/tmux-pick) hangs forever instead
# of rendering. -B suppresses tmux's own border since tmux-pick's own fzf
# call draws one; -EE closes the popup on success but keeps it open on
# failure so the error can be read (Escape dismisses it).
if [[ -n "$config_path" ]]; then
	tmux bind-key "$key_binding" display-popup -B -EE -w 80% -h 80% "PATTERN_CONFIG='$config_path' $CURRENT_DIR/tmux-pick"
else
	tmux bind-key "$key_binding" display-popup -B -EE -w 80% -h 80% "$CURRENT_DIR/tmux-pick"
fi
