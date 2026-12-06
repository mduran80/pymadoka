"""Unit tests for the RingMode codec (function 0x0310 / 0x4310).

Recovered from a Bluetooth HCI capture of the official app: the setting is
entry 11 of a 16-byte array, and a write sends 0xff on every other entry.
"""

from unittest.mock import AsyncMock

import pytest

from pymadoka.controller import Controller
from pymadoka.features.ringmode import RingModeEnum, RingModeStatus

SELECTOR = {0x01: b"\x02", 0x02: b"\xff", 0x03: b"\x01"}


def test_a_read_names_the_three_arrays():
    assert RingModeStatus().get_values() == SELECTOR | {
        0x30: b"",
        0xA0: b"",
        0xB0: b"",
    }


def test_a_write_leaves_every_other_entry_untouched():
    values = RingModeStatus(mode=RingModeEnum.HOTEL_2).get_values()

    expected = bytearray([0xFF] * 16)
    expected[11] = 2
    assert values == SELECTOR | {0x30: bytes(expected)}


@pytest.mark.parametrize("opened, flag", [(True, b"\x01"), (False, b"\x00")])
def test_a_session_command_carries_the_session_flag_only(opened, flag):
    assert RingModeStatus(session=opened).get_values() == {0xFE: flag}


def test_parses_the_mode_out_of_the_array():
    array = bytearray(16)
    array[11] = 1
    status = RingModeStatus()
    status.set_values({0x30: array, 0xA0: bytearray(16), 0xB0: bytearray(16)})

    assert status.mode is RingModeEnum.HOTEL_1


def test_a_session_response_carries_no_mode():
    status = RingModeStatus()
    status.set_values({0xFE: bytearray([0x01])})

    assert status.mode is None


@pytest.mark.asyncio
async def test_the_poll_skips_the_ring_mode():
    """Reading it opens and closes an edit session: three round trips."""
    controller = Controller("00:11:22:33:44:55")
    controller.ring_mode.query = AsyncMock()
    for name, feature in vars(controller).items():
        if name != "ring_mode" and hasattr(feature, "query"):
            feature.query = AsyncMock()

    await controller.update()

    controller.ring_mode.query.assert_not_called()
    controller.display.query.assert_awaited_once()


def _frame(cmd, params):
    body = bytearray()
    for pid, value in params:
        body += bytes([pid, len(value)]) + value
    return bytes([4 + len(body), 0x00, cmd >> 8, cmd & 0xFF]) + bytes(body)


def _arrays(mode):
    values = bytearray([0xFF, 0xFF, 0xFF, 3, 3, 3, 3, 0, 0, 9, 5, mode, 1, 0, 0, 0])
    return _frame(0x0310, [(0x30, bytes(values)), (0xA0, bytes(16)), (0xB0, bytes(16))])


@pytest.mark.asyncio
async def test_a_write_reads_the_page_first_inside_one_session():
    """The app opens, reads, writes, reads and closes. Without the first read
    a BRC1H answers the write with a one-byte 0x30 and does not apply it."""
    from pymadoka.features.ringmode import RingMode

    feature = RingMode(AsyncMock())
    sent = []
    session = _frame(0x4310, [(0xFE, b"\x01")])
    answers = iter([
        session,                                   # open
        _arrays(RingModeEnum.HOTEL_1),             # read
        _frame(0x4310, [(0x30, b"\x00")]),         # write
        _arrays(RingModeEnum.HOTEL_2),             # read back
        session,                                   # close
    ])

    async def send(cmd_id, payload):
        sent.append((cmd_id, bytes(payload)))
        return next(answers)

    feature._send_command = send

    result = await feature.update(RingModeStatus(mode=RingModeEnum.HOTEL_2))

    write = RingModeStatus(mode=RingModeEnum.HOTEL_2).serialize()
    assert sent == [
        (0x4310, bytes(RingModeStatus(session=True).serialize())),
        (0x0310, bytes(RingModeStatus().serialize())),
        (0x4310, bytes(write)),
        (0x0310, bytes(RingModeStatus().serialize())),
        (0x4310, bytes(RingModeStatus(session=False).serialize())),
    ]
    assert result.mode is RingModeEnum.HOTEL_2
    assert feature.status is result


@pytest.mark.asyncio
async def test_a_failed_write_still_closes_the_session():
    from pymadoka.features.ringmode import RingMode

    feature = RingMode(AsyncMock())
    sent = []
    session = _frame(0x4310, [(0xFE, b"\x01")])

    async def send(cmd_id, payload):
        sent.append(bytes(payload))
        if len(sent) == 3:
            raise TimeoutError
        return session if len(sent) != 2 else _arrays(RingModeEnum.NORMAL)

    feature._send_command = send

    with pytest.raises(TimeoutError):
        await feature.update(RingModeStatus(mode=RingModeEnum.HOTEL_1))

    assert sent[-1] == bytes(RingModeStatus(session=False).serialize())
