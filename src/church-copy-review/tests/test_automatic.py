"""Unattended runs: a scheduled task finds the work, can't get stuck, and tells the team when it can't finish."""
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT / "tests")]
from copyreview import checks, core, unattended  # noqa: E402
from copyreview.unattended import MAX_PER_RUN, MAX_TRIES, NOT_RUNNING  # noqa: E402
from fixtures import build_fixtures  # noqa: E402


def age(path: Path, seconds: int = 600) -> Path:
    os.utime(path, (time.time() - seconds,) * 2)
    return path


@pytest.fixture
def docs(tmp_path_factory):
    return build_fixtures.build(tmp_path_factory.mktemp("fixtures"))


@pytest.fixture
def ws(tmp_path, monkeypatch, docs):
    monkeypatch.setenv("COPY_REVIEW_DATA", str(tmp_path / "data"))
    (tmp_path / "ws" / "Submissions").mkdir(parents=True)
    return tmp_path / "ws"


def submit(ws, docs, name="Flyer.docx", text="") -> Path:
    import docx

    d = docx.Document(str(next(f for f in docs.values() if f.suffix == ".docx")))
    d.add_paragraph(text or name)  # every piece is different
    target = ws / "Submissions" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(target))
    return age(target)


def review(ws, item) -> Path:
    prep = core.prepare(item["file_path"], str(ws))
    return Path(core.finish(prep["doc_id"], str(ws), mode="direct")["review_copy"])


def test_a_dropped_file_is_reviewed_once_and_its_finished_copy_listed_once(ws, docs):
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"
    submit(ws, docs)
    found = core.folder_check(str(ws))
    assert found["status"] == "work" and len(found["to_review"]) == 1
    copy = review(ws, found["to_review"][0])
    assert copy.parent == ws / "Review"
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"  # a copy left in Review isn't finished

    done = age(Path(shutil.move(copy, ws / "Review" / "Finished" / copy.name)))
    found = core.folder_check(str(ws))
    assert found["to_list"] == [{"review_copy_path": str(done)}] and not found["to_review"]
    out = core.change_list(str(done), str(ws))
    assert Path(out["change_list_file"]).parent == ws / "Review"
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"


def finished(ws, copy, name="") -> Path:
    folder = ws / "Review" / "Finished"
    folder.mkdir(exist_ok=True)
    return age(Path(shutil.copy(copy, folder / (name or copy.name))))


def reviewed(ws, docs, name="Flyer.docx") -> Path:
    submit(ws, docs, name)
    return review(ws, core.folder_check(str(ws))["to_review"][0])


def note(ws, name) -> str:
    return (ws / "Review" / f"{name} - needs attention.txt").read_text(encoding="utf-8")


def add_comment(path: Path, text: str):
    import docx

    d = docx.Document(str(path))
    d.add_comment([next(p.runs[0] for p in d.paragraphs if p.runs)], text=text, author="Ann", initials="A")
    d.save(str(path))


def test_a_finished_copy_saved_again_is_listed_again(ws, docs):
    done = finished(ws, reviewed(ws, docs))
    core.change_list(str(done), str(ws))
    add_comment(done, "Also check the map.")
    assert core.folder_check(str(ws))["not_ready"] == [done.name]  # just saved: wait
    age(done)
    assert len(core.folder_check(str(ws))["to_list"]) == 1
    core.change_list(str(done), str(ws))
    assert len(list((ws / "Review").glob("*change list*"))) == 1  # same copy, same list


def test_a_file_that_keeps_failing_gets_a_note_but_stays_open_to_a_person(ws, docs):
    bad = ws / "Submissions" / "Broken.docx"
    bad.write_bytes(b"x")
    age(bad)
    for _ in range(MAX_TRIES):
        assert [i["file_path"] for i in core.folder_check(str(ws))["to_review"]] == [str(bad)]
        with pytest.raises(Exception):
            core.prepare(str(bad), str(ws))
    assert core.folder_check(str(ws))["needs_a_person"][0]["file"] == "Broken.docx"
    assert "several times" in note(ws, "Broken.docx")
    out = core.folder_check(str(ws))
    assert not out["needs_a_person"] and not out["to_review"]
    assert [p["file_path"] for p in core.pending(str(ws))["pending"]] == [str(bad)]
    bad.write_bytes(b"a new version gets a fresh start")
    age(bad)
    assert len(core.folder_check(str(ws))["to_review"]) == 1


def test_runs_that_die_early_do_not_count_against_files_nobody_opened(ws, docs):
    submit(ws, docs)
    for _ in range(MAX_TRIES * 2):
        assert len(core.folder_check(str(ws))["to_review"]) == 1


def test_reading_an_image_twice_is_one_try(ws, docs):
    from PIL import Image

    Image.new("RGB", (400, 300), "white").save(ws / "Submissions" / "Slide.png")
    age(ws / "Submissions" / "Slide.png")
    for _ in range(MAX_TRIES - 1):
        item = core.folder_check(str(ws))["to_review"][0]
        assert core.prepare(item["file_path"], str(ws))["status"] == "needs_transcription"
        core.prepare(item["file_path"], str(ws))
    assert len(core.folder_check(str(ws))["to_review"]) == 1


def test_a_lock_or_a_broken_engine_is_not_the_files_fault(ws, docs, monkeypatch):
    done = finished(ws, reviewed(ws, docs))
    monkeypatch.setattr(core.review_copy, "write_change_list",
                        lambda *a: (_ for _ in ()).throw(PermissionError(13, "open in Word")))
    for _ in range(MAX_TRIES * 2):
        assert core.folder_check(str(ws))["to_list"] == [{"review_copy_path": str(done)}]
        with pytest.raises(ValueError, match="Close"):
            core.change_list(str(done), str(ws))


def test_a_broken_engine_or_house_style_stops_the_run_and_keeps_the_note(ws, docs, monkeypatch):
    submit(ws, docs)
    core.folder_check(str(ws))
    warn = ws / "Review" / NOT_RUNNING
    warn.write_text("Copy Review isn't running.")
    with monkeypatch.context() as m:
        m.setattr(checks, "vale_binary", lambda: (_ for _ in ()).throw(checks.EngineUnavailable("no Vale")))
        with pytest.raises(checks.EngineUnavailable):
            core.folder_check(str(ws))
    shutil.copytree(ROOT / "profiles" / "starter", ws / "House Style")
    good = (ws / "House Style" / "rules.yaml").read_text(encoding="utf-8")
    (ws / "House Style" / "rules.yaml").write_text(good + "\n  - id: [oops\n", encoding="utf-8")
    with pytest.raises(ValueError, match="rules.yaml, line"):
        core.folder_check(str(ws))
    assert warn.exists()
    (ws / "House Style" / "rules.yaml").write_text(good + "\n\n", encoding="utf-8")
    assert core.folder_check(str(ws))["to_review"] and not warn.exists()
    assert NOT_RUNNING in (ROOT / "skills" / "review" / "references" / "automatic.md").read_text(encoding="utf-8")


def test_a_moved_review_folder_is_an_error_not_nothing_new(ws):
    core.folder_check(str(ws))
    ws.rename(ws.with_name("Comms Review 2027"))
    with pytest.raises(FileNotFoundError, match="moved or renamed"):
        core.folder_check(str(ws))
    assert not ws.exists()


@pytest.mark.parametrize("name", ["Bulletin.pub", "Photos.zip", "Banner.webp", "Form.docm"])
def test_a_format_it_cannot_read_gets_a_note_without_costing_a_review(ws, name):
    f = ws / "Submissions" / name
    f.write_bytes(b"x")
    age(f)
    out = core.folder_check(str(ws))
    assert out["status"] == "nothing_to_do" and out["needs_a_person"][0]["file"] == name
    assert "PDF" in note(ws, name)
    assert not core.folder_check(str(ws))["needs_a_person"]


def test_a_very_long_name_does_not_stop_the_folder(ws, docs):
    long = ws / "Submissions" / ("x" * 235 + ".pub")
    long.write_bytes(b"x")
    age(long)
    submit(ws, docs)
    out = core.folder_check(str(ws))
    assert len(out["to_review"]) == 1 and Path(out["needs_a_person"][0]["note"]).exists()


def test_one_locked_file_does_not_hide_the_others_and_is_reported_after_a_day(ws, docs, monkeypatch):
    submit(ws, docs, "Locked.docx")
    submit(ws, docs, "Open.docx")
    real = Path.read_bytes

    def read(self):
        if self.name == "Locked.docx":
            raise PermissionError(13, "in use", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read)
    out = core.folder_check(str(ws))
    assert [Path(i["file_path"]).name for i in out["to_review"]] == ["Open.docx"]
    assert out["not_ready"] == ["Locked.docx"] and not out["needs_a_person"]
    monkeypatch.setattr(unattended, "STUCK_SECONDS", -1)
    assert core.folder_check(str(ws))["needs_a_person"][0]["file"] == "Locked.docx"
    assert not core.folder_check(str(ws))["needs_a_person"]  # told once
    monkeypatch.setattr(Path, "read_bytes", real)
    assert len(core.folder_check(str(ws))["to_review"]) == 2


def test_a_big_drop_is_spread_over_runs(ws, docs):
    for i in range(MAX_PER_RUN + 2):
        submit(ws, docs, f"Piece {i}.docx")
    out = core.folder_check(str(ws))
    assert len(out["to_review"]) == MAX_PER_RUN and out["waiting"] == 2
    for item in out["to_review"]:
        review(ws, item)
    out = core.folder_check(str(ws))
    assert len(out["to_review"]) == 2 and out["waiting"] == 0


def test_tidying_submissions_does_not_review_everything_again(ws, docs):
    reviewed(ws, docs)
    (ws / "Submissions" / "Done").mkdir()
    shutil.move(ws / "Submissions" / "Flyer.docx", ws / "Submissions" / "Done" / "Flyer.docx")
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"


@pytest.mark.parametrize("name", ["Flyer - review r1 (1).docx", "Flyer - review r1-DESKTOP123.docx"])
def test_two_reviewers_copies_each_keep_their_list(ws, docs, name):
    import docx

    copy = reviewed(ws, docs)
    name = name.replace("Flyer - review r1", copy.stem)
    first, second = finished(ws, copy), finished(ws, copy, name)
    add_comment(first, "Ask about parking.")
    add_comment(second, "Ask about childcare.")
    age(first), age(second)
    found = core.folder_check(str(ws))
    assert len(found["to_list"]) == 2 and not found["needs_a_person"]
    files = {core.change_list(i["review_copy_path"], str(ws))["change_list_file"] for i in found["to_list"]}
    assert len(files) == 2
    text = " ".join(c.text for f in files for c in docx.Document(f).paragraphs)
    assert "parking" in text and "childcare" in text
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"


def test_other_files_in_finished(ws, docs):
    copy = reviewed(ws, docs)
    done = finished(ws, copy)
    listed = Path(core.change_list(str(done), str(ws))["change_list_file"])
    finished(ws, listed)  # tidied away with its review copy
    finished(ws, next(f for f in docs.values() if f.suffix == ".docx"), "Stray.docx")
    out = core.folder_check(str(ws))
    assert [n["file"] for n in out["needs_a_person"]] == ["Stray.docx"] and not out["to_list"]
    assert "isn't a review copy" in note(ws, "Stray.docx")


def test_finishing_an_old_round_leaves_the_newer_one_open(ws, docs):
    first = reviewed(ws, docs)
    f = ws / "Submissions" / "Flyer.docx"
    add_comment(f, "new version")
    age(f)
    second = review(ws, core.folder_check(str(ws))["to_review"][0])
    assert second.stem.endswith("r2")
    core.change_list(str(finished(ws, first)), str(ws))
    log = core.Store(ws).log()
    assert [s["status"] for s in log["submissions"].values()] == ["in review"]


@pytest.mark.parametrize("disk,given", [("Nin\u0303os.docx", "Ni\u00f1os.docx"),
                                        ("Shot 9.41\u202fAM.docx", "Shot 9.41 AM.docx"),
                                        ("Pastor\u2019s letter.docx", "Pastor's letter.docx"),
                                        ("Nin\u0303os/Flyer.docx", "Ni\u00f1os/Flyer.docx")])
def test_a_name_claude_spells_differently_is_the_same_file(ws, docs, disk, given):
    submit(ws, docs, disk)
    item = Path(core.folder_check(str(ws))["to_review"][0]["file_path"])
    assert item == ws / "Submissions" / disk
    prep = core.prepare(str(ws / "Submissions" / given), str(ws))
    core.finish(prep["doc_id"], str(ws), mode="direct")
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"


def test_archiving_a_piece_reviewed_by_an_older_version_does_not_review_it_again(ws, docs):
    reviewed(ws, docs)
    store = core.Store(ws)
    log = store.log()
    for f in log["files"].values():
        f.pop("content")
    store.save_log(log)
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"
    (ws / "Submissions" / "Done").mkdir()
    shutil.move(ws / "Submissions" / "Flyer.docx", ws / "Submissions" / "Done" / "Flyer.docx")
    for _ in range(3):
        assert core.folder_check(str(ws))["status"] == "nothing_to_do"


def test_reusing_an_archived_files_name_reviews_only_the_new_one(ws, docs):
    reviewed(ws, docs, "Bulletin.docx")
    (ws / "Submissions" / "Done").mkdir()
    shutil.move(ws / "Submissions" / "Bulletin.docx", ws / "Submissions" / "Done" / "Bulletin.docx")
    new = submit(ws, docs, "Bulletin.docx", "October")
    assert [i["file_path"] for i in core.folder_check(str(ws))["to_review"]] == [str(new)]


@pytest.mark.parametrize("where", ["settings.yaml", "rubric.yaml", "vale/House/TIM-1.yml"])
def test_a_typing_mistake_anywhere_in_the_house_style_stops_the_run(ws, docs, where):
    submit(ws, docs)
    shutil.copytree(ROOT / "profiles" / "starter", ws / "House Style")
    f = ws / "House Style" / where
    f = f if f.exists() else next((ws / "House Style" / "vale" / "House").glob("*.yml"))
    f.write_text(f.read_text(encoding="utf-8") + "\n  oops: [\n", encoding="utf-8")
    with pytest.raises(Exception):
        core.folder_check(str(ws))


def test_a_file_that_never_gets_finished_is_reported_and_stops_filling_the_run(ws, docs, monkeypatch):
    submit(ws, docs)
    for _ in range(unattended.MAX_HANDED):
        assert core.folder_check(str(ws))["to_review"]
    assert "once a day" in unattended.STALLED and core.folder_check(str(ws))["needs_a_person"][0]["why"] == unattended.STALLED
    assert core.folder_check(str(ws))["status"] == "nothing_to_do"
    tomorrow = time.time() + 90000
    monkeypatch.setattr(unattended.time, "time", lambda: tomorrow)
    out = core.folder_check(str(ws))
    assert len(out["to_review"]) == 1 and not out["needs_a_person"]


def test_several_reviews_started_at_once_do_not_trip_over_each_other(ws, docs):
    from concurrent.futures import ThreadPoolExecutor

    for i in range(MAX_PER_RUN):
        submit(ws, docs, f"Piece {i}.docx")
    items = core.folder_check(str(ws))["to_review"]
    with ThreadPoolExecutor(MAX_PER_RUN) as pool:
        out = list(pool.map(lambda i: core.prepare(i["file_path"], str(ws)), items))
    assert [o["status"] for o in out] == ["ready"] * MAX_PER_RUN
    records = core.Store(ws)._read(core.Store(ws).work / "auto.json", {})
    assert [r["tries"] for r in records.values()] == [1] * MAX_PER_RUN


def test_a_lock_on_a_later_call_gives_the_try_back(ws, docs, monkeypatch):
    submit(ws, docs)
    monkeypatch.setattr(core, "_finish", lambda *a: (_ for _ in ()).throw(PermissionError(13, "in use")))
    for _ in range(MAX_TRIES + 1):
        item = core.folder_check(str(ws))["to_review"][0]
        prep = core.prepare(item["file_path"], str(ws))
        with pytest.raises(PermissionError):
            core.finish(prep["doc_id"], str(ws), mode="direct")


def test_saving_one_of_two_copies_again_keeps_the_other_reviewers_answers(ws, docs):
    from test_end_to_end import word_reply

    copy = reviewed(ws, docs)
    ann, bob = finished(ws, copy), finished(ws, copy, f"{copy.stem} (1).docx")
    data = lambda: core.Store(ws).load_findings(next((ws / "Review" / ".copy-review" / "findings").glob("*.json")))
    f = data()["findings"][0]
    word_reply(ann, f"[{f['id']} {f['rule_id']}", "No")
    add_comment(bob, "Ask about childcare.")
    core.change_list(str(ann), str(ws))
    for extra in ("One.", "Two."):
        core.change_list(str(bob), str(ws))
        add_comment(bob, extra)
    core.change_list(str(ann), str(ws))
    assert data()["findings"][0]["decision"] == "overruled"
    assert core.Store(ws).stats()["_missed"]["missed"] == 2
    assert len(data()["misses"]) == 2


def test_an_offline_onedrive_does_not_complain_about_finished_work(ws, docs, monkeypatch):
    reviewed(ws, docs)
    core.folder_check(str(ws))
    monkeypatch.setattr(unattended, "STUCK_SECONDS", -1)
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(OSError(5, "offline")))
    out = core.folder_check(str(ws))
    assert not out["needs_a_person"] and not out["not_ready"]


def test_renaming_or_exporting_a_finished_copy_makes_no_second_list(ws, docs):
    done = finished(ws, reviewed(ws, docs))
    core.change_list(str(done), str(ws))
    done.rename(done.with_name(f"{done.stem} DONE.docx"))
    pdf = ws / "Review" / "Finished" / f"{done.stem}.pdf"
    shutil.copy(next(f for f in docs.values() if f.suffix == ".pdf"), pdf)
    age(pdf)
    out = core.folder_check(str(ws))
    assert not out["to_list"] and [n["file"] for n in out["needs_a_person"]] == [pdf.name]


def test_a_linked_finished_folder_is_refused(ws, tmp_path):
    core.folder_check(str(ws))
    (ws / "Review" / "Finished").rmdir()
    (tmp_path / "elsewhere").mkdir()
    (ws / "Review" / "Finished").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="not a link"):
        core.folder_check(str(ws))
