"""How main.py behaves as a process: started, stopped and refused by the platform it runs on."""
import os
import pathlib
import signal
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SETTINGS = {"DISCORD_TOKEN": "", "DATABASE_URL": "", "CIVICRM_URL": "", "CIVICRM_API_KEY": ""}

# The bot with its Discord connection swapped for a wait, so nothing here reaches Discord
FAKE_BOT = """
import asyncio, main

async def start(token, **kwargs):
    print("started", flush=True)
    await asyncio.sleep(30)

async def close():
    print("closed", flush=True)

main.bot.start = start
main.bot.close = close
main.run()
"""


def environment(**settings):
    # Every setting is present, even if empty, so a developer's local settings file never fills it in
    return {**os.environ, **SETTINGS, **settings}


@pytest.mark.parametrize("settings", [
    {},
    {"DISCORD_TOKEN": "not-a-token"},
    {"DATABASE_URL": "postgresql://nobody@localhost/none"},
])
def test_without_a_token_or_database_it_fails_with_a_clear_error(settings):
    result = subprocess.run(
        [sys.executable, "main.py"], cwd=ROOT, env=environment(**settings),
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 1
    assert "DISCORD_TOKEN or DATABASE_URL is not set" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("ignore_sigint", [False, True])
def test_sigterm_closes_the_bot_and_exits_cleanly(ignore_sigint):
    """Including when it's started with SIGINT ignored, as a shell script's background jobs are."""
    settings = environment(DISCORD_TOKEN="not-a-token", DATABASE_URL="postgresql://nobody@localhost/none")
    process = subprocess.Popen(
        [sys.executable, "-c", FAKE_BOT], cwd=ROOT, env=settings, stdout=subprocess.PIPE, text=True,
        preexec_fn=(lambda: signal.signal(signal.SIGINT, signal.SIG_IGN)) if ignore_sigint else None,
    )
    try:
        for line in process.stdout:
            if line.strip() == "started":
                break
        process.send_signal(signal.SIGTERM)
        output, _ = process.communicate(timeout=10)
    finally:
        process.kill()
    assert "closed" in output
    assert process.returncode == 0
