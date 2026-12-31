import sqlite3
from pathlib import Path

from primevideo_index.store import write_sqlite


def _series(title_id: str, season_id: str, episode_id: str, *, episodes: int = 1, last_seen: str = "2026-12-30T00:00:00Z"):
    return {
        "id": title_id,
        "type": "SERIES",
        "title_ar": title_id,
        "title_en": title_id,
        "available": True,
        "season_count": 1,
        "episode_count": episodes,
        "episodes_partial": False,
        "last_seen": last_seen,
        "artwork": {"poster": f"https://example.test/{title_id}.jpg"},
        "genres": [],
        "people": [],
        "seasons": [
            {
                "id": season_id,
                "gti": f"gti-{season_id}",
                "season_number": "1",
                "title_ar": "الموسم 1",
                "title_en": "Season 1",
                "episode_count": episodes,
                "episodes_partial": False,
                "episodes": [
                    {
                        "id": episode_id if index == 0 else f"{episode_id}-{index + 1}",
                        "number": index + 1,
                        "title_ar": f"حلقة {index + 1}",
                        "title_en": f"Episode {index + 1}",
                        "available": True,
                    }
                    for index in range(episodes)
                ],
            }
        ],
    }


def test_write_sqlite_dedupes_shared_season_and_episode_ids(tmp_path: Path):
    shared_season = "0SHAREDSEASON000000000001"
    shared_episode = "0SHAREDEPISODE00000000001"
    weaker = _series("0TITLEALIAS0000000000001", shared_season, shared_episode, episodes=1)
    stronger = _series("0TITLECANON0000000000001", shared_season, shared_episode, episodes=2)
    stronger["seasons"].append(dict(stronger["seasons"][0]))
    db = tmp_path / "primevideo.sqlite"

    write_sqlite(db, [weaker, stronger, dict(stronger)])

    conn = sqlite3.connect(db)
    try:
        seasons = conn.execute("SELECT id, title_id, episode_count FROM seasons").fetchall()
        episodes = conn.execute("SELECT id, title_id, season_id FROM episodes ORDER BY id").fetchall()
        titles = conn.execute("SELECT id FROM titles ORDER BY id").fetchall()
        artwork = conn.execute("SELECT title_id, kind FROM artwork ORDER BY title_id, kind").fetchall()
    finally:
        conn.close()

    assert titles == [("0TITLEALIAS0000000000001",), ("0TITLECANON0000000000001",)]
    assert seasons == [(shared_season, "0TITLECANON0000000000001", 2)]
    assert episodes == [
        (shared_episode, "0TITLECANON0000000000001", shared_season),
        ("0SHAREDEPISODE00000000001-2", "0TITLECANON0000000000001", shared_season),
    ]
    assert artwork == [
        ("0TITLEALIAS0000000000001", "poster"),
        ("0TITLECANON0000000000001", "poster"),
    ]


def test_write_sqlite_season_winner_is_independent_of_title_order(tmp_path: Path):
    shared_season = "0SHAREDSEASON000000000002"
    first = _series("0BBBBBBBBBBBBBBBBBBBBBBB", shared_season, "0EPISODEBBBBBBBBBBBBBBB", episodes=1)
    second = _series("0AAAAAAAAAAAAAAAAAAAAAAA", shared_season, "0EPISODEAAAAAAAAAAAAAAA", episodes=3)
    db_a = tmp_path / "a.sqlite"
    db_b = tmp_path / "b.sqlite"

    write_sqlite(db_a, [first, second])
    write_sqlite(db_b, [second, first])

    def snapshot(path: Path):
        conn = sqlite3.connect(path)
        try:
            return (
                conn.execute("SELECT id, title_id FROM seasons").fetchall(),
                conn.execute("SELECT id, title_id, season_id FROM episodes ORDER BY id").fetchall(),
            )
        finally:
            conn.close()

    assert snapshot(db_a) == snapshot(db_b)
    seasons, episodes = snapshot(db_a)
    assert seasons == [(shared_season, "0AAAAAAAAAAAAAAAAAAAAAAA")]
    assert {row[1] for row in episodes} == {"0AAAAAAAAAAAAAAAAAAAAAAA"}
