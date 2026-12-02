#!/usr/bin/env python3
"""Unit tests for vault_overlay.py and pinentry_vault.py."""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pinentry_vault
import vault_overlay


class PinentryTests(unittest.TestCase):
    def test_assuan_escape_roundtrip(self) -> None:
        raw = b"p@ss%100\nline2\r"
        escaped = pinentry_vault.assuan_escape(raw)
        self.assertEqual(escaped, b"p@ss%25100%0Aline2%0D")
        self.assertEqual(pinentry_vault.assuan_unescape(escaped.decode()), raw.decode())

    def test_inline_socket_protocol(self) -> None:
        secret_in = "s3cr3t%with\nnewline!"
        with tempfile.TemporaryDirectory(prefix="test-pin-") as tmp:
            addr = f"{tmp}/sock"
            server = socket.socket(socket.AF_UNIX)
            server.bind(addr)
            os.chmod(addr, 0o600)
            server.listen(1)

            def serve() -> None:
                conn, _ = server.accept()
                with conn:
                    conn.sendall(secret_in.encode("utf-8"))
                server.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()

            env = dict(os.environ, PINENTRY_USER_DATA=f"rofi-vault:{addr}")
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve().parent / "pinentry_vault.py")],
                input="SETDESC Unlock vault\nGETPIN\nBYE\n",
                text=True,
                capture_output=True,
                env=env,
                check=True,
            )
            t.join(timeout=2)
            self.assertIn("OK Pleased to meet you", proc.stdout)
            self.assertIn("D s3cr3t%25with%0Anewline!", proc.stdout)

    def test_inline_socket_accepts_graphide_prefix(self) -> None:
        with tempfile.TemporaryDirectory(prefix="test-gpin-") as tmp:
            addr = f"{tmp}/sock"
            server = socket.socket(socket.AF_UNIX)
            server.bind(addr)
            os.chmod(addr, 0o600)
            server.listen(1)

            def serve() -> None:
                conn, _ = server.accept()
                with conn:
                    conn.sendall(b"graphide-secret")
                server.close()

            t = threading.Thread(target=serve, daemon=True)
            t.start()

            env = dict(os.environ, PINENTRY_USER_DATA=f"graphide-vault:{addr}")
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve().parent / "pinentry_vault.py")],
                input="GETPIN\n",
                text=True,
                capture_output=True,
                env=env,
                check=True,
            )
            t.join(timeout=2)
            self.assertIn("D graphide-secret", proc.stdout)

    def test_inline_socket_rejects_after_seterror(self) -> None:
        env = dict(os.environ, PINENTRY_USER_DATA="rofi-vault:/nonexistent")
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent / "pinentry_vault.py")],
            input="SETERROR Bad passphrase\nGETPIN\n",
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        self.assertIn("ERR 83886179", proc.stdout)


class VaultOverlayTests(unittest.TestCase):
    def test_parse_rbw_list(self) -> None:
        sample = "\n".join(
            [
                "11111111-2222-3333-4444-555555555555\tGitHub\txia@example.com\tWork",
                "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\tAWS Root\troot@example.com",
                "not-a-uuid\tSkipMe\tuser",
            ]
        )
        rows = vault_overlay.parse_rbw_list(sample)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].name, "GitHub")
        self.assertEqual(rows[0].username, "xia@example.com")
        self.assertEqual(rows[0].folder, "Work")
        self.assertEqual(rows[1].folder, "")

    def test_frecency_sorting(self) -> None:
        r1 = vault_overlay.VaultRow("11111111-1111-1111-1111-111111111111", "Alpha", "u1", "")
        r2 = vault_overlay.VaultRow("22222222-2222-2222-2222-222222222222", "Zeta", "u2", "")
        now = vault_overlay.time.time()
        frec = {r2.entry_id: {"weight": 3.0, "last": now}}
        ordered = vault_overlay.sort_rows_by_frecency([r1, r2], frec)
        self.assertEqual(ordered[0].entry_id, r2.entry_id)

    def test_build_entry_actions_login(self) -> None:
        raw = {
            "data": {
                "username": "dan@example.com",
                "password": "-secret-password!",
                "totp": "otpauth://totp/test",
                "uris": [{"uri": "https://github.com"}],
            },
            "notes": "recovery note",
            "fields": [{"name": "API Key", "value": "xyz", "type": "hidden"}],
        }
        actions = vault_overlay.build_entry_actions(raw, "11111111-2222-3333-4444-555555555555")
        kinds = [a.kind for a in actions]
        self.assertEqual(kinds[0], "type_password")
        self.assertIn("autotype", kinds)
        self.assertIn("type_totp", kinds)
        self.assertIn("copy_secret", kinds)
        self.assertIn("copy_totp", kinds)
        self.assertIn("open_url", kinds)
        self.assertIn("edit", kinds)
        self.assertIn("delete", kinds)

    def test_build_entry_actions_card(self) -> None:
        raw = {
            "data": {
                "cardholder_name": "Dan",
                "number": "4111111111111111",
                "exp_month": "12",
                "exp_year": "2030",
                "code": "123",
            },
            "notes": "",
            "fields": [],
        }
        actions = vault_overlay.build_entry_actions(raw, "11111111-2222-3333-4444-555555555555")
        labels = [a.label for a in actions]
        self.assertTrue(any("Card number" in lbl for lbl in labels))
        self.assertTrue(any("CVV" in lbl for lbl in labels))

    def test_theme_generation_from_caelestia_scheme(self) -> None:
        pal = vault_overlay.load_palette()
        rasi = vault_overlay.build_rofi_theme(pal, width_px=720, lines=10)
        self.assertIn("window {", rasi)
        self.assertIn("width: 720px;", rasi)
        self.assertIn("lines: 10;", rasi)
        self.assertIn(pal.accent, rasi)

    def test_sanitize_actions_never_leaks_secrets(self) -> None:
        raw = {
            "data": {
                "username": "dan@example.com",
                "password": "SUPER_SECRET_PASSWORD_123",
                "totp": "otpauth://totp/test",
            },
            "notes": "SECRET_RECOVERY_KEY",
            "fields": [{"name": "API Key", "value": "SECRET_TOKEN", "type": "hidden"}],
        }
        actions = vault_overlay.build_entry_actions(raw, "11111111-2222-3333-4444-555555555555")
        sanitized = json.dumps(vault_overlay.sanitize_actions_for_ui(actions))
        self.assertNotIn("SUPER_SECRET_PASSWORD_123", sanitized)
        self.assertNotIn("SECRET_TOKEN", sanitized)
        self.assertIn("Type password", sanitized)

    def test_api_state_and_generate(self) -> None:
        with mock.patch.object(vault_overlay, "rbw_run") as m_rbw:
            m_rbw.return_value = subprocess.CompletedProcess(["rbw"], 0, stdout="mock-gen-pw\n", stderr="")
            res = vault_overlay.handle_api(["generate", "strong24"])
            self.assertTrue(res["ok"])
            self.assertEqual(res["password"], "mock-gen-pw")

    def test_press_tab_prefers_hyprctl_sendshortcut(self) -> None:
        with (
            mock.patch.object(vault_overlay.time, "sleep") as m_sleep,
            mock.patch.object(vault_overlay.shutil, "which", side_effect=lambda cmd: f"/usr/bin/{cmd}"),
            mock.patch.object(vault_overlay.subprocess, "run") as m_run,
        ):
            m_run.return_value = subprocess.CompletedProcess(
                ["hyprctl", "dispatch", "sendshortcut", ",Tab,"],
                0,
                stdout="ok\n",
                stderr="",
            )
            vault_overlay.press_tab()
            m_sleep.assert_called_once_with(0.05)
            m_run.assert_called_once()
            self.assertEqual(m_run.call_args[0][0], ["hyprctl", "dispatch", "sendshortcut", ",Tab,"])

    def test_press_tab_falls_back_to_wtype_on_non_hyprland_wayland(self) -> None:
        with (
            mock.patch.object(vault_overlay.time, "sleep"),
            mock.patch.object(
                vault_overlay.shutil,
                "which",
                side_effect=lambda cmd: "/usr/bin/wtype" if cmd == "wtype" else None,
            ),
            mock.patch.object(vault_overlay, "active_window_info", return_value={"xwayland": False}),
            mock.patch.object(vault_overlay.subprocess, "run") as m_run,
        ):
            m_run.return_value = subprocess.CompletedProcess(["wtype"], 0)
            vault_overlay.press_tab(settle_secs=0)
            m_run.assert_called_once()
            self.assertEqual(m_run.call_args[0][0], ["wtype", "-s", "20", "-k", "Tab"])

    def test_press_tab_skips_wtype_fallback_for_xwayland(self) -> None:
        with (
            mock.patch.object(vault_overlay.time, "sleep"),
            mock.patch.object(vault_overlay.shutil, "which", side_effect=lambda cmd: f"/usr/bin/{cmd}"),
            mock.patch.object(vault_overlay, "active_window_info", return_value={"xwayland": True}),
            mock.patch.object(vault_overlay.subprocess, "run") as m_run,
        ):
            m_run.return_value = subprocess.CompletedProcess(["hyprctl"], 1, stdout="", stderr="")
            vault_overlay.press_tab(settle_secs=0)
            # Tried hyprctl once, did not invoke wtype on XWayland.
            m_run.assert_called_once()
            self.assertEqual(m_run.call_args[0][0][0], "hyprctl")

    def test_autotype_credentials_order(self) -> None:
        events: list[tuple[str, object]] = []
        with (
            mock.patch.object(
                vault_overlay,
                "type_text_into_window",
                side_effect=lambda text, settle_secs=0.14: events.append(("type", (text, settle_secs))),
            ),
            mock.patch.object(
                vault_overlay,
                "press_tab",
                side_effect=lambda: events.append(("tab", None)),
            ),
        ):
            vault_overlay.autotype_credentials("user@example.com", "pw123", settle_secs=0.18)
            self.assertEqual(
                events,
                [
                    ("type", ("user@example.com", 0.18)),
                    ("tab", None),
                    ("type", ("pw123", 0.08)),
                ],
            )


if __name__ == "__main__":
    unittest.main()
