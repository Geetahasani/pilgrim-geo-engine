"""Rules that keep the weekly run safe: drafts only change when a new one passes the claims check, and a model
that hits a daily limit is skipped instead of failing the run or showing a partial result."""
from types import SimpleNamespace

import pytest

from geo import config, content, sov
from geo.content import ClaimsResult
from geo.db import DB
from geo.llm import LLMError

OLD = ["qg-0001-faq-old-one.md", "qg-0002-comparison-old-two.md", "qg-0003-blog_section-old-three.md"]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    db = DB(url="", sqlite_path=tmp_path / "t.sqlite")
    db.migrate()
    run_id = db.start_run("test")
    for g in ["qg-0001", "qg-0002", "qg-0003", "qg-0004"]:
        db.execute("INSERT INTO question_groups (group_id, canonical_question, centroid) VALUES (?, ?, ?)", (g, g, "[]"))
    db.commit()
    out = tmp_path / "output"
    (out / "content").mkdir(parents=True)
    for name in OLD:
        (out / "content" / name).write_text("old draft")
    monkeypatch.setattr(config, "OUTPUT_DIR", out)
    monkeypatch.setattr(content, "utility_llms", lambda *a, **k: [object()])
    groups = [{"group_id": g, "format": f, "pages": []}
              for g, f in [("qg-0001", "faq"), ("qg-0002", "comparison"), ("qg-0003", "blog_section"), ("qg-0004", "faq")]]
    monkeypatch.setattr(content, "select_groups", lambda db, n: [dict(g) for g in groups])
    monkeypatch.setattr(content, "source_posts", lambda db, gid: [])
    monkeypatch.setattr(content, "render_file", lambda group, d, result, posts: "new draft")
    return db, run_id, out / "content", monkeypatch


def drafts_that(outcomes: dict):
    """outcomes: group_id -> 'pass' | 'fail' | 'error'."""
    def make_draft(group, posts, stats):
        what = outcomes.get(group["group_id"], "pass")
        if what == "error":
            raise LLMError("LLM down")
        return {"title": f"New {group['group_id']}", "markdown": "x"}, ClaimsResult(what == "pass", [])
    return make_draft


def files(folder):
    return sorted((f.name, f.read_text()) for f in folder.glob("*.md"))


def test_failed_new_draft_keeps_the_previous_one(setup):
    db, run_id, folder, mp = setup
    mp.setattr(content, "make_draft", drafts_that({"qg-0001": "fail"}))
    stats = content.run(db, run_id)
    got = files(folder)
    assert ("qg-0001-faq-old-one.md", "old draft") in got  # kept, not replaced by a backup topic
    assert not any(n.startswith("qg-0004") for n, _ in got)
    assert {n for n, t in got if t == "new draft"} == {"qg-0002-comparison-new-qg-0002.md",
                                                        "qg-0003-blog_section-new-qg-0003.md"}
    assert len(got) == 3 and stats["kept_previous"] == ["qg-0001-faq-old-one.md"]


def test_all_new_drafts_failing_changes_nothing(setup):
    db, run_id, folder, mp = setup
    mp.setattr(content, "make_draft", drafts_that({"qg-0001": "fail", "qg-0002": "error", "qg-0003": "fail"}))
    content.run(db, run_id)
    assert files(folder) == sorted((n, "old draft") for n in OLD)


def test_passing_drafts_replace_the_old_ones_and_are_published(setup):
    db, run_id, folder, mp = setup
    mp.setattr(content, "make_draft", drafts_that({}))
    content.run(db, run_id)
    got = files(folder)
    assert len(got) == 3 and all(t == "new draft" for _, t in got)
    live = db.query("SELECT group_id FROM content_drafts WHERE published = ? ORDER BY group_id", (True,))
    assert [r["group_id"] for r in live] == ["qg-0001", "qg-0002", "qg-0003"]


# ---- share of voice -------------------------------------------------------------------------------------
QUESTIONS = [{"id": f"q{i:02d}", "text": f"question {i}"} for i in range(1, 6)]


class FakeClient:
    def __init__(self, id, fail=False):
        self.id, self.fail, self.spec = id, fail, {}
        self.stats = SimpleNamespace(calls=0, retries=0)

    def generate(self, prompt, grounding=False):
        self.stats.calls += 1
        if self.fail:
            raise LLMError("HTTP 429: Rate limit reached for requests per day")
        return SimpleNamespace(text="Try Pilgrim or Minimalist.", citations=[], grounded=False, raw={}, model_id=self.id)


def test_model_hitting_daily_limit_is_skipped_not_failed(tmp_path, monkeypatch):
    db = DB(url="", sqlite_path=tmp_path / "t.sqlite")
    db.migrate()
    run_id = db.start_run("sov")
    ok, limited = FakeClient("good-model"), FakeClient("groq-like", fail=True)
    monkeypatch.setattr(sov, "selected_questions", lambda: QUESTIONS)
    monkeypatch.setattr(sov, "measured_models", lambda: [ok, limited])
    monkeypatch.setattr(sov, "llm_verifier", lambda *a, **k: None)
    stats = sov.run(db, run_id)
    assert limited.stats.calls == 3  # stopped after 3 failures in a row, not 15
    assert stats["groq-like"]["stopped_early"] == "3 failures in a row"
    models = {r["model"] for r in db.query("SELECT model FROM sov_results WHERE run_id = ?", (run_id,))}
    assert models == {"good-model"}  # no partial or empty result for the skipped model
    assert "groq-like skipped" in stats["notes"]


def test_partly_answered_model_is_not_counted(tmp_path, monkeypatch):
    db = DB(url="", sqlite_path=tmp_path / "t.sqlite")
    db.migrate()
    run_id = db.start_run("sov")

    class RunsOut(FakeClient):
        def generate(self, prompt, grounding=False):  # answers the first 2 questions, then hits the limit
            self.fail = self.stats.calls >= 6
            return super().generate(prompt, grounding)

    partial = RunsOut("partial-model")
    monkeypatch.setattr(sov, "selected_questions", lambda: QUESTIONS)
    monkeypatch.setattr(sov, "measured_models", lambda: [partial])
    monkeypatch.setattr(sov, "llm_verifier", lambda *a, **k: None)
    stats = sov.run(db, run_id)
    assert db.query("SELECT * FROM sov_results WHERE run_id = ?", (run_id,)) == []
    assert stats["skipped_models"]["partial-model"] == "only 2/5 questions answered"


def test_slow_model_is_stopped_by_time_budget(tmp_path, monkeypatch):
    db = DB(url="", sqlite_path=tmp_path / "t.sqlite")
    db.migrate()
    run_id = db.start_run("sov")
    clock = iter(range(0, 10_000, 1000))  # every check is 1000 s later
    monkeypatch.setattr(sov.time, "monotonic", lambda: next(clock))
    slow = FakeClient("slow-model")
    monkeypatch.setattr(sov, "selected_questions", lambda: QUESTIONS)
    monkeypatch.setattr(sov, "measured_models", lambda: [slow])
    monkeypatch.setattr(sov, "llm_verifier", lambda *a, **k: None)
    stats = sov.run(db, run_id)
    assert slow.stats.calls == 2  # 0 s, 1000 s ok; at 2000 s+ the 40-min budget (2400 s) check stops it
    assert stats["slow-model"]["stopped_early"].startswith("time budget")
