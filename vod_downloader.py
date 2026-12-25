#!/usr/bin/env python3
from __future__ import annotations

import sys

from yt_downloader.main import main


if __name__ == "__main__":
    if sys.argv[1:2] == ["--tool-smoke"]:
        from yt_downloader.maintenance import smoke_main
        raise SystemExit(smoke_main())
    if len(sys.argv) == 3 and sys.argv[1] == "--smoke-test":
        from yt_downloader.package_smoke import main as smoke_test
        raise SystemExit(smoke_test(sys.argv[2]))
    if len(sys.argv) > 1:
        from yt_downloader.cli import run
        raise SystemExit(run(sys.argv[1:]))
    main()

