"""Bind installed smoke evidence to the exact signed package, archive and source."""
import json
import re
from pathlib import Path

from scripts.release_archive import sha256
from scripts.windows_smoke import PREVIOUS_SHA256

CHECKS = frozenset("""
    offline_video_only offline_multitrack bundled_tools deno_eval offline_audio_video
    mp3_conversion download_archive_replay full_tk_application install_from_zip
    upgrade_preserves_settings uninstall_preserves_media upgrade_from_1511
    gui_publisher_google_client gui_google_loopback gui_google_refresh gui_delete_linked_profile gui_studio_offer_offline
    repair_preserves_profiles reinstall_resets_profiles archive_preserved
    upgrade_preserves_account reinstall_revokes_account
    gui_pending_permissions gui_linked_permissions gui_guest_isolation gui_channel_identity gui_browser_preferences
    cli_json mcp_legacy_stdio mcp_stateless_stdio mcp_eof gui_save_reload_default gui_independent_windows
""".split())


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate evidence field.")
    return data


def check_smoke(folder: Path, metadata: dict, state: dict, version: str):
    report = folder.parent / f"{folder.name}-smoke.json"
    if not report.is_file() or report.is_symlink() or report.stat().st_size > 1_000_000:
        raise ValueError("Missing or invalid installed smoke report.")
    data = json.loads(report.read_bytes(), object_pairs_hook=unique)
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise ValueError("Installed smoke did not succeed.")
    if (metadata.get("public_google_desktop_client") is not True or
            metadata.get("google_audience") not in ("testing", "production") or
            data.get("google_audience") != metadata["google_audience"]):
        raise ValueError("Installed Google sign-in does not match the release.")
    if (metadata.get("source_dirty") is not False or state.get("source_dirty") is not False or
            not re.fullmatch("[0-9a-f]{40}", str(state.get("source_commit"))) or
            metadata.get("version") != version or metadata.get("source_commit") != state["source_commit"]):
        raise ValueError("The package does not match the clean checkout.")
    expected = dict(version=version, source_commit=state["source_commit"],
                    archive_sha256=sha256(folder.parent / (folder.name + ".zip")),
                    installed_exe_sha256=sha256(folder / "app" / "YTDownloader.exe"),
                    previous_archive_sha256=PREVIOUS_SHA256, previous_version="1.5.11")
    checks = data.get("checks")
    if (any(data.get(k) != v for k, v in expected.items()) or
            not re.fullmatch("[0-9a-f]{64}", str(data.get("previous_exe_sha256"))) or
            data["previous_exe_sha256"] == expected["installed_exe_sha256"] or
            not isinstance(checks, list) or not all(isinstance(s, str) for s in checks) or
            len(checks) != len(set(checks)) or not CHECKS.issubset(checks)):
        raise ValueError("Incomplete or unrelated installed smoke report.")
    return data
