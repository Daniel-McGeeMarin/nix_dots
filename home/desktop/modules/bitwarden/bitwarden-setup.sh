printf '\033[1;36m=== Bitwarden (rbw) First-Time Setup ===\033[0m\n\n'
printf 'Current rbw configuration:\n'
rbw config show || true
printf '\n'

printf '\033[1mNote:\033[0m To change your Bitwarden email or server URL, edit rbw.email in ~/nixos/local.nix\n'
printf 'and run: home-manager switch --flake ~/nixos#XiaNix --impure\n\n'

printf '\033[1;33mStep 1: Register this device with Bitwarden (API key)\033[0m\n'
printf 'If prompted for client_id and client_secret, grab your Personal API Key from:\n'
printf '  https://vault.bitwarden.com/#/settings/security/security-keys\n'
printf '(View API Key -> copy client_id and client_secret)\n\n'

# Run register/login with TTY pinentry inside the setup terminal so API key
# entry and 2FA stay cleanly in one window.
if ! env -u WAYLAND_DISPLAY -u DISPLAY rbw register; then
  printf '\n\033[33m(If already registered, continuing to login...)\033[0m\n'
fi

printf '\n\033[1;33mStep 2: Log in & sync your Bitwarden vault\033[0m\n'
env -u WAYLAND_DISPLAY -u DISPLAY rbw login
rbw sync

count=$(rbw list | wc -l | tr -d ' ')
printf '\n\033[1;32mReady! Synced %s vault entries.\033[0m\n' "$count"
printf 'Press \033[1mSUPER+SHIFT+P\033[0m anywhere on Hyprland to open your Bitwarden overlay.\n\n'
read -rp 'Press Enter to close...' _
