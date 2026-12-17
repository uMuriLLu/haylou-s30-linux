"""
Haylou S30 Pro - protocolo BLE para Linux/BlueZ (bleak).

Frames e UUIDs portados de app/haylou_protocol.py e app/haylou_flet.py do
projeto original (Windows). Regras mantidas do original:
  * start_notify em CF06 ANTES de qualquer escrita;
  * todas as escritas em CF05 usam response=False (WriteWithoutResponse);
  * "handshake" = GET_BATTERY + GET_ALL (run info), ambos response=False.

Frame de comando: aabbcc 80 08 [len_hi len_lo] [sn] [02 attr valor] ddeeff
Frame de leitura: aabbcc C0 [op] [len_hi len_lo] [sn] [params] ddeeff
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Callable, Optional

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakDBusError, BleakDeviceNotFoundError, BleakError

log = logging.getLogger("haylou")

# ───────────────────────── UUIDs GATT ─────────────────────────
CF_SERVICE = "0000cf00-0000-1000-8000-00805f9b34fb"  # serviço de controle (prefixo cf00 do original)
CF_WRITE = "0000cf05-0000-1000-8000-00805f9b34fb"    # escrita (response=False)
CF_NOTIFY = "0000cf06-0000-1000-8000-00805f9b34fb"   # notificações
ADDR_HINTS = ("BB:AD:EE",)                           # OUI Haylou (do original)
NAME_HINTS = ("haylou", "s30")

# ───────────────────────── Frames ─────────────────────────
HEADER = bytes([0xAA, 0xBB, 0xCC])
FOOTER = bytes([0xDD, 0xEE, 0xFF])
TYPE_WRITE, TYPE_READ = 0x80, 0xC0
CMD_SET_INFO, CMD_GET_INFO, CMD_GET_RUN_INFO = 0x08, 0x02, 0x09

ATTR_ANC, ATTR_GAME, ATTR_ANTILEAK = 0x04, 0x05, 0x07
ATTR_BATTERY = 4

ANC_NORMAL, ANC_ANC, ANC_TRANSPARENCY = 0, 1, 2
ANC_NAMES = {0: "Normal", 1: "ANC", 2: "Transparência"}

ORD_ANC, ORD_GAME, ORD_LEAK = 0x09, 0x0B, 0x0F
RUNINFO_ALL = 512 | 1024 | 2048 | 4096 | 32768 | 262144 | 524288 | 1048576 | 2097152


def _framed(type_: int, op: int, params: bytes, sn: int) -> bytes:
    n = len(params) + 1
    return HEADER + bytes([type_, op, (n >> 8) & 0xFF, n & 0xFF, sn]) + params + FOOTER


def build_set(attr_id: int, value: int, sn: int = 1) -> bytes:
    return _framed(TYPE_WRITE, CMD_SET_INFO, bytes([0x02, attr_id, value]), sn)


def build_set_anc(mode: int, sn: int = 1) -> bytes:
    return build_set(ATTR_ANC, mode, sn)


def build_set_game(on: bool, sn: int = 1) -> bytes:
    return build_set(ATTR_GAME, 1 if on else 0, sn)


def build_set_antileak(on: bool, sn: int = 1) -> bytes:
    return build_set(ATTR_ANTILEAK, 1 if on else 0, sn)


def build_get_battery(sn: int = 0x02) -> bytes:
    return _framed(TYPE_READ, CMD_GET_INFO, bytes([0, 0, 0, ATTR_BATTERY]), sn)


def build_get_runinfo(bitmask: int, sn: int = 0x09) -> bytes:
    params = bytes([(bitmask >> 24) & 0xFF, (bitmask >> 16) & 0xFF,
                    (bitmask >> 8) & 0xFF, bitmask & 0xFF])
    return _framed(TYPE_READ, CMD_GET_RUN_INFO, params, sn)


def build_get_all(sn: int = 0x09) -> bytes:
    return build_get_runinfo(RUNINFO_ALL, sn)


def is_valid_frame(f: bytes) -> bool:
    return len(f) >= 6 and f[:3] == HEADER and f[-3:] == FOOTER


def parse_attr(frame: bytes, ordinal: int) -> Optional[int]:
    if len(frame) < 6 or frame[4] != 0x09:
        return None
    k = frame.find(bytes([0x02, ordinal]))
    if k >= 0 and k + 2 < len(frame):
        v = frame[k + 2]
        if v != 0xFF:
            return v
    return None


def parse_game_mode(frame: bytes) -> Optional[bool]:
    v = parse_attr(frame, ORD_GAME)
    return bool(v) if v in (0, 1) else None


def parse_battery(frame: bytes) -> Optional[int]:
    if len(frame) < 6:
        return None
    if frame[4] == CMD_GET_INFO:
        i = frame.rfind(b"\x02\x02")
        if i >= 0 and i + 2 < len(frame) - 3 + 1:
            pct = frame[i + 2]
            if 0 < pct <= 100:
                return pct
        pct = frame[-4]
        return pct if 0 < pct <= 100 else None
    i = frame.find(b"\x02\x05")
    if i >= 0 and i + 2 < len(frame):
        pct = frame[i + 2]
        if 0 < pct <= 100:
            return pct
    return None


def parse_anc_mode(frame: bytes) -> Optional[int]:
    if len(frame) < 6:
        return None
    op = frame[4]
    if op == 0x09:
        markers = (b"\x02\x09",)
    elif op == 0x0E:
        markers = (b"\x02\x08",)
    else:
        markers = (b"\x02\x08", b"\x02\x09")
    for m in markers:
        k = frame.find(m)
        if k >= 0 and k + 2 < len(frame) and frame[k + 2] in ANC_NAMES:
            return frame[k + 2]
    return None


def hexs(b: bytes) -> str:
    return b.hex(" ")


# ───────────────────────── Descoberta ─────────────────────────
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


def _looks_haylou(addr: str, name: Optional[str]) -> bool:
    if addr.upper().startswith(ADDR_HINTS):
        return True
    n = (name or "").lower()
    return any(h in n for h in NAME_HINTS)


async def _run(*args: str, timeout: float = 5.0) -> str:
    try:
        p = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
        return out.decode(errors="replace")
    except (FileNotFoundError, asyncio.TimeoutError, OSError) as e:
        log.debug("comando %s falhou: %s", args, e)
        return ""


async def bluez_paired_candidates() -> list[tuple[str, str]]:
    """Dispositivos pareados/conhecidos no BlueZ (funciona com fone já em A2DP)."""
    out = await _run("bluetoothctl", "devices", "Paired") or await _run("bluetoothctl", "devices")
    cands = []
    for line in out.splitlines():
        m = re.match(r"Device\s+((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\s*(.*)", line.strip())
        if not m:
            continue
        addr, name = m.group(1).upper(), m.group(2)
        if _looks_haylou(addr, name):
            cands.append((addr, name))
            continue
        info = (await _run("bluetoothctl", "info", addr)).lower()
        if "0000cf00" in info or "0000cf06" in info:  # anuncia o serviço de controle
            cands.append((addr, name))
    return cands


async def scan_candidates(timeout: float = 8.0, ref_ouis: tuple[str, ...] = (),
                          exclude: tuple[str, ...] = ()) -> list[tuple[BLEDevice, str]]:
    """Scan BLE (anúncios reais, não o endereço Classic).

    Ranking: 3 = anuncia o Service UUID cf00; 2 = nome Haylou/S30;
    1 = mesmo OUI do fone pareado (ex. A7:BC:8F) ou OUI Haylou conhecido.
    Endereços Classic (`exclude`) são ignorados.
    """
    scored: dict[str, tuple[int, str, BLEDevice]] = {}
    try:
        res = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except Exception as e:  # noqa: BLE001
        log.warning("scan BLE falhou: %s", explain_error(e) if isinstance(e, BleakError) else e)
        return []
    for dev, adv in res.values():
        addr = dev.address.upper()
        if addr in exclude:
            continue
        name = adv.local_name or dev.name or ""
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        score = 0
        if CF_SERVICE in uuids or any(u.startswith("0000cf0") for u in uuids):
            score = 3
        elif any(h in name.lower() for h in NAME_HINTS):
            score = 2
        elif addr.startswith(ADDR_HINTS + ref_ouis):
            score = 1
        if score:
            scored[addr] = (score, name, dev)  # guarda o BLEDevice (o BlueZ esquece após o scan)
    ranked = sorted(scored.values(), key=lambda t: -t[0])
    return [(dev, n) for _s, n, dev in ranked]


async def discover(mac: Optional[str] = None) -> list[tuple[str, Optional[BLEDevice]]]:
    """Endereços candidatos, por prioridade:
    1. MAC manual/salvo (pode ser BLE);
    2. scan BLE (serviço cf00 > nome > mesmo OUI do fone pareado), excluindo o MAC Classic;
    3. por último, os endereços Classic pareados (só como fallback: muitos fones
       têm MAC BLE diferente do A2DP e conectar nele não expõe o serviço cf00).
    """
    paired = await bluez_paired_candidates()
    classic = tuple(a for a, _ in paired)
    ouis = tuple({a[:8] for a in classic})
    # (endereço, BLEDevice|None). O BLEDevice vem do scan e deve ser passado ao BleakClient.
    order: list[tuple[str, Optional[BLEDevice]]] = []
    seen: set[str] = set()

    def add(addr: str, dev: Optional[BLEDevice] = None) -> None:
        if addr not in seen:
            seen.add(addr)
            order.append((addr, dev))

    scanned = await scan_candidates(ref_ouis=ouis, exclude=classic)
    by_addr = {d.address.upper(): d for d, _ in scanned}
    if mac:
        add(mac.upper(), by_addr.get(mac.upper()))
    for a, n in paired:
        log.info("BlueZ pareado (Classic/A2DP): %s (%s)", a, n)
    for d, n in scanned:
        log.info("Scan BLE: %s (%s)", d.address, n)
        add(d.address.upper(), d)
    for a in classic:
        add(a)
    return order


# ───────────────────────── Link BLE ─────────────────────────
def explain_error(e: BaseException) -> str:
    s = str(e)
    low = s.lower()
    if isinstance(e, BleakDBusError):
        t = (e.dbus_error or "")
        if "InProgress" in t or "inprogress" in low:
            return f"BlueZ: operação já em andamento (org.bluez.Error.InProgress): {s}. Aguarde e tente de novo."
        if "NotPermitted" in t or "NotAuthorized" in t or "permission" in low:
            return (f"BlueZ: permissão negada ({t}): {s}. Verifique se o dispositivo está pareado/confiável "
                    "(bluetoothctl trust <MAC>) e se outro app não está usando a característica.")
        return f"BlueZ D-Bus {t}: {s}"
    if "inprogress" in low or "in progress" in low:
        return f"BlueZ: InProgress: {s}"
    if "permission" in low or "not permitted" in low or "notauthorized" in low:
        return f"BlueZ: permissão negada: {s}"
    return f"{type(e).__name__}: {s}"


class HaylouLink:
    """Conexão BLE persistente com o fone. Use dentro de um event loop asyncio."""

    def __init__(self, mac: Optional[str] = None, debug: bool = False,
                 on_status: Callable[[str, str], None] = lambda t, lvl: None,
                 on_battery: Callable[[int], None] = lambda v: None,
                 on_anc: Callable[[int], None] = lambda v: None,
                 on_game: Callable[[bool], None] = lambda v: None,
                 on_leak: Callable[[bool], None] = lambda v: None,
                 on_device: Callable[[str], None] = lambda a: None):
        self.mac = mac
        self.debug = debug
        self.on_status, self.on_battery, self.on_anc = on_status, on_battery, on_anc
        self.on_game, self.on_leak, self.on_device = on_game, on_leak, on_device
        self.client: Optional[BleakClient] = None
        self._lock = asyncio.Lock()
        self.address: Optional[str] = None

    @property
    def connected(self) -> bool:
        return bool(self.client and self.client.is_connected)

    # ── helpers ──
    def _dump_services(self) -> None:
        print("=== GATT Services/Characteristics ===")
        for svc in self.client.services:
            print(f"[Service] {svc.uuid}  ({svc.description})")
            for ch in svc.characteristics:
                print(f"    [Char] {ch.uuid}  props={','.join(ch.properties)}  handle={ch.handle}")
                for d in ch.descriptors:
                    print(f"        [Desc] {d.uuid}")
        print("=====================================")

    def _has_control(self) -> bool:
        try:
            for svc in self.client.services:
                if svc.uuid.lower() == CF_SERVICE:
                    return True
                for ch in svc.characteristics:
                    if ch.uuid.lower() == CF_NOTIFY:
                        return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _notify(self, _sender, data: bytearray) -> None:
        b = bytes(data)
        if self.debug:
            print(f"RX << {hexs(b)}")
        p = parse_battery(b)
        if p is not None:
            self.on_battery(p)
        m = parse_anc_mode(b)
        if m is not None:
            self.on_anc(m)
        g = parse_game_mode(b)
        if g is not None:
            self.on_game(g)
        lk = parse_attr(b, ORD_LEAK)
        if lk in (0, 1):
            self.on_leak(bool(lk))

    async def _write(self, frame: bytes) -> bool:
        """Escreve em CF05 com response=False (igual ao original)."""
        if self.debug:
            print(f"TX >> {hexs(frame)}")
        try:
            await self.client.write_gatt_char(CF_WRITE, frame, response=False)
            return True
        except (BleakError, OSError) as e:
            msg = explain_error(e)
            log.error("Falha ao escrever em CF05: %s", msg)
            self.on_status(msg, "error")
            return False

    # ── conexão ──
    async def connect(self) -> bool:
        async with self._lock:
            if self.connected and self._has_control():
                return True
            self.on_status("Procurando fone...", "warn")
            for addr, dev in await discover(self.mac):
                if await self._try(addr, dev):
                    return True
            self.on_status("Fone não encontrado. Defina o MAC manualmente.", "error")
            return False

    async def _open(self, addr: str, dev: Optional[BLEDevice]) -> Optional[BleakClient]:
        """Conecta preferindo o BLEDevice do scan; se o BlueZ não conhecer o
        endereço (DeviceNotFound), refaz um scan direcionado e usa o BLEDevice."""
        client = BleakClient(dev or addr, timeout=10.0)
        try:
            await client.connect()
            return client
        except BleakDeviceNotFoundError:
            log.info("%s fora do cache do BlueZ; scan direcionado (8s)...", addr)
        except (BleakError, asyncio.TimeoutError, OSError) as e:
            log.warning("Conexão a %s falhou: %s", addr, explain_error(e))
            return None
        found = await BleakScanner.find_device_by_address(addr, timeout=8.0)
        if found is None:
            log.warning("%s não encontrado no scan direcionado.", addr)
            return None
        client = BleakClient(found, timeout=10.0)
        try:
            await client.connect()
            return client
        except (BleakError, asyncio.TimeoutError, OSError) as e:
            log.warning("Conexão a %s falhou: %s", addr, explain_error(e))
            return None

    async def _try(self, addr: str, dev: Optional[BLEDevice] = None) -> bool:
        log.info("Conectando em %s ...", addr)
        client = await self._open(addr, dev)
        if client is None:
            return False
        self.client = client
        if self.debug:
            self._dump_services()
        if not self._has_control():
            log.warning("%s conectou mas sem serviço de controle (cf00/cf06).", addr)
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.client = None
            return False
        # 1) notificações ANTES de qualquer escrita
        try:
            await client.start_notify(CF_NOTIFY, self._notify)
            log.info("start_notify(CF06) ativo")
        except (BleakError, OSError) as e:
            msg = explain_error(e)
            log.error("start_notify falhou: %s", msg)
            self.on_status(msg, "error")
            await client.disconnect()
            self.client = None
            return False
        self.address = addr
        self.on_device(addr)
        self.on_status("Conectado", "ok")
        # 2) handshake (igual ao original): bateria + estado completo
        await self.refresh()
        return True

    async def disconnect(self) -> None:
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self.client = None

    async def ensure(self) -> bool:
        return self.connected and self._has_control() or await self.connect()

    # ── comandos ──
    async def refresh(self) -> None:
        if not self.connected:
            return
        await self._write(build_get_battery())
        await self._write(build_get_all())

    async def _cmd(self, frame: bytes, label: str) -> None:
        if not await self.ensure():
            return
        if await self._write(frame):
            self.on_status(label, "ok")
        else:
            await self.disconnect()

    async def set_anc(self, mode: int) -> None:
        await self._cmd(build_set_anc(mode), ANC_NAMES.get(mode, str(mode)))

    async def set_game(self, on: bool) -> None:
        await self._cmd(build_set_game(on), f"Game Mode {'ON' if on else 'OFF'}")

    async def set_antileak(self, on: bool) -> None:
        await self._cmd(build_set_antileak(on), f"Anti-vazamento {'ON' if on else 'OFF'}")
