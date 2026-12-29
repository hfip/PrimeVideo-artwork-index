from primevideo_index.cli import build_parser
from primevideo_index.config import load_settings


def test_cli_modes_and_flags():
    parser = build_parser()
    args = parser.parse_args(["--mode", "smoke"])
    assert args.mode == "smoke"
    args = parser.parse_args(["--mode", "backfill", "--max-titles", "40", "--with-episodes"])
    assert args.max_titles == 40
    assert args.with_episodes is True
    args = parser.parse_args(["--mode", "daily", "--no-episodes"])
    assert args.with_episodes is False
    args = parser.parse_args(["--mode", "backfill", "--max-titles", "0", "--workers", "3"])
    assert args.max_titles == 0
    assert args.workers == 3
    args = parser.parse_args(["--mode", "daily", "--time-budget-minutes", "75"])
    assert args.time_budget_minutes == 75
    args = parser.parse_args(["--mode", "validate"])
    assert args.mode == "validate"


def test_settings_defaults(tmp_path):
    settings = load_settings(root=tmp_path)
    assert settings.workers == 4
    assert settings.with_episodes is True
