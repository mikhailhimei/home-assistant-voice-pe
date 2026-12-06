"""Record the live ESPHome logs of a Voice PE in Home Assistant."""

import logging
from logging.handlers import QueueHandler, QueueListener
from pathlib import Path
from queue import SimpleQueue

from aioesphomeapi import APIClient, LogLevel, ReconnectLogic
from aioesphomeapi.api_pb2 import SubscribeLogsResponse
from aioesphomeapi.log_parser import parse_log_message
import voluptuous as vol

from homeassistant.components.esphome.const import CONF_DEVICE_NAME, CONF_NOISE_PSK
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_PASSWORD, CONF_PORT, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

DOMAIN = "voice_pe_logger"
_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = vol.Schema(
    {DOMAIN: vol.Schema({vol.Required(CONF_DEVICE): cv.string})},
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Subscribe on startup using the selected device's ESPHome configuration."""
    device = config[DOMAIN][CONF_DEVICE]
    entries = [
        entry
        for entry in hass.config_entries.async_entries("esphome")
        if entry.disabled_by is None
        and device in (entry.data.get(CONF_DEVICE_NAME), entry.data.get(CONF_HOST))
    ]
    if len(entries) != 1:
        _LOGGER.error("Expected one enabled ESPHome entry for %s, found %d", device, len(entries))
        return False

    entry_data = entries[0].data
    client = APIClient(
        address=entry_data[CONF_HOST],
        port=entry_data[CONF_PORT],
        password=entry_data.get(CONF_PASSWORD),
        noise_psk=entry_data.get(CONF_NOISE_PSK),
        expected_name=entry_data.get(CONF_DEVICE_NAME),
        client_info="Voice PE file logger (Home Assistant)",
        provide_time=False,
    )

    path = Path(hass.config.path("voice-pe.log"))
    try:
        file_handler = await hass.async_add_executor_job(logging.FileHandler, path, "a", "utf-8")
    except OSError as error:
        _LOGGER.error("Cannot open %s: %s", path, error)
        return False
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    queue = SimpleQueue()
    listener = QueueListener(queue, file_handler)
    file_logger = logging.Logger(DOMAIN, logging.INFO)
    file_logger.addHandler(QueueHandler(queue))
    listener.start()

    def write_message(message: SubscribeLogsResponse) -> None:
        log_text = message.message.decode("utf-8", errors="backslashreplace")
        for line in parse_log_message(log_text, "", strip_ansi_escapes=True):
            file_logger.info("%s", line)

    async def connected() -> None:
        client.subscribe_logs(
            write_message,
            log_level=LogLevel.LOG_LEVEL_VERY_VERBOSE,
            dump_config=False,
        )
        file_logger.info("Subscribed to logs from %s", device)

    async def disconnected(expected: bool) -> None:
        file_logger.info("Disconnected from %s (expected: %s)", device, expected)

    async def connect_error(error: Exception) -> None:
        file_logger.warning("Could not connect to %s: %s", device, error)

    reconnect = ReconnectLogic(
        client=client,
        on_connect=connected,
        on_disconnect=disconnected,
        on_connect_error=connect_error,
    )

    def close_file() -> None:
        listener.stop()
        file_handler.close()

    async def stop(_event: Event | None) -> None:
        try:
            await reconnect.stop()
            await client.disconnect()
        finally:
            file_logger.info("Recording stopped for %s", device)
            await hass.async_add_executor_job(close_file)

    file_logger.info("Recording started for %s", device)
    try:
        await reconnect.start()
    except Exception:
        await stop(None)
        raise
    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop)
    return True
