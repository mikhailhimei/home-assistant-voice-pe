# /// script
# requires-python = ">=3.11"
# dependencies = ["aioesphomeapi==46.25.1"]
# ///

"""Write the live ESPHome API log stream to rotating UTF-8 files."""

import argparse
import asyncio
import base64
from getpass import getpass
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

from aioesphomeapi import APIClient, LogLevel
from aioesphomeapi.api_pb2 import SubscribeLogsResponse
from aioesphomeapi.log_parser import parse_log_message
from aioesphomeapi.log_runner import async_run

LOGGER = logging.getLogger("voice_pe")


async def record_logs(address: str, port: int, noise_psk: str | None) -> None:
    client = APIClient(
        address=address,
        port=port,
        password=None,
        client_info="Voice PE file logger",
        noise_psk=noise_psk,
        provide_time=False,
    )

    def write_message(message: SubscribeLogsResponse) -> None:
        log_text = message.message.decode("utf-8", errors="backslashreplace")
        for line in parse_log_message(log_text, "", strip_ansi_escapes=True):
            LOGGER.info("%s", line)

    def connected() -> None:
        LOGGER.info("Subscribed to device logs from %s:%d", address, port)

    stop = await async_run(
        client,
        write_message,
        log_level=LogLevel.LOG_LEVEL_VERY_VERBOSE,
        dump_config=False,
        subscribe_states=False,
        on_connect=connected,
    )
    try:
        await asyncio.Event().wait()
    finally:
        await stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address", help="Voice PE IP address or hostname")
    parser.add_argument("--port", type=int, default=6053, help="ESPHome API port")
    parser.add_argument("--output", type=Path, default=Path("voice-pe.log"), help="Output file")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("The ESPHome API port must be between 1 and 65535.")

    noise_psk = os.environ.get("ESPHOME_NOISE_PSK")
    if noise_psk is None:
        if not sys.stdin.isatty():
            parser.error("Set ESPHOME_NOISE_PSK when running without an interactive terminal.")
        noise_psk = getpass("ESPHome API encryption key (Enter for unencrypted API): ").strip()
    if noise_psk:
        try:
            decoded_key = base64.b64decode(noise_psk, validate=True)
        except ValueError:
            decoded_key = b""
        if len(decoded_key) != 32:
            parser.error("The ESPHome API encryption key must be 32 bytes encoded in Base64.")

    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            args.output, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
    except OSError as error:
        parser.exit(1, f"Cannot open log file: {error}\n")

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s.%(msecs)03d %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[file_handler, console_handler],
    )

    print(f"Recording to {args.output.resolve()}. Press Ctrl+C to stop.", flush=True)
    LOGGER.info("Recording started for %s:%d", args.address, args.port)
    try:
        asyncio.run(record_logs(args.address, args.port, noise_psk or None))
    except KeyboardInterrupt:
        LOGGER.info("Recording stopped")


if __name__ == "__main__":
    main()
