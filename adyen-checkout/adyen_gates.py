#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ADYEN GATE SELECTOR . BY HACHEJOTA
==================================
Selector de gates estilo adyen-chk.py:

  [1] ADYEN AUTH CCN
  [2] ADYEN CCN CHARGED

Lee las tarjetas de un .txt (una por linea) y muestra una linea por
tarjeta: [LIVE] / [DEAD] / [ERROR]. Sin responses, solo approved/declined.
"""

import os
import re
import sys
import time
import subprocess
from datetime import datetime

# ─── Colores ───────────────────────────────────────────────────────────────
try:
    import colorama
    colorama.init()  # traduce ANSI a colores nativos en Windows
except Exception:
    pass

R = "\033[0m"
RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
BLUE = "\033[94m"
MAGENTA = "\033[95m"
CYAN = "\033[96m"
WHITE = "\033[97m"
BOLD = "\033[1m"
DIM = "\033[2m"

SEP = "." * 60

# ─── Rutas ──────────────────────────────────────────────────────────────────
HERE = os.path.dirname(os.path.abspath(__file__))
GIRO_SCRIPT = os.path.join(HERE, "giro_checkout.py")
MARSHALL_SCRIPT = os.path.join(HERE, "marshall_checkout_v1.py")

RESULTS_DIR = os.path.join(HERE, "HacheAdyen")
os.makedirs(RESULTS_DIR, exist_ok=True)

APPROVED_FILE = os.path.join(RESULTS_DIR, "approved.txt")
DECLINED_FILE = os.path.join(RESULTS_DIR, "declined.txt")
ERROR_FILE = os.path.join(RESULTS_DIR, "error.txt")

TIMEOUT = 900  # 15 min por tarjeta


def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def print_banner():
    print(f"{BOLD}{CYAN}{SEP}{R}")
    print(f"{BOLD}{WHITE}{'ADYEN GATE SELECTOR . BY HACHEJOTA'.center(60)}{R}")
    print(f"{BOLD}{MAGENTA}{'TELEGRAM: @hjofc20'.center(60)}{R}")
    print(f"{BOLD}{CYAN}{SEP}{R}")


# ─── Entrada ────────────────────────────────────────────────────────────────
def ask_gate():
    print(f"\n  {BOLD}{CYAN}{SEP}{R}")
    print(f"  {BOLD}Elige el gate:{R}")
    print(f"  {WHITE}[1]{R} ADYEN AUTH CCN")
    print(f"  {WHITE}[2]{R} ADYEN CCN CHARGED")
    print(f"  {BOLD}{CYAN}{SEP}{R}")
    while True:
        try:
            op = input(f"  {CYAN}Gate [1/2]: {R}").strip()
        except EOFError:
            return None, None
        if op == "1":
            return "auth", GIRO_SCRIPT
        if op == "2":
            return "charged", MARSHALL_SCRIPT
        print(f"  {RED}Opcion invalida.{R}")


def ask_proxy():
    try:
        r = input(f"\n  {CYAN}¿Usar proxy? [s/N]: {R}").strip().lower()
    except EOFError:
        return None
    if r not in ("s", "si", "sí", "y", "yes"):
        return None
    while True:
        try:
            p = input(f"  {CYAN}Proxy (ip:port:user:pass): {R}").strip()
        except EOFError:
            return None
        if len(p.split(":")) == 4:
            return p
        print(f"  {RED}Formato invalido. Debe ser ip:port:user:pass{R}")


def ask_txt_path():
    excluir = {os.path.basename(APPROVED_FILE), os.path.basename(DECLINED_FILE),
               os.path.basename(ERROR_FILE)}
    txts = sorted(f for f in os.listdir(HERE)
                  if f.lower().endswith(".txt") and f not in excluir)

    print(f"\n  {BOLD}{CYAN}{SEP}{R}")
    if not txts:
        print(f"  {YELLOW}No hay archivos .txt en esta carpeta.{R}")
    else:
        print(f"  {BOLD}Archivos .txt disponibles:{R}")
        for i, f in enumerate(txts, 1):
            print(f"  {WHITE}[{i}]{R} {f}")
    print(f"  {BOLD}{CYAN}{SEP}{R}")

    while True:
        try:
            op = input(f"  {CYAN}Elige un numero o escribe la ruta: {R}").strip()
        except EOFError:
            return None
        if not op:
            print(f"  {RED}Ingresa un numero o una ruta.{R}")
            continue
        token = op.split()[0]
        if token.isdigit():
            n = int(token)
            if 1 <= n <= len(txts):
                return os.path.join(HERE, txts[n - 1])
            print(f"  {RED}Numero fuera de rango.{R}")
        else:
            ruta = op
            if os.path.exists(ruta):
                return ruta
            ruta_local = os.path.join(HERE, ruta)
            if os.path.exists(ruta_local):
                return ruta_local
            print(f"  {RED}No se encontro: {ruta}{R}")


def _read_file(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw.decode("utf-8-sig")
    return raw.decode("utf-8")


def load_cards(path):
    if not path or not os.path.exists(path):
        print(f"{RED}No se encontro: {path}{R}")
        sys.exit(1)
    text = _read_file(path)
    lines = [l.strip() for l in text.splitlines()
             if l.strip() and "|" in l and not l.startswith("#")]
    if not lines:
        print(f"{RED}Archivo vacio o sin tarjetas validas{R}")
        sys.exit(1)
    return lines


def dedupe(cards):
    seen = set()
    out = []
    for c in cards:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


# ─── Ejecucion del gate ─────────────────────────────────────────────────────
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _clean(text):
    return ANSI_RE.sub("", text or "")


def parse_output(out, gate):
    """Clasifica la salida del script invocado. Devuelve (tag, status, detail)."""
    clean = _clean(out)
    lines = [l.strip() for l in clean.splitlines() if l.strip()]

    if "[APPROVED]" in clean:
        order = None
        if gate == "charged":
            m = re.search(r'"orderNumber"\s*:\s*"([^"]+)"', clean)
            if m:
                order = m.group(1)
        else:
            for l in lines:
                if "[APPROVED]" in l:
                    m = re.search(r"\[APPROVED\]\s*Order:\s*(\S+)", l)
                    if m:
                        order = m.group(1)
                    break
        detail = f"approved | {order}" if order else "approved"
        return "LIVE", "approved", detail

    if "[DECLINED]" in clean:
        detail = "declined"
        for i, l in enumerate(lines):
            if "[DECLINED]" in l:
                rest = l.split("[DECLINED]", 1)[1].strip()
                if rest:
                    detail = rest
                elif i + 1 < len(lines):
                    detail = lines[i + 1].strip()
                break
        if not detail:
            m = re.search(r"Error:\s*(.+)", clean)
            detail = m.group(1).strip() if m else "declined"
        return "DEAD", "declined", detail

    # Ni aprobado ni declinado: error del script
    last = lines[-1] if lines else "sin respuesta"
    return "ERROR", "error", last[:200]


def save_result(path, card, status, detail):
    line = f"{card} | {status} | {detail} | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def run_card(card, gate, script, index, total, proxy=None):
    t0 = time.time()
    env = os.environ.copy()
    if proxy:
        env["ADYEN_PROXY"] = proxy
    try:
        proc = subprocess.run(
            [sys.executable, script, card],
            cwd=HERE,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        elapsed = round(time.time() - t0, 2)
        return {"tag": "ERROR", "status": "error", "detail": "timeout", "time": elapsed}
    except Exception as e:
        elapsed = round(time.time() - t0, 2)
        return {"tag": "ERROR", "status": "error",
                "detail": f"{type(e).__name__}: {e}"[:200], "time": elapsed}

    elapsed = round(time.time() - t0, 2)
    tag, status, detail = parse_output(out, gate)
    return {"tag": tag, "status": status, "detail": detail, "time": elapsed}


# ─── Main ───────────────────────────────────────────────────────────────────
def main():
    clear_screen()
    print_banner()

    gate = script = None

    # Gate por argumento: python adyen_gates.py 1|2 [ruta.txt]
    if len(sys.argv) > 1 and sys.argv[1] in ("1", "2"):
        if sys.argv[1] == "1":
            gate, script = "auth", GIRO_SCRIPT
        else:
            gate, script = "charged", MARSHALL_SCRIPT

    if not script:
        gate, script = ask_gate()
    if not script:
        return

    if not os.path.exists(script):
        print(f"{RED}No se encontro el script: {script}{R}")
        sys.exit(1)

    # Archivo de tarjetas por argumento o menu
    txt_path = None
    if len(sys.argv) > 2:
        txt_path = sys.argv[2]
        if not os.path.exists(txt_path):
            local = os.path.join(HERE, txt_path)
            txt_path = local if os.path.exists(local) else txt_path
    else:
        txt_path = ask_txt_path()

    cards = dedupe(load_cards(txt_path))

    proxy = ask_proxy()
    proxy_text = f"{GREEN}ON{R}" if proxy else f"{RED}OFF{R}"

    gate_name = "ADYEN AUTH CCN" if gate == "auth" else "ADYEN CCN CHARGED"
    print(f"\n{BOLD}{CYAN}{SEP}{R}")
    print(f"  {BOLD}GATE{R} {gate_name} | {WHITE}{len(cards)}{R} tarjeta(s) | "
          f"proxy {proxy_text} | {DIM}{os.path.basename(txt_path)}{R}")
    print(f"{BOLD}{CYAN}{SEP}{R}\n")

    results = []
    for i, card in enumerate(cards, 1):
        r = run_card(card, gate, script, i, len(cards), proxy=proxy)
        r["card"] = card
        results.append(r)

        tag_colors = {"LIVE": GREEN, "DEAD": RED, "ERROR": YELLOW}
        color = tag_colors.get(r["tag"], WHITE)
        short = f"{card[:6]}...{card[-4:]}"
        print(f"  {color}[{r['tag']}]{R} {DIM}{i}/{len(cards)}{R} {CYAN}{short}{R} | "
              f"{r['status']} | {r['detail']} | {DIM}{r['time']}s{R}")

        if r["tag"] == "LIVE":
            save_result(APPROVED_FILE, card, r["status"], r["detail"])
        elif r["tag"] == "DEAD":
            save_result(DECLINED_FILE, card, r["status"], r["detail"])
        else:
            save_result(ERROR_FILE, card, r["status"], r["detail"])

    lives = [r for r in results if r["tag"] == "LIVE"]
    deads = [r for r in results if r["tag"] == "DEAD"]
    errors = [r for r in results if r["tag"] == "ERROR"]

    clear_screen()
    print_banner()
    print(f"  {WHITE}Total:{R} {len(results)} | {GREEN}LIVE:{R} {len(lives)} | "
          f"{RED}DEAD:{R} {len(deads)} | {YELLOW}ERROR:{R} {len(errors)}")
    print(f"  {DIM}Guardados en:{R} {WHITE}HacheAdyen/{R}")
    print(f"  Aprobadas: {GREEN}approved.txt{R} | Declinadas: {RED}declined.txt{R} | "
          f"Error: {YELLOW}error.txt{R}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n{YELLOW}Cancelado por el usuario.{R}")
    except Exception as e:
        print(f"\n{RED}Error inesperado: {type(e).__name__}: {e}{R}")
