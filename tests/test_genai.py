# this_file: tests/test_genai.py
"""Exercise the shared launcher with an offline stand-in for the public generation API."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from twat.common.cli import run_cli

import twat_video
from twat_video import __main__ as cli
from twat_video import genai


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.delenv("TWAT_VIDEO_BACKEND", raising=False)
    backends = [
        {"name": "mixed", "route": "api", "operations": ["t2i", "t2v"]},
        {"name": "motion", "route": "plan", "operations": ["i2v"]},
        {"name": "still", "route": "local", "operations": ["i2i"]},
    ]
    result = SimpleNamespace(
        backend="mixed", operation="t2v", files=(Path("a.mp4"), Path("b.mp4")), job_id=None, raw={}
    )
    fake = SimpleNamespace(
        list_backends=lambda operation=None: [b for b in backends if operation is None or operation in b["operations"]],
        list_models=Mock(
            return_value=[
                {"id": "clip", "operations": ["t2v"]},
                {"id": "photo", "operations": ["t2i"]},
                {"id": "edit", "operation": "i2i"},
                {"id": "unspecified"},
            ]
        ),
        generate=Mock(return_value=result),
        query=Mock(return_value=result),
        BackendError=RuntimeError,
    )
    monkeypatch.setitem(sys.modules, "twat_genai", fake)
    return fake


def dispatch(*args: str) -> None:
    run_cli(cli.COMMANDS, name="twat-video", argv=args)


def test_generation_commands_replace_genai() -> None:
    assert "genai" not in cli.COMMANDS
    assert {"generate", "animate", "backends", "models", "query"} <= cli.COMMANDS.keys()


def test_generate_forwards_options_and_prints_only_files(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("TWAT_VIDEO_BACKEND", "motion")
    dispatch(
        "generate",
        "--prompt=007",
        "--backend=mixed",
        "--model=001",
        "--output=clip.mp4",
        "--overwrite=false",
        "--dry_run=FaLsE",
        "--negative-prompt=fog",
        "--size=1280x720",
        "--duration=5",
        "--seed=0",
        "--wait=false",
        "--settings",
        '{"fast":true}',
    )
    api.generate.assert_called_once()
    args, kwargs = api.generate.call_args
    assert args == ("t2v", "007")
    kwargs = kwargs.copy()
    assert str(kwargs.pop("output")) == "clip.mp4"
    assert not kwargs.pop("images", ())
    assert kwargs == {
        "backend": "mixed",
        "model": "001",
        "overwrite": False,
        "dry_run": False,
        "negative_prompt": "fog",
        "size": "1280x720",
        "duration": 5,
        "seed": 0,
        "wait": False,
        "settings": {"fast": True},
    }
    assert capsys.readouterr().out == "a.mp4\nb.mp4\n"


def test_animate_uses_default_backend_and_keeps_image_literal(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("TWAT_VIDEO_BACKEND", "motion")
    image = "https://example.invalid/a,b.png"
    dispatch("animate", image, "--prompt", "pan", "--ratio", "16:9", "--overwrite=TRUE")
    args, kwargs = api.generate.call_args
    assert args == ("i2v", "pan")
    assert kwargs["images"] == (image,) and kwargs["backend"] == "motion"
    assert kwargs["ratio"] == "16:9" and kwargs["overwrite"] is True
    assert capsys.readouterr().out == "a.mp4\nb.mp4\n"


def test_animate_forwards_last_frame_as_second_image(api: SimpleNamespace, capsys: pytest.CaptureFixture) -> None:
    first = "https://example.invalid/first.png"
    last = "https://example.invalid/last.png?sig=private-last"
    api.generate.return_value.files = ()
    dispatch(
        "animate",
        first,
        "pan",
        "--backend=motion",
        f"--last-frame={last}",
        "--dry-run",
    )
    assert api.generate.call_args.kwargs["images"] == (first, last)
    out, err = capsys.readouterr()
    assert not out and err.count("<URL>") == 2 and "private-last" not in err


def test_python_adapters_return_original_result(api: SimpleNamespace) -> None:
    options = {"nested": [False, None]}
    assert twat_video.generate_video("fog", backend="mixed", custom=options) is api.generate.return_value
    assert api.generate.call_args.kwargs["custom"] is options
    assert twat_video.animate_image("in.png", "pan", backend="motion") is api.generate.return_value


def test_missing_backend_lists_video_choices(api: SimpleNamespace, capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit) as exc:
        dispatch("generate", "pan")
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert not out and "mixed" in err and "motion" in err and "still" not in err
    api.generate.assert_not_called()


def test_discovery_filters_video_capabilities(api: SimpleNamespace, capsys: pytest.CaptureFixture) -> None:
    dispatch("backends")
    out, err = capsys.readouterr()
    assert not err and "mixed" in out and "motion" in out and "still" not in out
    dispatch("models", "mixed")
    out, err = capsys.readouterr()
    assert not err and "clip" in out and "photo" not in out and "edit" not in out and "unspecified" in out
    with pytest.raises(SystemExit) as exc:
        dispatch("models", "still")
    assert exc.value.code
    api.list_models.assert_called_once_with("mixed")


@pytest.mark.parametrize("flag", ["--overwrite=yes", "--dry-run=1"])
def test_invalid_boolean_stops_before_generation(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    monkeypatch.setattr(sys, "argv", ["twat-video-generate", "pan", "--backend", "mixed", flag])
    with pytest.raises(SystemExit) as exc:
        cli.cmd_generate()
    assert exc.value.code == 2
    api.generate.assert_not_called()


@pytest.mark.parametrize(
    "args", [("generate", "pan", "--operation=i2v"), ("animate", "a.png", "pan", "--images=b.png")]
)
def test_conflicting_generation_flags_stop_before_dispatch(api: SimpleNamespace, args: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as exc:
        dispatch(*args, "--backend=mixed")
    assert exc.value.code == 2
    api.generate.assert_not_called()


@pytest.mark.parametrize("args", [("generate",), ("animate", "https://example.invalid/a.png?sig=private-value")])
def test_dry_run_shows_request_without_secrets(
    api: SimpleNamespace, capsys: pytest.CaptureFixture, args: tuple[str, ...]
) -> None:
    result = api.generate.return_value
    result.files = ()
    result.raw = {"prompt": "waves", "headers": {"Authorization": "Bearer private-value"}}
    dispatch(*args, "waves", "--backend", "mixed", "--dry-run", "--api-key", "private-value")
    assert api.generate.call_args.kwargs["dry_run"] is True
    out, err = capsys.readouterr()
    assert not out and "waves" in err and "private-value" not in err


@pytest.mark.parametrize("args", [("generate", "pan", "--backend", "mixed"), ("query", "mixed", "t2v:001")])
def test_pending_job_shows_collection_command(
    api: SimpleNamespace, capsys: pytest.CaptureFixture, args: tuple[str, ...]
) -> None:
    result = api.query.return_value
    result.files, result.job_id = (), "t2v:001"
    with pytest.raises(SystemExit) as exc:
        dispatch(*args)
    assert exc.value.code
    out, err = capsys.readouterr()
    assert not out and "twat-video query mixed t2v:001" in err
    assert api.generate.call_count + api.query.call_count == 1


def test_query_checks_once_and_prints_files(api: SimpleNamespace, capsys: pytest.CaptureFixture) -> None:
    dispatch("query", "mixed", "0007", "--output", "saved", "--overwrite=false")
    api.generate.assert_not_called()
    api.query.assert_called_once()
    args, kwargs = api.query.call_args
    assert args == ("mixed", "0007")
    assert str(kwargs["output"]) == "saved" and kwargs["overwrite"] is False
    assert capsys.readouterr().out == "a.mp4\nb.mp4\n"


def test_backend_when_explicitly_empty_then_reject_instead_of_using_environment(
    api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TWAT_VIDEO_BACKEND", "motion")
    with pytest.raises(genai.MissingBackendError):
        genai.generate_video("sky", backend="")
    api.generate.assert_not_called()


def test_models_when_labelled_by_kind_or_tool_then_list_only_video_models(api: SimpleNamespace) -> None:
    api.list_models.return_value = [
        {"id": "a", "kind": "images"},
        {"id": "b", "kind": "video"},
        {"id": "c", "tool": "create-video"},
        {"id": "d", "tool": "image-to-video"},
        {"id": "e", "tool": "create-audio"},
        {"id": "f", "tool": "create-image"},
        {"id": "g"},
        {"id": "h", "command": "text_to_image"},
        {"id": "i", "command": "image_to_video"},
    ]
    assert genai.video_models("mixed") == ["b", "c", "d", "g", "i"]


def test_generate_when_backend_only_quotes_then_print_quote_and_fail(
    api: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    api.generate.return_value = SimpleNamespace(
        backend="mixed",
        operation="t2v",
        files=(),
        job_id=None,
        raw={"quote": {"credits": 20}, "request_id": "quote-001", "token": "hidden"},
    )
    with pytest.raises(SystemExit) as stop:
        dispatch("generate", "waves", "--backend=mixed")
    streams = capsys.readouterr()
    assert stop.value.code == 1 and not streams.out
    assert "quote-001" in streams.err and '"credits": 20' in streams.err and "hidden" not in streams.err


@pytest.mark.parametrize("job_id", [None, "t2v:next"])
@pytest.mark.parametrize("command", ["generate", "query"])
def test_job_when_part_failed_then_keep_paths_report_and_fail(
    api: SimpleNamespace, capsys: pytest.CaptureFixture[str], command: str, job_id: str | None
) -> None:
    result = api.query.return_value
    result.job_id, result.raw = job_id, {"failures": ["Job 2: policy"], "token": "hidden"}
    with pytest.raises(SystemExit, match=r"^1$"):
        dispatch(*{"generate": ("generate", "sky", "--backend=mixed"), "query": ("query", "mixed", "first")}[command])
    out, err = capsys.readouterr()
    assert out == "a.mp4\nb.mp4\n" and "Job 2: policy" in err and "hidden" not in err
    assert ("twat-video query mixed t2v:next" in err) is bool(job_id)


def test_query_when_partly_finished_then_keep_paths_and_collection_command(
    api: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    api.query.return_value.job_id = "t2v:next"
    dispatch("query", "mixed", "first")
    out, err = capsys.readouterr()
    assert out == "a.mp4\nb.mp4\n" and "twat-video query mixed t2v:next" in err
