"""The Docker image runs the LangGraph engine: the Dockerfile says so, and the graph keeps its checkpoints next to the
desk database in a folder the app user can write. Read as text, so no Docker is needed."""
from __future__ import annotations

import re
from pathlib import Path

from invoice_desk.desk import Desk

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")


def env_of(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in re.findall(r"^ENV (.+)$", text, flags=re.M):
        for pair in line.split():
            k, _, v = pair.partition("=")
            out[k] = v
    return out


def test_image_selects_the_graph_engine_and_langchain_copilot():
    env = env_of(DOCKERFILE)
    assert env["INVOICE_DESK_ENGINE"] == "graph"
    assert env["INVOICE_DESK_COPILOT_STACK"] == "langchain"
    assert env["DEMO_MODE"] == "1"


def test_image_says_its_data_resets_and_ships_the_demo_snapshot():
    assert env_of(DOCKERFILE)["INVOICE_DESK_EPHEMERAL"] == "1"
    assert re.search(r"^COPY data \./data$", DOCKERFILE, flags=re.M)                  # data/demo_snapshot.json.gz goes with it
    assert (ROOT / "data" / "demo_snapshot.json.gz").is_file()
    assert "data" not in (ROOT / ".dockerignore").read_text().split()


def test_image_installs_the_extras_the_graph_and_copilot_need():
    m = re.search(r'pip install -e "\.\[([^\]]+)\]"', DOCKERFILE)
    assert m and set(m.group(1).split(",")) >= {"claude", "graph", "langchain"}


def test_image_does_not_turn_tracing_on():
    assert not re.search(r"LANGSMITH|LANGCHAIN_TRACING", DOCKERFILE.replace("LangSmith tracing", ""))


def test_image_database_and_checkpoints_sit_in_a_folder_the_app_user_owns():
    db = env_of(DOCKERFILE)["INVOICE_DESK_DB"]
    folder = str(Path(db).parent.as_posix())
    assert folder.startswith("/app/")
    assert re.search(rf"chown app:app[^\n]*{re.escape(folder)}", DOCKERFILE)
    assert DOCKERFILE.index("chown app:app") < DOCKERFILE.index("USER app")


def test_checkpoints_are_made_next_to_the_desk_database(tmp_path):
    desk = Desk(str(tmp_path / "desk.sqlite"), sync=True, engine="classic")
    desk.engine = "graph"
    try:
        import langgraph.checkpoint.sqlite  # noqa: F401
    except ImportError:
        return
    desk._cp()
    assert (tmp_path / "desk.sqlite.graph").exists()
