"""Proxy TCP conștient de MQTT care emulează o legătură defectă între clienți și broker.

Pe direcția client -> broker, fiecare pachet PUBLISH este, cu probabilitatea `loss`, ARUNCAT, iar conexiunea
este închisă (reset). Asta modelează o legătură care cade: TCP nu pierde date în mod silențios, MQTT 3.1.1
pierde mesaje doar când o conexiune se rupe. Comportamentul rezultat:
  * QoS 0: mesajul aruncat e pierdut definitiv;
  * QoS 1: clientul nu primește PUBACK, se reconectează și RETRANSMITE mesajul (flag DUP) => zero pierderi,
    dar latență mai mare și posibile duplicate (când PUBLISH ajunsese, dar conexiunea s-a rupt înainte de PUBACK).
Opțional adaugă `delay_ms` pe direcția client -> broker (latență de rețea simulată).
"""
from __future__ import annotations

import asyncio
import random


async def _read_packet(reader: asyncio.StreamReader) -> bytes | None:
    """Citește un pachet MQTT complet (antet fix + lungime variabilă + corp)."""
    first = await reader.read(1)
    if not first:
        return None
    mult, length, raw = 1, 0, b""
    while True:
        b = await reader.readexactly(1)
        raw += b
        length += (b[0] & 0x7F) * mult
        if not b[0] & 0x80:
            break
        mult *= 128
    return first + raw + (await reader.readexactly(length) if length else b"")


class LossyProxy:
    def __init__(self, listen_port: int, target_port: int, loss: float = 0.0, delay_ms: float = 0.0,
                 seed: int | None = None, target_host: str = "127.0.0.1"):
        self.listen_port, self.target = listen_port, (target_host, target_port)
        self.loss, self.delay = loss, delay_ms / 1000
        self.rng = random.Random(seed)
        self.dropped = self.forwarded_publish = self.resets = 0
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.listen_port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, c_reader, c_writer) -> None:
        try:
            b_reader, b_writer = await asyncio.open_connection(*self.target)
        except OSError:
            c_writer.close(); return

        async def to_broker():
            try:
                while (pkt := await _read_packet(c_reader)) is not None:
                    if (pkt[0] >> 4) == 3:                       # PUBLISH
                        if self.rng.random() < self.loss:
                            self.dropped += 1; self.resets += 1
                            return                               # aruncă pachetul și rupe conexiunea
                        self.forwarded_publish += 1
                    if self.delay:
                        await asyncio.sleep(self.delay)
                    b_writer.write(pkt); await b_writer.drain()
            except (asyncio.IncompleteReadError, ConnectionError):
                pass

        async def to_client():
            try:
                while data := await b_reader.read(65536):
                    if self.delay:
                        await asyncio.sleep(self.delay)
                    c_writer.write(data); await c_writer.drain()
            except ConnectionError:
                pass

        tasks = [asyncio.ensure_future(to_broker()), asyncio.ensure_future(to_client())]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in tasks:
            t.cancel()
        for w in (c_writer, b_writer):
            w.close()
