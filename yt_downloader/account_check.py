"""Use the same isolated transport for local validation and an optional owner-initiated test."""
from __future__ import annotations

import io
from urllib.parse import urlsplit

from . import app_paths
from .contracts import AppError
from .media_probe import engine
from .tool_access import ToolsBusy, tool_access


def check_session(session, *, online=False, check=lambda: None):
    """Local validation is network-free. A cookie count alone cannot identify a signed-in session."""
    try:
        with tool_access(app_paths.APP_DIR, exclusive=False), io.StringIO(session) as text:
            with engine({}, text, check, lambda _: None) as downloader:
                # engine() checks local authentication before yielding.
                if not online:
                    return
                youtube = downloader.get_info_extractor("Youtube")
                with downloader.urlopen("https://www.youtube.com/") as response:
                    if urlsplit(response.url).hostname != "www.youtube.com":
                        raise AppError("UNAVAILABLE")
                    html = response.read(1024 * 1024).decode("utf-8", "replace")
                logged_in = youtube.extract_ytcfg(None, html).get("LOGGED_IN")
                if logged_in is False or not youtube.is_authenticated:
                    raise AppError("AUTH_REQUIRED")
                if logged_in is not True:
                    raise AppError("UNAVAILABLE")
    except ToolsBusy:
        raise AppError("TOOLS_BUSY") from None
    except AppError:
        raise
    except Exception:
        raise AppError("UNAVAILABLE") from None
