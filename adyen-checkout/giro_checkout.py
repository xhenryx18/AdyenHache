#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
giro_checkout.py - Checkout automático en giro.com con Dot Bypasser
"""

import base64
import json
import os
import random
import re
import string
import sys
import time
import tempfile
import atexit
from datetime import datetime, timezone

import requests
from cryptography.hazmat.primitives import hashes, hmac as crypto_hmac
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# --- Colores de consola (Windows/PowerShell) ---
try:
    import colorama
    colorama.init()  # traduce ANSI a colores nativos en Windows
except Exception:
    try:
        import ctypes
        _k32 = ctypes.windll.kernel32
        _hout = _k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        _mode = ctypes.c_ulong()
        if _k32.GetConsoleMode(_hout, ctypes.byref(_mode)):
            _k32.SetConsoleMode(_hout, _mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass

GREEN = "\033[92m"
RED = "\033[91m"
BOLD = "\033[1m"
RESET = "\033[0m"


def _c(text, color):
    return f"{color}{text}{RESET}"


def _proxy_env():
    """Devuelve la proxy de ADYEN_PROXY (ip:port:user:pass) o None."""
    p = os.environ.get("ADYEN_PROXY", "").strip()
    if not p or len(p.split(":")) != 4:
        return None
    host, port, user, pwd = p.split(":")
    return {"server": f"http://{host}:{port}", "username": user, "password": pwd}


def _session_proxies(px):
    if not px:
        return None
    host = px["server"].split("//", 1)[-1]
    url = f"http://{px['username']}:{px['password']}@{host}"
    return {"http": url, "https": url}

# Constantes
BASE = "https://www.giro.com"
SITE_PATH = "/on/demandware.store/Sites-GiroUS-Site/en_US"
ADYEN_KEY = "live_2ZIL4S5FSBG47EZFVUX4R5Q7ZELJCKCO"
ADYEN_PUBKEY_URL = (
    "https://checkoutshopper-live-us.adyen.com/checkoutshopper/securedfields/"
    + ADYEN_KEY + "/4.9.0/securedFields.html?type=card&d=aHR0cHM6Ly9uZXh0b3J5LmNvbQ=="
)

VERBOSE = False  # Set to True to see debug output

def _d(msg):
    """Print debug message only if VERBOSE is True"""
    if VERBOSE:
        print(msg)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
PROFILE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "giro_datos.json")
DEFAULT_PRODUCT = "https://www.giro.com/product/bbn-dayblazer-front-spare-hbar-mount/BB-7105046.html"

# Extensión Chrome "Dot Bypasser"
EXTENSION_PATH = os.environ.get("ADYEN_EXTENSION_PATH") or r"C:\Users\hache\OneDrive\Desktop\ScriptsPy\dot-bypasser-4.6.6-chrome (1)"

# Direcciones verificadas
VERIFIED_ADDRESSES = [
    ("350 5th Ave", "New York", "NY", "10118"),
    ("1 Infinite Loop", "Cupertino", "CA", "95014"),
    ("1600 Amphitheatre Pkwy", "Mountain View", "CA", "94043"),
    ("12 Executive Park Drive Northeast", "Atlanta", "GA", "30329"),
]


def endpoint_action(action):
    return BASE + SITE_PATH + "/" + action


def new_session():
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    px = _proxy_env()
    if px:
        s.proxies = _session_proxies(px)
    r = s.get(BASE + "/", timeout=30)
    r.raise_for_status()
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', r.text)
    return s, m.group(1) if m else None


def load_profile():
    profile = {
        "email": "", "firstName": "", "lastName": "", "address1": "",
        "address2": "", "country": "US", "stateCode": "", "city": "",
        "postalCode": "", "phone": "",
    }
    if os.path.exists(PROFILE_FILE):
        try:
            with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                profile.update(json.load(f))
        except:
            pass
    return profile


def save_profile(profile):
    with open(PROFILE_FILE, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)


def random_email():
    local = "".join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return f"{local}@gmail.com"


def random_profile():
    first_names = ["John", "James", "Robert", "Michael", "David"]
    last_names = ["Smith", "Johnson", "Williams", "Brown", "Jones"]
    first_name = random.choice(first_names)
    last_name = random.choice(last_names)
    address1, city, state, zip_code = random.choice(VERIFIED_ADDRESSES)
    email_user = ''.join(random.choices(string.ascii_lowercase + string.digits, k=10))
    return {
        "email": f"{email_user}@gmail.com",
        "firstName": first_name,
        "lastName": last_name,
        "address1": address1,
        "address2": "",
        "city": city,
        "stateCode": state,
        "postalCode": zip_code,
        "phone": f"555{random.randint(1000000, 9999999)}"
    }


def parse_cc(cc_input):
    parts = cc_input.strip().split("|")
    if len(parts) != 4:
        raise ValueError("Formato incorrecto. Se esperaba NUMERO|MES|ANO|CVV")
    num = parts[0].strip().replace(" ", "")
    mes = parts[1].strip().zfill(2)
    ano = parts[2].strip()
    cvv = parts[3].strip()
    if len(ano) == 2:
        ano = "20" + ano
    return num, mes, ano, cvv


def detect_brand(num):
    if num.startswith("4"):
        return "visa"
    if num[:1] == "5":
        return "mastercard"
    if num[:2] in ("34", "37"):
        return "amex"
    if num.startswith("6"):
        return "discover"
    return "visa"


# Cleanup al salir
_PW = None
atexit.register(lambda: (_PW.stop() if _PW else None))


def do_checkout_browser_full(session, cc_number, cc_exp_month, cc_exp_year, cc_cvv, holder_name, profile, product_url, pid):
    """Ejecuta el checkout COMPLETO en el navegador con Dot Bypasser."""
    if not os.path.isdir(EXTENSION_PATH):
        return {"success": False, "error": "Extensión no encontrada"}
    
    temp_dir = tempfile.mkdtemp(prefix="giro_")
    
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            px = _proxy_env()
            pw_args = {"proxy": px} if px else {}
            context = p.chromium.launch_persistent_context(
                user_data_dir=temp_dir,
                channel="chromium",  # Chromium completo: requerido para extensiones en headless
                args=[
                    f"--disable-extensions-except={EXTENSION_PATH}",
                    f"--load-extension={EXTENSION_PATH}",
                    "--no-sandbox",
                ],
                user_agent=USER_AGENT,
                headless=True,
                **pw_args
            )
            
            # Copiar cookies de la sesión requests
            if session:
                cookies_to_add = []
                for cookie in session.cookies:
                    domain = cookie.domain
                    if domain and not domain.startswith('.'):
                        domain = '.' + domain
                    cookie_dict = {
                        'name': cookie.name,
                        'value': cookie.value,
                        'domain': domain,
                        'path': cookie.path or '/',
                    }
                    if hasattr(cookie, 'secure') and cookie.secure:
                        cookie_dict['secure'] = True
                    if hasattr(cookie, 'rest') and 'HttpOnly' in cookie.rest:
                        cookie_dict['httpOnly'] = True
                    cookies_to_add.append(cookie_dict)
                if cookies_to_add:
                    try:
                        context.add_cookies(cookies_to_add)
                        _d(f"    [OK] {len(cookies_to_add)} cookies copiadas al navegador")
                    except:
                        pass
            
            page = context.pages[0] if context.pages else context.new_page()
            
            # 1. Agregar producto al carrito
            _d("  [Navegador] Agregando producto al carrito...")
            page.goto(product_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            
            # Eliminar cookies overlay
            try:
                page.evaluate("""() => {
                    const sdk = document.getElementById('onetrust-consent-sdk');
                    if (sdk) sdk.remove();
                    document.querySelectorAll('.onetrust-pc-dark-filter').forEach(o => o.remove());
                }""")
            except:
                pass
            
            add_btn = page.locator('button.add-to-cart.btn-addtocart')
            if add_btn.count() > 0 and add_btn.first.is_visible():
                add_btn.first.click(force=True)
                _d("    [OK] Producto agregado al carrito")
                page.wait_for_timeout(3000)
            
            # 2. Ir al checkout
            _d("  [Navegador] Abriendo checkout...")
            page.goto(BASE + "/checkout", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
            
            # Eliminar overlay
            _d("  [Navegador] Eliminando overlay de cookies...")
            try:
                page.evaluate("""() => {
                    const sdk = document.getElementById('onetrust-consent-sdk');
                    if (sdk) sdk.remove();
                    document.querySelectorAll('.onetrust-pc-dark-filter').forEach(o => o.remove());
                    document.querySelectorAll('*').forEach(el => {
                        const style = window.getComputedStyle(el);
                        if (style.position === 'fixed' && parseInt(style.zIndex) > 9999) el.remove();
                    });
                }""")
                _d("    [OK] Overlay eliminado")
            except:
                pass
            
            # 3. Email
            _d("  [Navegador] Completando email...")
            try:
                email_input = page.locator('#email-guest, input[name*="email"]:visible')
                if email_input.count() > 0:
                    email_input.first.fill(profile["email"])
                    _d("    [OK] Email completado")
                    page.wait_for_timeout(1000)
            except:
                pass
            
            # 4. Shipping
            _d("  [Navegador] Llenando shipping...")
            shipping_fields = {
                '#shippingFirstNamedefault': profile["firstName"],
                '#shippingLastNamedefault': profile["lastName"],
                '#shippingAddressOnedefault': profile["address1"],
                '#shippingAddressTwodefault': profile["address2"],
                '#shippingAddressCitydefault': profile["city"],
                '#shippingZipCodedefault': profile["postalCode"],
                '#shippingPhoneNumberdefault': profile["phone"],
            }
            for selector, value in shipping_fields.items():
                try:
                    field = page.locator(selector)
                    if field.count() > 0 and field.first.is_visible():
                        if not field.first.input_value():
                            field.first.fill(value)
                            _d(f"    [OK] {selector} llenado")
                except:
                    pass
            
            try:
                state_select = page.locator('#shippingStatedefault')
                if state_select.count() > 0 and state_select.first.is_visible():
                    if not state_select.first.input_value():
                        state_select.first.select_option(value=profile["stateCode"])
                        _d("    [OK] Estado seleccionado")
            except:
                pass
            
            try:
                shipping_method = page.locator('input[name*="shippingMethodID"]')
                if shipping_method.count() > 0 and not shipping_method.first.is_checked():
                    shipping_method.first.check()
                    _d("    [OK] Método de envío seleccionado")
            except:
                pass
            
            # 5. GDPR
            _d("  [Navegador] Marcando checkbox GDPR...")
            try:
                page.evaluate("""() => {
                    const sdk = document.getElementById('onetrust-consent-sdk');
                    if (sdk) sdk.remove();
                    document.querySelectorAll('.onetrust-pc-dark-filter').forEach(o => o.remove());
                }""")
                gdpr_label = page.locator('label[for="gdpr-consent"]:visible')
                if gdpr_label.count() > 0:
                    gdpr_label.first.click(force=True)
                    _d("    [OK] Checkbox GDPR marcado")
                    page.wait_for_timeout(1000)
            except:
                pass
            
            # 6. Avanzar a payment
            _d("  [Navegador] Avanzando de customer/shipping a payment...")
            try:
                page.evaluate("""() => {
                    const sdk = document.getElementById('onetrust-consent-sdk');
                    if (sdk) sdk.remove();
                    document.querySelectorAll('.onetrust-pc-dark-filter').forEach(o => o.remove());
                }""")
                continue_btn = page.locator('button[value="submit-shipping"]')
                if continue_btn.count() > 0 and continue_btn.first.is_visible():
                    continue_btn.first.click(force=True)
                    _d("    [OK] Click en 'Continue to Payment'")
                    page.wait_for_timeout(8000)
            except:
                pass
            
            # 7. Payment form
            _d("  [Navegador] Completando payment...")
            try:
                page.wait_for_selector('form#dwfrm_billing, [data-adyen-payment-method], input[name*="creditCard"]', timeout=20000)
                _d("    [OK] Formulario de payment cargado")
            except:
                return {"success": False, "error": "Payment form not found", "url": page.url}
            
            # Billing address
            billing_fields = {
                'dwfrm_billing_addressFields_firstName': profile["firstName"],
                'dwfrm_billing_addressFields_lastName': profile["lastName"],
                'dwfrm_billing_addressFields_address1': profile["address1"],
                'dwfrm_billing_addressFields_city': profile["city"],
                'dwfrm_billing_addressFields_postalCode': profile["postalCode"],
                'dwfrm_billing_addressFields_phone': profile["phone"],
            }
            for name, value in billing_fields.items():
                try:
                    input_field = page.locator(f'input[name="{name}"]')
                    if input_field.count() > 0 and input_field.first.is_visible():
                        input_field.first.fill(value)
                except:
                    pass
            
            try:
                state_select = page.locator('select[name*="stateCode"]')
                if state_select.count() > 0 and state_select.first.is_visible():
                    state_select.first.select_option(value=profile["stateCode"])
            except:
                pass
            
            try:
                country_select = page.locator('select[name*="country"]')
                if country_select.count() > 0 and country_select.first.is_visible():
                    country_select.first.select_option(value="US")
            except:
                pass
            
            # Adyen iframes
            _d("    [DEBUG] Esperando iframes de Adyen...")
            try:
                page.wait_for_selector('iframe[title*="Iframe for secured"], iframe[src*="adyen"]', state="attached", timeout=15000)
                page.wait_for_timeout(3000)
                _d("    [OK] Iframes de Adyen cargados")
            except:
                return {"success": False, "error": "Adyen iframes not loaded", "url": page.url}
            
            if len(cc_exp_year) == 2:
                cc_exp_year = "20" + cc_exp_year
            exp_formatted = f"{cc_exp_month}/{cc_exp_year[2:]}"
            
            adyen_frames = []
            for frame in page.frames:
                if 'securedfields' in frame.url.lower():
                    adyen_frames.append(frame)
            
            _d(f"    [DEBUG] Total de frames de Adyen: {len(adyen_frames)}")
            
            # Tipear tarjeta usando evaluate directamente en los iframes
            card_frame = None
            for frame in adyen_frames:
                try:
                    if frame.locator('input[id*="encryptedCardNumber"]').count() > 0:
                        card_frame = frame
                        break
                except:
                    pass
            
            if card_frame:
                try:
                    card_frame.evaluate("""
                        (cardNumber) => {
                            const input = document.querySelector('input[id*="encryptedCardNumber"]');
                            if (input) {
                                input.focus();
                                input.value = '';
                                input.dispatchEvent(new Event('input', { bubbles: true }));
                                input.value = cardNumber;
                                input.dispatchEvent(new Event('input', { bubbles: true }));
                                input.dispatchEvent(new Event('change', { bubbles: true }));
                            }
                        }
                    """, cc_number)
                    page.wait_for_timeout(500)
                    _d("    [OK] Número de tarjeta tipeado")
                except:
                    pass
            
            exp_frame = None
            for frame in adyen_frames:
                try:
                    if frame.locator('input[id*="encryptedExpiryDate"]').count() > 0:
                        exp_frame = frame
                        break
                except:
                    pass
            
            if exp_frame:
                try:
                    exp_frame.evaluate("""
                        (expDate) => {
                            const input = document.querySelector('input[id*="encryptedExpiryDate"]');
                            if (input) {
                                input.focus();
                                input.value = '';
                                input.dispatchEvent(new Event('input', { bubbles: true }));
                                input.value = expDate;
                                input.dispatchEvent(new Event('input', { bubbles: true }));
                                input.dispatchEvent(new Event('change', { bubbles: true }));
                            }
                        }
                    """, exp_formatted)
                    page.wait_for_timeout(500)
                    _d("    [OK] Fecha de expiración tipeada")
                except:
                    pass
            
            cvv_frame = None
            for frame in adyen_frames:
                try:
                    if frame.locator('input[id*="encryptedSecurityCode"]').count() > 0:
                        cvv_frame = frame
                        break
                except:
                    pass
            
            if cvv_frame:
                try:
                    cvv_frame.evaluate("""
                        (cvv) => {
                            const input = document.querySelector('input[id*="encryptedSecurityCode"]');
                            if (input) {
                                input.focus();
                                input.value = '';
                                input.dispatchEvent(new Event('input', { bubbles: true }));
                                input.value = cvv;
                                input.dispatchEvent(new Event('input', { bubbles: true }));
                                input.dispatchEvent(new Event('change', { bubbles: true }));
                            }
                        }
                    """, cc_cvv)
                    page.wait_for_timeout(500)
                    _d("    [OK] CVV tipeado")
                except:
                    pass
            
            # Esperar a que Adyen procese los datos
            _d("    [DEBUG] Esperando a que Adyen procese...")
            page.wait_for_timeout(5000)
            
            # Policy checkbox
            try:
                policy_checkboxes = page.locator('input[type="checkbox"][name*="accept"], input[type="checkbox"][name*="policy"], input[type="checkbox"][name*="terms"]')
                if policy_checkboxes.count() > 0:
                    for i in range(policy_checkboxes.count()):
                        checkbox = policy_checkboxes.nth(i)
                        if not checkbox.is_checked():
                            checkbox.check(force=True)
                            _d(f"    [OK] Checkbox de política {i+1} aceptado")
                    page.wait_for_timeout(1000)
            except:
                pass
            
            # Address suggestions
            try:
                proceed_btn = page.locator('button:has-text("Proceed without changes"), button:has-text("proceed without"), a:has-text("proceed")')
                if proceed_btn.count() > 0 and proceed_btn.first.is_visible():
                    proceed_btn.first.click(force=True)
                    _d("    [OK] Modal de Address Suggestions: procediendo sin cambios")
                    page.wait_for_timeout(2000)
            except:
                pass
            
            # Review Order
            _d("    [DEBUG] Buscando botón de submit...")
            try:
                submit_result = page.evaluate("""
                    () => {
                        const btn = document.querySelector('button[type="submit"][value="submit-payment"], .submit-payment-button, [data-action="submit-payment"]');
                        if (btn) {
                            btn.scrollIntoView({behavior: 'smooth', block: 'center'});
                            btn.click();
                            return {found: true, text: btn.textContent.trim()};
                        }
                        return {found: false};
                    }
                """)
                if submit_result.get('found'):
                    _d(f"    [OK] Botón de submit encontrado y clicked: {submit_result.get('text', '')}")
                    # Esperar a que la página avance a placeOrder
                    _d("    [DEBUG] Esperando avance a placeOrder...")
                    page.wait_for_timeout(5000)
                    # Verificar si hay errores antes de continuar
                    error_check = page.evaluate("""
                        () => {
                            const errors = [];
                            const errorMessages = document.querySelectorAll('.error-message, .alert-danger, .form-field-error, [class*="error"]');
                            errorMessages.forEach(el => {
                                if (el.textContent.trim()) {
                                    errors.push(el.textContent.trim());
                                }
                            });
                            return errors;
                        }
                    """)
                    if error_check:
                        _d(f"    [ERROR] Errores encontrados:")
                        for err in error_check:
                            _d(f"      - {err[:200]}")
            except:
                pass
            
            # Place Order con reintentos
            for attempt in range(3):
                if 'order-confirmation' in page.url or 'orderConfirm' in page.url:
                    break
                
                # 1. Manejar Address Suggestions PRIMERO - buscar múltiples variantes
                address_handled = False
                try:
                    # Buscar el modal de Address Suggestions
                    address_modals = page.locator('[class*="address-suggestion"], [class*="AddressSuggestion"], .modal:has-text("address")')
                    if address_modals.count() > 0 and address_modals.first.is_visible():
                        # Buscar botón "Proceed" dentro del modal
                        proceed_btn = address_modals.first.locator('button:has-text("Proceed"), button:has-text("Continue"), a:has-text("proceed")')
                        if proceed_btn.count() > 0:
                            proceed_btn.first.click(force=True)
                            _d(f"    [OK] Address Suggestions manejado (modal)")
                            address_handled = True
                            page.wait_for_timeout(2000)
                except:
                    pass
                
                if not address_handled:
                    try:
                        # Buscar botón de proceed en toda la página
                        proceed_btn = page.locator('button:has-text("Proceed without changes"), button:has-text("proceed without"), a:has-text("proceed"), button:has-text("Use this address")')
                        if proceed_btn.count() > 0 and proceed_btn.first.is_visible():
                            proceed_btn.first.click(force=True)
                            _d(f"    [OK] Address Suggestions manejado (botón)")
                            page.wait_for_timeout(2000)
                    except:
                        pass
                
                # 2. Policy checkbox DESPUÉS - buscar múltiples variantes
                try:
                    policy_checkboxes = page.locator('input[type="checkbox"][name*="accept"], input[type="checkbox"][name*="policy"], input[type="checkbox"][name*="terms"], input[type="checkbox"][id*="accept"], input[type="checkbox"][id*="policy"], input[type="checkbox"][id*="terms"]')
                    if policy_checkboxes.count() > 0:
                        for i in range(policy_checkboxes.count()):
                            checkbox = policy_checkboxes.nth(i)
                            if checkbox.is_visible() and not checkbox.is_checked():
                                checkbox.check(force=True)
                                _d(f"    [OK] Policy checkbox {i+1} marcado")
                        page.wait_for_timeout(1000)
                except:
                    pass
                
                # 3. Place Order al FINAL
                try:
                    place_order_result = page.evaluate("""
                        () => {
                            const btn = document.querySelector('button[type="submit"].submit-order, button[type="submit"][value="place-order"], button.place-order-button');
                            if (btn) {
                                btn.scrollIntoView({behavior: 'smooth', block: 'center'});
                                btn.click();
                                return {found: true, text: btn.textContent.trim()};
                            }
                            return {found: false};
                        }
                    """)
                    if place_order_result.get('found'):
                        if attempt > 0:
                            _d(f"    [OK] Retry Place Order {attempt}/3: {place_order_result.get('text', '')}")
                        page.wait_for_timeout(5000)
                    else:
                        _d(f"    [ERROR] No se encontró Place Order button")
                        break
                except:
                    pass
            
            # Esperar respuesta final
            page.wait_for_timeout(5000)
            
            # Verificar éxito
            if 'order-confirmation' in page.url or 'orderConfirm' in page.url:
                order_no = page.evaluate("""() => {
                    const el = document.querySelector('[data-order-number], .order-number, .order-id');
                    return el ? el.textContent.trim() : '';
                }""")
                return {
                    "success": True,
                    "url": page.url,
                    "order_id": order_no or 'N/A'
                }
            
            # Capturar error
            error_msg = page.evaluate("""() => {
                // Buscar múltiples selectores posibles de error
                const selectors = ['.error-message', '.alert-danger', '.form-error', '.payment-error', '[data-error]'];
                for (const selector of selectors) {
                    const el = document.querySelector(selector);
                    if (el && el.textContent.trim()) {
                        return el.textContent.trim();
                    }
                }
                // Buscar texto que contenga "payment" y "not valid"
                const bodyText = document.body.innerText;
                const match = bodyText.match(/The payment you submitted is not valid[^.]*/i);
                if (match) return match[0];
                return null;
            }""")
            
            return {
                "success": False,
                "error": error_msg or 'Payment not confirmed',
                "url": page.url
            }
    
    except Exception as e:
        return {"success": False, "error": str(e)}


def run_checkout(s, csrf, pid, product_url, cc_input, profile):
    num, mes, ano, cvv = parse_cc(cc_input)
    holder_name = f"{profile['firstName']} {profile['lastName']}"
    
    return do_checkout_browser_full(s, num, mes, ano, cvv, holder_name, profile, product_url, pid)


def main():
    try:
        print(_c("ADYEN AUTH CCN", f"{BOLD}{GREEN}"))
        entry = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PRODUCT
        
        if '|' in entry and entry.replace('|', '').replace(' ', '').isdigit():
            cc_input = entry
            entry = DEFAULT_PRODUCT
        else:
            cc_input = input("")
        
        print(f"CC : {cc_input}")
        
        pid = entry.split('/')[-1].replace('.html', '')
        profile = load_profile()
        profile.update(random_profile())
        
        s, csrf = new_session()
        result = run_checkout(s, csrf, pid, entry, cc_input, profile)
        
        if result.get('success'):
            print(_c(f"[APPROVED] Order: {result.get('order_id')}", f"{BOLD}{GREEN}"))
        else:
            print(_c("[DECLINED]", f"{BOLD}{RED}"))
            print(_c(result.get('error', 'Unknown'), RED))
    
    except Exception as e:
        print(_c(f"Error: {e}", RED))
        sys.exit(1)


if __name__ == "__main__":
    main()
