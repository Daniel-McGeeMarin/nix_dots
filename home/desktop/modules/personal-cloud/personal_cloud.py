#!/usr/bin/env python3
"""Personal zero-knowledge Google Drive vault (rclone crypt) + daily restic backup.

Everything runs strictly on the local machine:
- Heavy/cold personal files live encrypted on Google Drive (`gdrive:vault`) and
  mount on demand at `~/Cloud` (0 bytes stored locally until opened).
- Small critical local state (SSH/GPG keys, Signal backups, nixos/local.nix) is
  backed up daily to `rclone:gdrive:backups/personal` with restic encryption.
- Recovery secrets (`rclone.conf`, plain crypt password/salt for browser tools
  like S3Drive, and the restic password) are stored in a single Bitwarden entry
  via `rbw`, so a fresh NixOS laptop restores with one command.
"""

from __future__ import annotations

import argparse
import configparser
import fcntl
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

CFG_ENV = "PERSONAL_CLOUD_CONFIG_JSON"


def load_cfg() -> dict:
    raw = os.environ.get(CFG_ENV)
    if not raw:
        raise SystemExit(f"Missing {CFG_ENV} environment variable.")
    return json.loads(raw)


def runtime_dir() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "/dev/shm")
    base.mkdir(parents=True, exist_ok=True)
    return base


def config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "personal-cloud"


def rclone_conf_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "rclone" / "rclone.conf"


def restic_pw_path() -> Path:
    return config_dir() / "restic-password"


def enabled_marker() -> Path:
    return config_dir() / "enabled"


def write_secret_file(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.name in ("personal-cloud", "rclone"):
        os.chmod(path.parent, 0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        os.chmod(tmp_name, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def encode_bundle_note(
    rclone_conf: str,
    crypt_password: str,
    crypt_salt: str,
    account_email: str,
    vault_subdir: str,
    backup_subdir: str,
) -> str:
    payload = {
        "schema": 1,
        "account_email": account_email,
        "vault_subdir": vault_subdir,
        "backup_subdir": backup_subdir,
        "crypt_password": crypt_password,
        "crypt_salt": crypt_salt,
        "rclone_conf": rclone_conf,
    }
    return (
        "# Managed by personal-cloud-setup (do not edit JSON below manually)\n"
        f"# Account: {account_email}\n"
        "# S3Drive / browser access: connect Google Drive via OAuth, select folder "
        f"'{vault_subdir}',\n"
        "# enable rclone crypt (standard filenames), and paste crypt_password + crypt_salt.\n"
        "---BEGIN PERSONAL-CLOUD-BUNDLE---\n"
        + json.dumps(payload, indent=2)
        + "\n---END PERSONAL-CLOUD-BUNDLE---\n"
    )


def decode_bundle_note(notes: str) -> dict:
    start_marker = "---BEGIN PERSONAL-CLOUD-BUNDLE---"
    end_marker = "---END PERSONAL-CLOUD-BUNDLE---"
    s = notes.find(start_marker)
    e = notes.find(end_marker)
    if s == -1 or e == -1 or e <= s:
        raise ValueError("Bitwarden note does not contain a PERSONAL-CLOUD-BUNDLE block.")
    raw_json = notes[s + len(start_marker) : e].strip()
    data = json.loads(raw_json)
    for req in ("rclone_conf", "crypt_password", "crypt_salt"):
        if not data.get(req):
            raise ValueError(f"Recovery bundle missing required field: {req}")
    return data


def rbw_env_tty() -> dict[str, str]:
    # Strip Wayland/X11 vars so interactive terminal setup uses TTY pinentry cleanly.
    env = dict(os.environ)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    return env


def rbw_save_entry(name: str, user: str, restic_pw: str, notes: str) -> None:
    content = f"{restic_pw}\n{notes}"
    with tempfile.TemporaryDirectory(prefix="pcloud-rbw-", dir=str(runtime_dir())) as tmp:
        payload_path = Path(tmp) / "payload"
        editor_path = Path(tmp) / "editor.sh"
        payload_path.write_text(content, encoding="utf-8")
        os.chmod(payload_path, 0o600)
        editor_path.write_text(f'#!/bin/sh\ncp "{payload_path}" "$1"\n', encoding="utf-8")
        os.chmod(editor_path, 0o700)
        env = dict(rbw_env_tty(), EDITOR=str(editor_path), VISUAL=str(editor_path))

        exists = subprocess.run(
            ["rbw", "get", "--raw", name, user],
            capture_output=True,
            text=True,
            env=rbw_env_tty(),
        )
        cmd = ["rbw", "edit", name, user] if exists.returncode == 0 else ["rbw", "add", name, user]
        res = subprocess.run(cmd, env=env)
        if res.returncode != 0:
            raise RuntimeError(f"`{' '.join(cmd)}` failed with exit code {res.returncode}")
    subprocess.run(["rbw", "sync"], env=rbw_env_tty(), check=False)


def rbw_load_entry(name: str, user: str) -> tuple[str, dict]:
    try:
        subprocess.run(["rbw", "unlock"], env=rbw_env_tty(), check=True)
        subprocess.run(["rbw", "sync"], env=rbw_env_tty(), check=True)
    except subprocess.CalledProcessError as exc:
        raise SystemExit(
            "Bitwarden (rbw) is not logged in or unlocked yet.\n"
            "Run `bitwarden-setup` first, then re-run `personal-cloud-restore`."
        ) from exc
    res = subprocess.run(
        ["rbw", "get", "--raw", name, user],
        capture_output=True,
        text=True,
        env=rbw_env_tty(),
    )
    if res.returncode != 0:
        # Retry without user filter in case entry was renamed/moved manually.
        res = subprocess.run(
            ["rbw", "get", "--raw", name],
            capture_output=True,
            text=True,
            env=rbw_env_tty(),
        )
    if res.returncode != 0:
        raise RuntimeError(
            f"Could not find Bitwarden entry '{name}' ({user}): {res.stderr.strip()}"
        )
    obj = json.loads(res.stdout)
    restic_pw = (obj.get("data") or {}).get("password") or ""
    notes = obj.get("notes") or ""
    if not restic_pw:
        raise RuntimeError(f"Bitwarden entry '{name}' has an empty password (restic key).")
    bundle = decode_bundle_note(notes)
    return restic_pw.strip(), bundle


def rclone_obscure(secret: str) -> str:
    return subprocess.check_output(["rclone", "obscure", secret], text=True).strip()


def rclone_reveal(obscured: str) -> str:
    return subprocess.check_output(["rclone", "reveal", obscured], text=True).strip()


def has_remote(conf_path: Path, name: str) -> bool:
    if not conf_path.is_file():
        return False
    cp = configparser.RawConfigParser()
    cp.read(conf_path, encoding="utf-8")
    return cp.has_section(name)


def restic_env(cfg: dict) -> dict[str, str]:
    repo = f"rclone:{cfg['remoteName']}:{cfg['backupSubdir']}"
    return dict(
        os.environ,
        RESTIC_REPOSITORY=repo,
        RESTIC_PASSWORD_FILE=str(restic_pw_path()),
        RCLONE_CONFIG=str(rclone_conf_path()),
    )


def ensure_restic_repo(cfg: dict) -> None:
    env = restic_env(cfg)
    chk = subprocess.run(["restic", "cat", "config"], env=env, capture_output=True, text=True)
    if chk.returncode == 0:
        print(f"Restic repo already initialized at {env['RESTIC_REPOSITORY']}.")
        return
    print(f"Initializing encrypted restic repo at {env['RESTIC_REPOSITORY']}...")
    subprocess.run(["restic", "init"], env=env, check=True)


def cmd_setup(cfg: dict, _args: argparse.Namespace) -> int:
    account = cfg["accountEmail"]
    remote = cfg["remoteName"]
    crypt_remote = cfg["cryptRemoteName"]
    vault_subdir = cfg["vaultSubdir"]
    backup_subdir = cfg["backupSubdir"]
    bw_entry = cfg["bitwardenEntry"]
    conf = rclone_conf_path()
    pw_file = restic_pw_path()

    print("=== Personal Zero-Knowledge Cloud Setup ===")
    print(f"Google account : {account}")
    print(f"Mount point    : {cfg['mountPoint']}  ->  {remote}:{vault_subdir} (rclone crypt)")
    print(f"Daily backup   : {remote}:{backup_subdir} (restic AES-256)")
    print(f"Bitwarden item : {bw_entry}\n")

    # 1. Google Drive OAuth remote
    if has_remote(conf, remote):
        print(f"[1/5] rclone remote [{remote}] already exists in {conf}; keeping it.")
    else:
        print(f"[1/5] Linking Google Drive for {account} via OAuth...")
        print("      Your browser will open — sign in with your PERSONAL account:")
        print(f"      >>> {account} <<<\n")
        conf.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(conf.parent, 0o700)
        subprocess.run(
            ["rclone", "config", "create", remote, "drive", "scope=drive"],
            check=True,
        )
        os.chmod(conf, 0o600)

    # 2. Encrypted crypt wrapper remote
    crypt_pw = ""
    crypt_salt = ""
    if has_remote(conf, crypt_remote):
        print(f"[2/5] Encrypted remote [{crypt_remote}] already exists; reading keys.")
        cp = configparser.RawConfigParser()
        cp.read(conf, encoding="utf-8")
        crypt_pw = rclone_reveal(cp.get(crypt_remote, "password"))
        crypt_salt = rclone_reveal(cp.get(crypt_remote, "password2"))
    else:
        print(f"[2/5] Creating zero-knowledge crypt remote [{crypt_remote}] -> {remote}:{vault_subdir}...")
        crypt_pw = secrets.token_urlsafe(32)
        crypt_salt = secrets.token_urlsafe(32)
        subprocess.run(
            [
                "rclone",
                "config",
                "create",
                crypt_remote,
                "crypt",
                "--obscure",
                f"remote={remote}:{vault_subdir}",
                "filename_encryption=standard",
                "directory_name_encryption=true",
                f"password={crypt_pw}",
                f"password2={crypt_salt}",
            ],
            check=True,
        )
        os.chmod(conf, 0o600)
        # Ensure the vault root directory exists on Google Drive
        subprocess.run(["rclone", "mkdir", f"{remote}:{vault_subdir}"], check=True)

    # 3. Restic backup password & repository
    if pw_file.is_file() and pw_file.read_text(encoding="utf-8").strip():
        restic_pw = pw_file.read_text(encoding="utf-8").strip()
        print(f"[3/5] Existing restic password found at {pw_file}.")
    else:
        restic_pw = secrets.token_urlsafe(32)
        write_secret_file(pw_file, restic_pw + "\n", mode=0o600)
        print(f"[3/5] Generated 256-bit restic backup key at {pw_file}.")

    ensure_restic_repo(cfg)

    # 4. Save complete recovery bundle to Bitwarden via rbw
    print(f"[4/5] Saving recovery bundle to Bitwarden ('{bw_entry}')...")
    notes = encode_bundle_note(
        rclone_conf=conf.read_text(encoding="utf-8"),
        crypt_password=crypt_pw,
        crypt_salt=crypt_salt,
        account_email=account,
        vault_subdir=vault_subdir,
        backup_subdir=backup_subdir,
    )
    try:
        subprocess.run(["rbw", "unlock"], env=rbw_env_tty(), check=True)
        rbw_save_entry(bw_entry, account, restic_pw, notes)
        print("      Saved to Bitwarden and synced! Any new NixOS box can now run `personal-cloud-restore`.")
    except Exception as exc:
        print(f"      WARNING: Could not save to Bitwarden automatically ({exc}).")
        print("      Run `bitwarden-setup` and then re-run `personal-cloud-setup` to back up your keys.")

    # 5. Mark enabled and start systemd user mount + daily backup timer
    write_secret_file(enabled_marker(), "enabled\n", mode=0o600)
    print(f"[5/5] Starting ~/Cloud mount and enabling daily backup timer...")
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "restart", "personal-cloud-mount.service"], check=True)
    subprocess.run(["systemctl", "--user", "start", "personal-cloud-backup.timer"], check=False)

    print("\nAll set!")
    print(f"  - Encrypted drive mounted at : {cfg['mountPoint']}")
    print(f"  - Run your first backup now  : personal-cloud-backup")
    print(f"  - Local open-source web UI   : personal-cloud-web")
    print(f"  - Browser access anywhere    : https://web.s3drive.app (rclone crypt keys saved in Bitwarden)")
    return 0


def cmd_restore(cfg: dict, args: argparse.Namespace) -> int:
    account = cfg["accountEmail"]
    bw_entry = cfg["bitwardenEntry"]
    print(f"=== Restoring Personal Cloud from Bitwarden ('{bw_entry}') ===")
    restic_pw, bundle = rbw_load_entry(bw_entry, account)

    write_secret_file(rclone_conf_path(), bundle["rclone_conf"], mode=0o600)
    write_secret_file(restic_pw_path(), restic_pw + "\n", mode=0o600)
    write_secret_file(enabled_marker(), "enabled\n", mode=0o600)
    print(f"Restored {rclone_conf_path()} and {restic_pw_path()} (mode 0600).")

    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "--user", "restart", "personal-cloud-mount.service"], check=True)
    subprocess.run(["systemctl", "--user", "start", "personal-cloud-backup.timer"], check=False)
    print(f"Mounted encrypted Google Drive at {cfg['mountPoint']} (on-demand, 0 GB local until opened).")

    env = restic_env(cfg)
    print("\nAvailable restic snapshots:")
    snaps = subprocess.run(["restic", "snapshots", "--compact"], env=env)
    if snaps.returncode != 0:
        print("No restic snapshots found yet (or repo unreachable).")
        return 0

    do_restore = args.files
    if not do_restore and not args.mount_only and sys.stdin.isatty():
        target_desc = args.target or str(Path.home())
        ans = input(f"\nRestore latest snapshot files into {target_desc}? [y/N] ").strip().lower()
        do_restore = ans in ("y", "yes")

    if not do_restore:
        print("\nSkipped local file restore. Re-run with `personal-cloud-restore --files` when ready.")
        return 0

    target = Path(args.target) if args.target else Path.home()
    target.mkdir(parents=True, exist_ok=True)
    print(f"Restoring snapshot '{args.snapshot}' into {target}...")
    subprocess.run(
        ["restic", "restore", args.snapshot, "--target", str(target)],
        env=env,
        check=True,
    )

    # Ensure strict permissions on restored SSH/GPG directories if restored into $HOME
    if target.resolve() == Path.home().resolve():
        ssh_dir = Path.home() / ".ssh"
        if ssh_dir.is_dir():
            os.chmod(ssh_dir, 0o700)
            for item in ssh_dir.iterdir():
                if item.is_file() and not item.name.endswith(".pub") and item.name not in ("known_hosts", "config"):
                    os.chmod(item, 0o600)
        gnupg_dir = Path.home() / ".gnupg"
        if gnupg_dir.is_dir():
            os.chmod(gnupg_dir, 0o700)

    print("Restore complete!")
    return 0


def cmd_backup(cfg: dict, args: argparse.Namespace) -> int:
    if not rclone_conf_path().is_file() or not restic_pw_path().is_file():
        print("Personal cloud not configured yet; run `personal-cloud-setup` or `personal-cloud-restore`.")
        return 0

    env = restic_env(cfg)
    sub = args.action or "run"

    if sub == "snapshots":
        return subprocess.run(["restic", "snapshots"], env=env).returncode
    if sub == "ls":
        snap = args.extra[0] if args.extra else "latest"
        return subprocess.run(["restic", "ls", snap], env=env).returncode
    if sub == "check":
        return subprocess.run(["restic", "check"], env=env).returncode
    if sub != "run":
        raise SystemExit(f"Unknown backup action: {sub}")

    lock_path = runtime_dir() / "personal-cloud-backup.lock"
    with lock_path.open("w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another personal-cloud-backup is already running; skipping.")
            return 0

        home = Path.home()
        existing = []
        missing = []
        for rel in cfg["backupPaths"]:
            p = (home / rel) if not Path(rel).is_absolute() else Path(rel)
            if p.exists():
                existing.append(rel if not Path(rel).is_absolute() else str(p))
            else:
                missing.append(rel)

        if not existing:
            print("No configured backupPaths exist yet; nothing to back up.")
            return 0

        if missing:
            print(f"Skipping non-existent paths: {', '.join(missing)}")

        # Run from $HOME with relative paths so `restic restore --target $HOME` lands cleanly
        # even if the username/home path changes on a future machine.
        cmd = [
            "restic",
            "backup",
            "--one-file-system",
            "--tag",
            "personal-cloud",
        ]
        for pat in cfg["backupExcludes"]:
            cmd.extend(["--exclude", pat])
        cmd.extend(existing)

        print(f"Backing up {len(existing)} path(s) to {env['RESTIC_REPOSITORY']}: {', '.join(existing)}")
        subprocess.run(cmd, cwd=str(home), env=env, check=True)

        print("Applying retention policy (7 daily, 4 weekly, 6 monthly)...")
        subprocess.run(
            [
                "restic",
                "forget",
                "--tag",
                "personal-cloud",
                "--keep-daily",
                "7",
                "--keep-weekly",
                "4",
                "--keep-monthly",
                "6",
                "--prune",
            ],
            env=env,
            check=True,
        )
    return 0


def cmd_status(cfg: dict, _args: argparse.Namespace) -> int:
    mp = Path(cfg["mountPoint"])
    mounted = os.path.ismount(mp)
    print(f"Mount point    : {mp} ({'MOUNTED' if mounted else 'not mounted'})")
    print(f"rclone.conf    : {rclone_conf_path()} ({'present' if rclone_conf_path().is_file() else 'missing'})")
    print(f"restic key     : {restic_pw_path()} ({'present' if restic_pw_path().is_file() else 'missing'})")
    print(f"Backup paths   :")
    home = Path.home()
    for rel in cfg["backupPaths"]:
        p = home / rel
        state = "exists" if p.exists() else "missing"
        print(f"  - ~/{rel} ({state})")
    subprocess.run(
        [
            "systemctl",
            "--user",
            "status",
            "--no-pager",
            "personal-cloud-mount.service",
            "personal-cloud-backup.timer",
        ],
        check=False,
    )
    return 0


def cmd_web(cfg: dict, args: argparse.Namespace) -> int:
    mp = Path(cfg["mountPoint"])
    if not os.path.ismount(mp):
        print(f"ERROR: {mp} is not mounted. Run `personal-cloud-setup` or `systemctl --user start personal-cloud-mount.service` first.")
        return 1
    port = str(args.port)
    url = f"http://127.0.0.1:{port}"
    print(f"Serving {mp} strictly on {url} (loopback only, Ctrl-C to stop)...")
    if not args.no_open and shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.execvp(
        "copyparty",
        [
            "copyparty",
            "-i",
            "127.0.0.1",
            "-p",
            port,
            "-v",
            f"{mp}::A",
            "-q",
        ],
    )
    return 0


def main() -> int:
    cfg = load_cfg()
    parser = argparse.ArgumentParser(prog="personal-cloud")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("setup", help="First-time OAuth + crypt + restic + Bitwarden setup")

    p_res = sub.add_parser("restore", help="Restore config, mount ~/Cloud, and optionally restore backup files")
    p_res.add_argument("--files", action="store_true", help="Restore latest restic snapshot without prompting")
    p_res.add_argument("--mount-only", action="store_true", help="Only restore keys and mount ~/Cloud")
    p_res.add_argument("--snapshot", default="latest", help="Snapshot ID to restore (default: latest)")
    p_res.add_argument("--target", default=None, help="Restore destination directory (default: $HOME)")

    p_bak = sub.add_parser("backup", help="Run or inspect encrypted restic backups")
    p_bak.add_argument("action", nargs="?", default="run", choices=["run", "snapshots", "ls", "check"])
    p_bak.add_argument("extra", nargs="*")

    sub.add_parser("status", help="Show mount, backup, and timer status")

    p_web = sub.add_parser("web", help="Open loopback-only Copyparty web gallery over ~/Cloud")
    p_web.add_argument("--port", type=int, default=3923)
    p_web.add_argument("--no-open", action="store_true")

    args = parser.parse_args()
    dispatch = {
        "setup": cmd_setup,
        "restore": cmd_restore,
        "backup": cmd_backup,
        "status": cmd_status,
        "web": cmd_web,
    }
    return dispatch[args.cmd](cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
