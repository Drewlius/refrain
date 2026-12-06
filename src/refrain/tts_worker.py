"""Isolated TTS batch worker. Exiting releases every CPU and GPU resource."""

import multiprocessing
import queue

from .tts import synthesize_announcement

IDLE_SECONDS = 15


def serve(jobs, results, idle_seconds=IDLE_SECONDS, synthesizer=None):
    synthesize = synthesizer or synthesize_announcement
    try:
        while True:
            try:
                item = jobs.get(timeout=idle_seconds)
            except queue.Empty:
                results.send({"worker_done": True})
                break
            try:
                _engine, wav, duration = synthesize(item["text"])
            except Exception as exc:
                results.send({"item": item, "error": str(exc)})
            else:
                results.send({"item": item, "wav": wav, "duration": duration})
    finally:
        results.close()


def _one_shot(text, engine, results):
    try:
        used, wav, duration = synthesize_announcement(
            text,
            engine=engine,
            status=lambda message: results.send({"status": message}),
        )
    except Exception as exc:
        results.send({"error": str(exc)})
    else:
        results.send({"engine": used, "wav": wav, "duration": duration})
    finally:
        results.close()


def isolated_announcement(text, engine=None, status=None):
    """Generate in a child process and reap it before returning."""
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    process = context.Process(target=_one_shot, args=(text, engine, writer), daemon=True)
    process.start()
    writer.close()
    result = None
    try:
        while result is None:
            try:
                message = reader.recv()
            except EOFError:
                break
            if "status" in message:
                if status is not None:
                    status(message["status"])
            else:
                result = message
    finally:
        reader.close()
        process.join(timeout=1)
        if process.is_alive():
            process.terminate()
            process.join()
    if result is None:
        raise RuntimeError("TTS worker exited without producing audio")
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["engine"], result["wav"], result["duration"]
