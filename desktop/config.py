"""Configuration management for the Chess Coach Overlay."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    BUNDLE_DIR = APP_DIR

CONFIG_FILE = APP_DIR / "config.json"

BUNDLED_STOCKFISH_PATH = BUNDLE_DIR / "stockfish-windows-x86-64-universal.exe"
EXTERNAL_STOCKFISH_PATH = (
    r"C:\Users\hindi\Downloads\stockfish-windows-x86-64-universal\stockfish"
    r"\stockfish-windows-x86-64-universal.exe"
)


def resolve_default_stockfish() -> str:
    """Prefers bundled Stockfish when running as a single-file executable."""
    if BUNDLED_STOCKFISH_PATH.is_file():
        return str(BUNDLED_STOCKFISH_PATH)
    return EXTERNAL_STOCKFISH_PATH


DEFAULT_STOCKFISH_PATH = resolve_default_stockfish()


@dataclass
class BoardRegion:
    """Calibrated chessboard rectangle in logical and physical coordinates."""

    left: int
    top: int
    width: int
    height: int
    phys_left: int
    phys_top: int
    phys_width: int
    phys_height: int


@dataclass
class CoachConfig:
    """Persistent user configuration for the Chess Coach Overlay."""

    stockfish_path: str = field(default_factory=resolve_default_stockfish)
    player_color: str = "white"  # "white" | "black"
    movetime_ms: int = 750
    multipv: int = 3
    threads: int = field(default_factory=lambda: max(2, min(8, (os.cpu_count() or 4) // 2)))
    hash_mb: int = 128
    show_arrows: bool = True
    show_secondary_arrows: bool = True
    show_threat_arrow: bool = True
    show_square_labels: bool = True
    auto_detect_moves: bool = True
    auto_reset_new_game: bool = True
    overlay_opacity: float = 0.90
    board_region: Optional[BoardRegion] = None
    panel_x: Optional[int] = None
    panel_y: Optional[int] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def load(cls) -> "CoachConfig":
        if not CONFIG_FILE.exists():
            return cls()
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()

        region_raw = raw.pop("board_region", None)
        region = None
        if isinstance(region_raw, dict):
            try:
                region = BoardRegion(**region_raw)
            except TypeError:
                region = None

        valid_fields = {f for f in cls.__dataclass_fields__ if f != "board_region"}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        cfg = cls(**filtered)
        cfg.board_region = region
        # In single-file mode, prefer bundled Stockfish if saved path is missing
        if not Path(cfg.stockfish_path).is_file() and BUNDLED_STOCKFISH_PATH.is_file():
            cfg.stockfish_path = str(BUNDLED_STOCKFISH_PATH)
        return cfg

    def save(self) -> None:
        try:
            CONFIG_FILE.write_text(
                json.dumps(self.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass
