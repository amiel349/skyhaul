from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.infra.utils.json_files import JsonFileError, read_json, write_json


@dataclass
class Point:
    x: int
    y: int


def test_what_is_written_reads_back_typed(tmp_path: Path) -> None:
    write_json(tmp_path / "new" / "point.json", {"x": 1, "y": 2})

    assert read_json(tmp_path / "new" / "point.json", Point) == Point(1, 2)


@pytest.mark.parametrize("content", [None, "{", '{"x": "CanaryValue"}'])
def test_a_read_error_names_the_file_and_quotes_no_content(
    tmp_path: Path, content: str | None
) -> None:
    path = tmp_path / "broken.json"
    if content is not None:
        path.write_text(content)

    with pytest.raises(JsonFileError, match=r"broken\.json") as raised:
        read_json(path, Point)

    assert "CanaryValue" not in str(raised.value)


def test_parallel_writers_never_leave_a_torn_or_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "shared.json"
    documents = [{"x": n, "y": n, "padding": "p" * 20_000} for n in range(40)]

    def write_and_read(document: dict[str, object]) -> Point:
        write_json(path, document)
        return read_json(path, Point)

    with ThreadPoolExecutor(max_workers=8) as pool:
        seen = list(pool.map(write_and_read, documents))

    assert all(point.x == point.y for point in seen)
    assert [p.name for p in tmp_path.iterdir()] == ["shared.json"]


def test_a_failed_write_keeps_the_old_file(tmp_path: Path) -> None:
    path = tmp_path / "point.json"
    write_json(path, {"x": 1, "y": 2})

    with pytest.raises(TypeError):
        write_json(path, {"x": object()})

    assert read_json(path, Point) == Point(1, 2)
    assert [p.name for p in tmp_path.iterdir()] == ["point.json"]
