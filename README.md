# Haylou S30 Pro para Linux

Controle do fone **Haylou S30 Pro** no Linux (BlueZ), com ícone na bandeja:
ANC / Transparência / Normal, Game Mode, Anti-vazamento e bateria.

> Port para Linux do projeto original [revolutedigital/haylou-s30-pro-windows](https://github.com/revolutedigital/haylou-s30-pro-windows), que fez a engenharia reversa do protocolo BLE. Todos os créditos do protocolo vão para ele.

## Usar o executável

Baixe `haylou-s30-linux` na página de [Releases](../../releases) e rode:

```bash
chmod +x haylou-s30-linux && ./haylou-s30-linux
```

Pareie o fone antes pelas configurações de Bluetooth. Ele pode estar conectado como áudio (A2DP).

## Rodar pelo código-fonte

```bash
# Debian/Ubuntu/MX
sudo apt install bluez python3-venv python3-tk
# Arch
sudo pacman -S bluez python tk

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py            # --debug para ver GATT e pacotes TX/RX
```

Bandeja no GNOME: extensão *AppIndicator*. Se o ícone não aparecer, instale `python3-gi` e `gir1.2-ayatanaappindicator3-0.1` e crie o venv com `--system-site-packages`.

Para gerar o binário: `./build.sh` (saída em `dist/haylou-s30-linux`). Ao criar uma tag `vX.Y.Z`, o GitHub Actions gera o binário e o anexa à release.

## Dois MACs: Classic vs BLE

O fone tem **dois endereços**: o de áudio Classic/A2DP e o BLE usado para controle. Costumam ter o mesmo prefixo, mas são diferentes. Exemplo:

| Uso | MAC |
|---|---|
| Áudio (Classic/A2DP) | `A7:BC:8F:5B:7A:2C` |
| Controle (BLE) | `A7:BC:8F:47:87:E1` |

O app procura o BLE sozinho (anúncio do serviço, nome ou mesmo prefixo do fone pareado) e salva o endereço em `~/.config/haylou-linux/config.json`. Se não achar, informe o MAC BLE manualmente:

```bash
python app.py --mac A7:BC:8F:47:87:E1     # ou ./haylou-s30-linux --mac ...
```

Também dá para digitar na janela, no campo "MAC do fone". Para descobrir o MAC BLE, rode `--debug` ou use `bluetoothctl scan on` (e `bluetoothctl devices`) com o fone ligado e fora do case.

## Licença

Veja o projeto original para os termos de licença.
