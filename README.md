# Haylou S30 Pro for Linux

Control your **Haylou S30 Pro** on Linux (BlueZ) from a tray icon:
ANC / Transparency / Normal, Game Mode, Anti-leak and battery.

> Linux port of [revolutedigital/haylou-s30-pro-windows](https://github.com/revolutedigital/haylou-s30-pro-windows). All credit for reverse-engineering the BLE protocol goes to the original author.

## Quick start

Download `haylou-s30-linux` from [Releases](../../releases), then:

```bash
chmod +x haylou-s30-linux && ./haylou-s30-linux
```

Pair the headphones first in your Bluetooth settings. It's fine if they're already connected as audio (A2DP).

## Run from source

```bash
# Debian/Ubuntu/MX
sudo apt install bluez python3-venv python3-tk
# Arch
sudo pacman -S bluez python tk

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py        # add --debug to see GATT and TX/RX packets
```

Tray icon missing on GNOME? Install the *AppIndicator* extension, plus `python3-gi` and `gir1.2-ayatanaappindicator3-0.1`, and create the venv with `--system-site-packages`.

Build the binary yourself with `./build.sh` (output: `dist/haylou-s30-linux`). Pushing a tag like `v1.0.0` builds it on GitHub Actions and attaches it to a release.

## Two MACs: Classic vs BLE

The headphones have **two addresses**: Classic/A2DP (audio) and BLE (control). They usually share a prefix but differ:

| Use | MAC |
|---|---|
| Audio (Classic/A2DP) | `A7:BC:8F:5B:7A:2C` |
| Control (BLE) | `A7:BC:8F:47:87:E1` |

The app finds the BLE address automatically and saves it to `~/.config/haylou-linux/config.json`. If it doesn't, set it manually:

```bash
python app.py --mac A7:BC:8F:47:87:E1    # or ./haylou-s30-linux --mac ...
```

You can also type it in the app window. To find it, run with `--debug` or use `bluetoothctl scan on` with the headphones on and out of the case.

## License

See the original project for license terms.
