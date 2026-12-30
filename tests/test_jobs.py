"""The queue: one worker for a job, and nothing left running when a worker is gone."""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import slow_job
import video_lab

from cadrika import app
from cadrika.core.errors import CadrikaError
from cadrika.jobs import queue, worker
from cadrika.platform import process
from cadrika.platform.state import database
from cadrika.service import Service
from cadrika.store.folder import ProjectFolder


def until(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not (value := condition()):
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(0.02)
    return value


def rows(query, *values):
    with database("jobs", queue.SCHEMA) as table:
        return [tuple(row) for row in table.execute(query, values).fetchall()]


def expire(name):
    rows("UPDATE jobs SET lease_until = 0 WHERE id = ?", name)


@pytest.fixture
def service(tmp_path):
    made = Service([slow_job.MODULE])
    made.call("project.create", {"name": "demo"}, channel="test", folder=tmp_path / "project")
    return made


@pytest.fixture
def slow(service, tmp_path):
    return lambda: service.call("slow.run", {}, channel="test", folder=tmp_path / "project")["job"]


@pytest.fixture
def another_worker():
    """A worker that is a program of its own, and its ffmpeg."""
    started = []

    def start(name):
        path = [str(Path(slow_job.__file__).parent), *sys.path]
        env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, path))}
        program = subprocess.Popen([sys.executable, slow_job.__file__], env=env)
        started.append(program)
        query = "SELECT pid, born FROM children WHERE job = ?"
        [child] = until(lambda: rows(query, name))
        started.append(child)
        until(lambda: queue.get(name).done > 0)
        return program, child

    yield start
    for item in started:
        if isinstance(item, tuple):
            process.stop_orphan(*item)
        else:
            item.kill()
            item.wait()


# --- through the command line -----------------------------------------------------------------


def test_jobs_wait_for_a_worker(cadrika, films, tmp_path, monkeypatch, capsys):
    cadrika("project.create", name="demo")
    monkeypatch.chdir(films().parent)
    answer = cadrika("media.add", path=films().name, wait=False)
    assert answer["state"] == "queued"
    assert "--wait" in answer["hint"] and "cadrika worker" in answer["hint"]
    assert cadrika("project.show")["media"] == []
    # The worker lives elsewhere: a path is whole from the moment it is given.
    monkeypatch.chdir(tmp_path)
    [done] = app.build().work(until_empty=True)
    assert (done["id"], done["state"]) == (answer["job"], "done")
    assert len(cadrika("project.show")["media"]) == 1
    cadrika("sheet.append", src_in=0, src_out=1)
    render = cadrika("render.start", wait=False)["job"]
    [_done] = app.build().work(until_empty=True)
    job = cadrika("job.get", job=render)["job"]
    assert job["progress"] == {"done": 30, "total": 30}
    assert video_lab.numbers(job["answer"]["file"]) == list(range(30))


def test_a_failed_job_keeps_its_error(cadrika, tmp_path):
    cadrika("project.create", name="demo")
    name = cadrika("media.add", path=tmp_path / "nowhere.mp4", wait=False)["job"]
    list(app.build().work(until_empty=True))
    job = cadrika("job.get", job=name)["job"]
    assert (job["state"], job["error"]["code"]) == ("failed", "no_file")
    assert cadrika("job.get", job="job_x")["error"]["code"] == "not_found"


def test_a_job_for_no_project_is_refused_at_once(cadrika, films):
    assert cadrika("media.add", path=films(), wait=False)["error"]["code"] == "no_project"


# --- stopping ------------------------------------------------------------------------------------


def test_a_waiting_job_is_cancelled_at_once(service, slow):
    name = slow()
    assert queue.cancel(name).state == "cancelled"
    assert list(service.work(until_empty=True)) == []


def test_a_running_job_stops_its_ffmpeg(slow, another_worker):
    name = slow()
    program, (pid, when) = another_worker(name)
    assert process.born(pid) == when
    assert queue.cancel(name).state == "running"
    assert program.wait(20) == 0
    assert process.born(pid) != when
    assert queue.get(name).state == "cancelled"


def test_a_killed_worker_leaves_nothing_behind(slow, another_worker):
    name = slow()
    program, (pid, when) = another_worker(name)
    program.kill()
    program.wait()
    time.sleep(0.2)
    assert process.born(pid) == when, "ffmpeg outlives a worker that was killed"
    assert queue.claim("next") is None, "the lease is not over yet"
    expire(name)
    job = queue.claim("next")
    assert (job.id, job.attempts, job.worker) == (name, 2, "next")
    until(lambda: process.born(pid) != when)
    assert rows("SELECT * FROM children") == []


def test_cancelling_the_job_of_a_dead_worker(slow, another_worker):
    name = slow()
    program, (pid, when) = another_worker(name)
    program.kill()
    program.wait()
    expire(name)
    assert queue.cancel(name).state == "cancelled"
    until(lambda: process.born(pid) != when)


def test_another_program_with_the_same_number_is_left_alone():
    # The head of a group of its own, as our ffmpeg is.
    program = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )
    try:
        when = process.born(program.pid)
        assert when and process.born(program.pid) == when
        process.stop_orphan(program.pid, "another time")
        time.sleep(0.1)
        assert program.poll() is None
    finally:
        program.kill()
        program.wait()
    assert process.born(program.pid) is None


def test_a_worker_asked_to_end_gives_the_job_back(slow):
    name = slow()

    def run(_job, _handle):
        signal.raise_signal(signal.SIGTERM)
        time.sleep(5)

    before = signal.getsignal(signal.SIGTERM)
    try:
        process.stop_politely()
        with pytest.raises(KeyboardInterrupt):
            worker.do_one(run)
    finally:
        signal.signal(signal.SIGTERM, before)
    job = queue.get(name)
    assert (job.state, job.attempts, job.worker) == ("queued", 0, None)


# --- one worker for a job ---------------------------------------------------------------------


def test_two_workers_never_take_one_job(slow):
    names = {slow() for _ in range(30)}
    taken, errors = [], []

    def take(number):
        try:
            while job := queue.claim(f"worker {number}"):
                taken.append(job.id)
        except Exception as error:
            errors.append(error)

    takers = [threading.Thread(target=take, args=(number,)) for number in range(6)]
    for taker in takers:
        taker.start()
    for taker in takers:
        taker.join()
    assert errors == []
    assert sorted(taken) == sorted(names)


def test_the_oldest_job_goes_first(slow):
    names = [slow() for _ in range(3)]
    assert [queue.claim("one").id for _ in names] == names


def test_a_worker_that_lost_its_job_stops_and_says_nothing(slow, monkeypatch):
    monkeypatch.setattr(worker, "BEAT_SECONDS", 0.02)
    name = slow()

    def run(_job, handle):
        assert not handle.cancelled()
        # Its heart still beats, so the lease may be renewed between these two.
        until(lambda: expire(name) or queue.claim("another"))
        until(handle.cancelled)
        return {"late": True}

    worker.do_one(run)
    job = queue.get(name)
    assert (job.state, job.worker, job.answer) == ("running", "another", None)


def test_a_job_that_kills_its_workers_is_given_up(slow):
    name = slow()
    for attempt in range(1, queue.ATTEMPTS + 1):
        assert queue.claim("one").attempts == attempt
        expire(name)
    assert queue.claim("one") is None
    job = queue.get(name)
    assert (job.state, job.error["code"]) == ("failed", "gave_up")


def test_a_crash_after_the_edit_does_not_make_it_twice(cadrika, films, tmp_path):
    """The edit is in the project, the worker died before it could say so."""
    cadrika("project.create", name="demo")
    name = cadrika("media.add", path=films(), wait=False)["job"]
    service = app.build()
    job = queue.claim("dying")
    with worker.Handle(job, "dying") as handle:
        service._run(job, handle)
    expire(name)
    # The owner has taken the file out since, so only the key tells that this was done once.
    cadrika("sheet.undo")
    [done] = service.work(until_empty=True)
    assert (done["state"], done["attempts"]) == ("done", 2)
    project = ProjectFolder(tmp_path / "project").load()
    assert (project.revision, project.media) == (2, {})


def test_the_same_key_is_the_same_job(cadrika, films):
    cadrika("project.create", name="demo")
    first = cadrika("media.add", path=films(), key="k", wait=False)
    assert cadrika("media.add", path=films(), key="k", wait=False)["job"] == first["job"]
    error = cadrika("media.add", path="other.mp4", key="k", wait=False)["error"]
    assert error["code"] == "key_reused"


def test_old_jobs_are_forgotten(slow):
    old, fresh = slow(), slow()
    for name in (old, fresh):
        queue.cancel(name)
    rows("UPDATE jobs SET updated = 0 WHERE id = ?", old)
    slow()
    assert queue.get(fresh).state == "cancelled"
    with pytest.raises(CadrikaError, match="no job"):
        queue.get(old)
