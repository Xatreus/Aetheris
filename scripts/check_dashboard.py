"""Exercise the real bundled assets in Chromium against an isolated local server."""

import argparse
import json
import os
import socket
import threading
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn
from playwright.sync_api import sync_playwright


async def synthetic(spec, messages, schema, timeout):
    turn = json.loads(messages[-1]["content"])
    if "available" in turn:
        return json.dumps({"next": turn["available"][0]}), {}
    history = turn["signals"].get("history", [])
    note = (
        "Question retained"
        if history and history[-1]["question"] == "What changed?"
        else "Check the measured release."
    )
    return json.dumps({"hypothesis": note, "evidence": ["release"]}), {}


def verify(root, output, channel):
    from sightline import providers
    from sightline.benchmark import benchmark
    from sightline.lab import load_classifiers
    from sightline.main import app

    if os.getenv("AETHERIS_MODE", "local") != "local" or os.getenv("AETHERIS_IDENTITIES"):
        raise RuntimeError("Only run against the local lab")
    os.environ["DATABASE_URL"] = "sqlite:///" + (root / "decisions.db").as_posix()
    os.environ.pop("AETHERIS_PROMETHEUS_URL", None)
    os.environ.pop("AETHERIS_OLLAMA_MODEL", None)
    os.environ.pop("AETHERIS_AI_TENANT", None)
    app.state.classifiers = load_classifiers(root)
    output.mkdir(exist_ok=True, parents=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", access_log=False, log_level="warning")
        )
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("Local API failed to start")
            stats = benchmark(sock.getsockname()[1])
            print("Loopback serving benchmark", stats)
            (output / "benchmark.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
            with sync_playwright() as runner:
                browser = runner.chromium.launch(channel=channel)
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.set_default_timeout(10000)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(url + "/dashboard")
                page.get_by_text("Release checks", exact=True).wait_for()
                options = page.locator("#pick option").all_text_contents()
                assert len(options) >= 2
                for name in ("compact", "challenger"):
                    page.select_option(
                        "#pick", label=next(x for x in options if x.startswith(name))
                    )
                    page.locator(".hero h2").filter(has_text=name).wait_for()
                page.screenshot(path=output / "preview.png")
                page.screenshot(path=output / "review.png", full_page=True)
                page.get_by_role("link", name="Model history").click()
                assert page.locator("tbody tr").count() >= 5
                page.get_by_role("link", name="Drift monitor").click()
                page.get_by_text("Controlled shift experiment").wait_for()
                page.screenshot(path=output / "drift.png", full_page=True)
                page.get_by_role("link", name="Investigation").click()
                page.get_by_role("button", name="Run investigation").click()
                page.get_by_text("Investigation trail").wait_for()
                page.get_by_text("Findings", exact=True).wait_for()
                page.screenshot(path=output / "investigation.png", full_page=True)
                page.get_by_role("button", name="Continue investigation").click()
                page.get_by_text("Since the last investigation").wait_for()
                with page.expect_download() as download:
                    page.get_by_text("Download report").click()
                report = json.loads(Path(download.value.path()).read_text())
                assert report["human_review_required"] and len(report["observations"]) >= 4
                assert "conversation_id" not in report
                page.get_by_role("button", name="Clear context").click()
                page.get_by_role("button", name="Run investigation").wait_for()
                with (
                    patch.object(
                        providers,
                        "available",
                        return_value=[
                            providers.Provider(n, "fake", "https://example.invalid", "synthetic")
                            for n in ("groq", "gemini")
                        ],
                    ),
                    patch.object(providers, "complete", new=synthetic),
                ):
                    page.reload()
                    page.get_by_role("link", name="Investigation").click()
                    page.get_by_label("Preferred provider").select_option("gemini")
                    page.locator("#question").fill("What changed?")
                    page.locator("#run").click()
                    page.get_by_text("Recent questions").wait_for()
                    assert "gemini" in page.locator(".turn").inner_text()
                    page.get_by_label("Preferred provider").select_option("groq")
                    page.locator("#question").fill("Which check should I repeat?")
                    page.locator("#run").click()
                    page.locator(".turn").nth(1).wait_for()
                    assert "groq" in page.locator(".turn").nth(1).inner_text()
                    assert "Question retained" in page.locator(".turn").nth(1).inner_text()
                    page.screenshot(path=output / "handoff.png", full_page=True)
                    page.locator("#forget").click()
                    page.get_by_text("Recent questions").wait_for(state="hidden")
                page.get_by_role("link", name="Try models").click()
                page.get_by_role("button", name="Try a sample").click()
                page.get_by_role("button", name="Predict").click()
                page.locator(".prediction").first.wait_for()
                assert page.locator(".prediction").count() == 3
                print("Sample predictions", page.locator(".prediction").all_text_contents())
                page.screenshot(path=output / "models.png", full_page=True)
                page.get_by_role("button", name="Clear").click()
                page.mouse.move(300, 400)
                page.locator("#pad").hover()
                page.mouse.down()
                pad = page.locator("#pad").bounding_box()
                page.mouse.move(pad["x"] + 130, pad["y"] + 240, steps=8)
                page.mouse.up()
                page.get_by_role("button", name="Predict").click()
                page.locator(".prediction").first.wait_for()
                page.set_viewport_size({"width": 390, "height": 844})
                for tab in [
                    "Model history",
                    "Drift monitor",
                    "Investigation",
                    "Try models",
                    "Release review",
                ]:
                    page.get_by_role("link", name=tab, exact=True).click()
                    page.get_by_role("heading", level=1, name=tab).wait_for()
                    assert page.evaluate(
                        "document.documentElement.scrollWidth <= window.innerWidth"
                    ), tab
                page.screenshot(path=output / "mobile.png", full_page=True)
                assert not errors, errors
                browser.close()
                print("Desktop and mobile journeys passed")
        finally:
            server.should_exit = True
            worker.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--channel")
    args = parser.parse_args()
    verify(args.workspace.resolve(), args.output, args.channel)
