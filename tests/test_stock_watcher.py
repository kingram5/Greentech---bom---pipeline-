from pathlib import Path
import time

from greentech_portal_automation.stock import StockSnapshot, StockWatcher


def test_stock_watcher_reloads_on_mtime(tmp_path: Path):
    path = tmp_path / "latest.xlsx"
    path.write_bytes(b"v1")
    calls: list[str] = []

    def loader(p: Path) -> StockSnapshot:
        calls.append(p.name)
        return StockSnapshot(path=p, mtime=p.stat().st_mtime, quantities={"ABC": len(calls)})

    watcher = StockWatcher(path, loader=loader)
    first = watcher.poll()
    assert first is not None
    assert first.available("ABC") == 1
    path.write_bytes(b"v2")
    time.sleep(0.01)
    path.touch()
    second = watcher.poll()
    assert second is not None
    assert second.available("ABC") == 2
