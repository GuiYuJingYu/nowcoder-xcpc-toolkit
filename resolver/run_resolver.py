from __future__ import annotations

import ctypes
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Explicit top-level imports so PyInstaller always traces all submodules cleanly
from common import filters as _mod_filters  # noqa: F401
from common import models as _mod_models  # noqa: F401
from common import nowcoder_api as _mod_api  # noqa: F401
from common import sample_data as _mod_sample  # noqa: F401
from resolver import app as _mod_app  # noqa: F401
from resolver import board_canvas as _mod_canvas  # noqa: F401
from resolver import ceremony_art as _mod_art  # noqa: F401
from resolver import engine as _mod_engine  # noqa: F401


def _run_self_test(report_path: str) -> int:
    import json
    from resolver.app import ResolverApp

    out: dict[str, object] = {}
    app = ResolverApp()
    app.update()
    out["window"] = f"{app.winfo_width()}x{app.winfo_height()}"
    out["dock_mapped"] = int(app.dock.winfo_ismapped())
    out["brand_logo_count"] = len(app.board._art.brand_keys)
    out["roster_count"] = len(app.board._roster._entries)

    # Load offline demo, step through, render Splash -> Board -> Award Ceremony
    app.load_demo()
    app.update()
    out["demo_teams"] = len(app.engine.teams) if app.engine else 0
    app.board.dismiss_splash()
    app.update()
    app.step_forward()
    app.update()
    app.resolve_all()
    app.update()
    slide_cnt = app.board.start_award_showcase(reverse_order=True, include_tier_intros=True)
    out["award_slides"] = slide_cnt
    for _ in range(min(slide_cnt, 16)):
        app.board.render_frame()
        app.update()
        app.board.award_next()
    app.board.stop_award_showcase()
    app.update()

    app.board.stop_loop()
    app.destroy()

    Path(report_path).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        if len(sys.argv) >= 2 and sys.argv[1] == "--self-test":
            rpt = sys.argv[2] if len(sys.argv) >= 3 else "self_test_report.json"
            sys.exit(_run_self_test(rpt))

        from resolver.app import ResolverApp

        app = ResolverApp()
        app.mainloop()
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        err_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
        try:
            (err_dir / "resolver_crash.log").write_text(tb, encoding="utf-8")
        except Exception:
            pass
        if len(sys.argv) >= 3 and sys.argv[1] == "--self-test":
            try:
                Path(sys.argv[2]).write_text("CRASH:\n" + tb, encoding="utf-8")
            except Exception:
                pass
        raise


if __name__ == "__main__":
    main()
