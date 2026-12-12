"""Assignment CLI composition root."""

import argparse
import sys
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

from jsonschema import ValidationError

from ..agent.provider import ProviderFailure
from ..agent.runner import NavigationAgent
from ..agent.state import DirectoryObstacles
from ..scene_input import MalformedInput, parse_scene
from .config import ConfigurationError, configured_provider, load_environment
from .files import prepare_output, read_json
from .logging import JsonlLog
from .results import ResultWriter, error_result
from .session import Session, SessionError, SessionRepository

LOG_PATH = Path("logs/agent.jsonl")


def _check_paths(source: Path, out: Path, repository: SessionRepository | None) -> None:
    # The input and secrets are never writable destinations. Detect existing
    # hard links as well as relative aliases and symlinks.
    protected = (source, Path(".env"))
    destinations = [out, LOG_PATH]
    if repository is not None:
        destinations.extend((repository.path, repository.lock_path))
    seen = list(protected)
    for path in destinations:
        for previous in seen:
            if path.resolve() == previous.resolve() or (
                path.exists() and previous.exists() and path.samefile(previous)
            ):
                raise OSError("Input, output, log and session paths must be distinct.")
        seen.append(path)


def _load_session(source: Path, repo: SessionRepository | None) -> Session:
    session = repo.load(source) if repo is not None else None
    if session is not None:
        return session
    try:
        return Session.new(source, parse_scene(read_json(source)))
    except (OSError, ValueError, RecursionError):
        raise MalformedInput("Scene file is missing, unreadable, or malformed.") from None


def _run(args, source, repo, logger, request_id, writer, *, planners=None) -> dict:
    context = repo.locked() if repo is not None else nullcontext()
    scene = None
    try:
        with context:
            session = _load_session(source, repo)
            scene = session.scene
            logger.session_id = session.id if repo else None
            logger.event("request_started")
            try:
                if not args.request.strip() or len(args.request) > 8192:
                    raise MalformedInput("Request must contain 1–8192 characters of text.")
                env = load_environment(Path(".env"))
                provider = configured_provider(
                    env, usage_sink=lambda usage: logger.event("provider_usage", **usage),
                    transport_sink=lambda data: logger.event("provider_transport", **data),
                    wait_sink=lambda seconds: logger.event("provider_throttle_wait", wait_ms=round(seconds * 1000, 3)),
                )
                outcome = NavigationAgent(provider, planners=planners, event_sink=logger).run(
                    args.request, scene, obstacle_loader=DirectoryObstacles(session.directory),
                    request_id=request_id,
                )
                result = outcome.result
            except ConfigurationError as exc:
                result = error_result(args.request, "LLM_FAILURE", str(exc), scene)
            except ProviderFailure as exc:
                result = error_result(args.request, "LLM_FAILURE", exc.advice, scene)
            except MalformedInput as exc:
                result = error_result(args.request, "MALFORMED_INPUT", str(exc), scene)

            try:
                writer.write(args.out, result)
            except (ValidationError, ValueError):
                result = error_result(args.request, "OTHER", "The assembled result failed validation.", scene)
                writer.write(args.out, result)

            if repo is not None and result["status"] != "error":
                try:
                    repo.save(session, outcome.effective_scene, {
                        "request_id": request_id, "status": result["status"],
                        "attempts": result["attempts"], "preference": outcome.effective_scene.preference,
                    })
                except (OSError, ValueError):
                    result = error_result(args.request, "OTHER", "The session update could not be saved.",
                                          scene, result["attempts"])
                    writer.write(args.out, result)
                else:
                    try:
                        logger.event("session_committed")
                    except OSError:
                        print("Could not log the completed session update.", file=sys.stderr)
            return result
    except (MalformedInput, SessionError) as exc:
        logger.event("request_started")
        result = error_result(args.request, "MALFORMED_INPUT", str(exc), scene)
        writer.write(args.out, result)
        return result


def main(argv=None, *, planners=None) -> int:
    parser = argparse.ArgumentParser(description="Plan routes in a simulated 3D scene.")
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--session", type=Path)
    args = parser.parse_args(argv)
    try:
        source = args.scene.resolve()
        repo = SessionRepository(args.session) if args.session is not None else None
        _check_paths(source, args.out, repo)
        prepare_output(args.out)
    except (OSError, ValueError, RuntimeError):
        print("Could not prepare a safe result destination.", file=sys.stderr)
        return 1

    request_id = uuid4().hex
    writer = ResultWriter()
    try:
        logger = JsonlLog(LOG_PATH, request_id)
    except OSError:
        try:
            writer.write(args.out, error_result(args.request, "OTHER", "Execution logging is unavailable."))
        except OSError:
            print("Could not write the result file.", file=sys.stderr)
            return 1
        return 0

    with logger:
        try:
            result = _run(args, source, repo, logger, request_id, writer, planners=planners)
        except OSError:
            # An unavailable lock or logging resource can still be reported
            # when the distinct result destination remains writable.
            result = error_result(args.request, "OTHER", "An execution file could not be read or written.")
            try:
                writer.write(args.out, result)
            except OSError:
                print("Could not write the result file.", file=sys.stderr)
                return 1
        try:
            if result["status"] == "error":
                logger.event("request_error", code=result["error"]["code"])
            logger.event("request_completed", status=result["status"], attempts=result["attempts"])
            logger.sync()
        except OSError:
            print("Could not complete the execution log.", file=sys.stderr)
    return 0
