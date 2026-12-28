#!/usr/bin/env python3
import subprocess
import os
import sys
import datetime
import zoneinfo

# Dotfiles Configuration Menu
# Handles system-wide settings like Language

LANG_FILE = os.path.expanduser("~/.config/dotfiles/language")
TZ_FILE = os.path.expanduser("~/.config/dotfiles/timezone")
POLY_ENABLED_FILE = os.path.expanduser("~/.config/dotfiles/polybar_modules_enabled")
THEME_STR = 'window { width: 600px; } listview { columns: 1; lines: 10; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'

# Icons
ICON_LANG = "󰗊 "
ICON_TIME = "󰥔 "
ICON_KB = "󰌌 "
ICON_CHECK = " "
ICON_BACK = " "
ICON_BOLT = " "
ICON_EARTH = "󰇧 "
ICON_MAP = "󰗷 "
ICON_COMPASS = "󰆐 "
ICON_SUN = "󰖙 "
ICON_PLANE = "󰀝 "
ICON_GLOBE = "󰖟 "
ICON_ES = "󰗊 ES "
ICON_EN = "󰗊 EN "
ICON_PT = "󰗊 PT "
ICON_FR = "󰗊 FR "
ICON_RU = "󰗊 RU "
ICON_POLYBAR = "󱓡 "
ICON_TEMP = " "
ICON_CURSOR = "󰆿 "
ICON_MOUSE = "󰍽 "
ICON_WALLPAPER = "󰸉 "
ICON_LOCK = "󰌾 "
ICON_SCREEN = "󰹑 "
ICON_FACE = "󰈷 "
ICON_WHISPER = "󰍬 "
ICON_BRAIN = "󰧑 "
ICON_CHIP = "󰘚 "
ICON_SNOW = "󰜗 "
ICON_CLOCK = "󰅐 "
ICON_COPY = "󰆏 "
ICON_PASTE = "󰆒 "
ICON_DOWNLOAD = "󰇚 "
ICON_POWER = "󰐥 "


def get_current_lang():
    if os.path.exists(LANG_FILE):
        with open(LANG_FILE, "r") as f:
            return f.read().strip()
    # Fallback to system locale
    sys_lang = os.environ.get("LANG", "en").split("_")[0].split(".")[0]
    return sys_lang

def get_current_layout():
    kb_file = os.path.expanduser("~/.config/dotfiles/keyboard")
    if os.path.exists(kb_file):
        with open(kb_file, "r") as f:
            saved = f.read().strip()
            if saved: return saved

    layout = "us"
    variant = ""
    try:
        res = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True)
        for line in res.stdout.splitlines():
            if "layout:" in line:
                layout = line.split(":")[1].strip().split(",")[0]
            elif "variant:" in line:
                variant = line.split(":")[1].strip().split(",")[0]
    except:
        pass
    
    if variant:
        return f"{layout}({variant})"
    return layout

def L(translations):
    """
    translations is a dict like {'es': 'Hola', 'en': 'Hello', ...}
    """
    lang = get_current_lang()
    # Fallback order: lang -> en -> first available
    if lang in translations:
        return translations[lang]
    if 'en' in translations:
        return translations['en']
    return list(translations.values())[0]

def set_lang(lang):
    os.makedirs(os.path.dirname(LANG_FILE), exist_ok=True)
    with open(LANG_FILE, "w") as f:
        f.write(lang)
    
    # Update system locales for shell environment
    locale_map = {
        "es": "es_ES.UTF-8",
        "en": "en_US.UTF-8",
        "pt": "pt_BR.UTF-8",
        "fr": "fr_FR.UTF-8",
        "ru": "ru_RU.UTF-8"
    }
    
    val = locale_map.get(lang, "en_US.UTF-8")
    locale_file = os.path.expanduser("~/.config/dotfiles/locale.sh")
    tz_file = os.path.expanduser("~/.config/dotfiles/timezone")
    tz_val = ""
    if os.path.exists(tz_file):
        try:
            with open(tz_file, "r") as f:
                tz_val = f.read().strip()
        except:
            pass
    if not tz_val:
        tz_val = os.environ.get("TZ", "")

    with open(locale_file, "w") as f:
        f.write(f'export LANG="{val}"\n')
        f.write(f'export LC_ALL="{val}"\n')
        f.write(f'export LANGUAGE="{lang}"\n')
        if tz_val:
            f.write(f'export TZ="{tz_val}"\n')

    msg_map = {
        "es": "Idioma cambiado a Español",
        "en": "Language changed to English",
        "pt": "Idioma alterado para Português",
        "fr": "Langue changée en Français",
        "ru": "Язык изменен на Русский"
    }
    
    msg = msg_map.get(lang, "Language changed")
    subprocess.Popen(["notify-send", L({"es": "Sistema", "en": "System", "pt": "Sistema", "fr": "Système", "ru": "Система"}), msg, "-i", "preferences-desktop-locale"])

def set_layout(layout_str):
    # Handle layout(variant) format
    if "(" in layout_str and layout_str.endswith(")"):
        layout = layout_str.split("(")[0]
        variant = layout_str.split("(")[1][:-1]
        subprocess.run(["setxkbmap", "-layout", layout, "-variant", variant])
    else:
        subprocess.run(["setxkbmap", layout_str])

    # Persist the setting
    kb_file = os.path.expanduser("~/.config/dotfiles/keyboard")
    os.makedirs(os.path.dirname(kb_file), exist_ok=True)
    with open(kb_file, "w") as f:
        f.write(layout_str)
    
    # Update keyboard.sh for startup persistence
    kb_script = os.path.expanduser("~/.config/dotfiles/keyboard.sh")
    with open(kb_script, "w") as f:
        f.write(f'#!/bin/sh\n')
        if "(" in layout_str and layout_str.endswith(")"):
            layout = layout_str.split("(")[0]
            variant = layout_str.split("(")[1][:-1]
            f.write(f'setxkbmap -layout {layout} -variant {variant}\n')
        else:
            f.write(f'setxkbmap {layout_str}\n')
            
    os.chmod(kb_script, 0o755)
    
    msg = L({
        "es": f"Teclado cambiado a {layout_str.upper()}",
        "en": f"Keyboard changed to {layout_str.upper()}",
        "pt": f"Teclado alterado para {layout_str.upper()}",
        "fr": f"Clavier changé en {layout_str.upper()}",
        "ru": f"Клавиатура изменена на {layout_str.upper()}"
    })
    subprocess.Popen(["notify-send", L({"es": "Sistema", "en": "System", "pt": "Sistema", "fr": "Système", "ru": "Система"}), msg, "-i", "input-keyboard"])

def show_rofi(prompt, options, markup=True, theme_str=None):
    if theme_str is None:
        theme_str = THEME_STR
    input_str = "\n".join(options)
    cmd = ["rofi", "-dmenu", "-i", "-theme-str", theme_str, "-p", prompt, "-format", "i"]
    if markup:
        cmd.append("-markup-rows")
    
    res = subprocess.run(cmd, input=input_str, text=True, capture_output=True)
    if res.returncode != 0:
        return -1
    try:
        return int(res.stdout.strip())
    except:
        return -1

def keyboard_menu():
    while True:
        current = get_current_layout()
        options = []
        
        layouts = [
            ("us", "English (US)"),
            ("us(intl)", "English (US, intl. dead keys)"),
            ("us(altgr-intl)", "English (US, altgr-intl.)"),
            ("es", "Español (ES)"),
            ("latam", "Latinoamericano (LATAM)"),
            ("gb", "English (UK)"),
            ("br", "Portuguese (Brazil)"),
            ("fr", "French (FR)"),
            ("ru", "Russian (RU)")
        ]
        
        # Add current layout first
        for code, name in layouts:
            if current == code:
                options.append(f"{ICON_CHECK} {ICON_KB} {name}")
                break
        
        # Add others
        for code, name in layouts:
            if current != code:
                options.append(f"{ICON_KB} {name}")
        
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        idx = show_rofi(L({"es": "Teclado", "en": "Keyboard", "pt": "Teclado", "fr": "Clavier", "ru": "Клавиатура"}), options)
        
        if idx == -1 or idx == len(options) - 1: # Cancel or Back
            break
        
        # Determine selected layout
        # The list has: 1 current + (N-1) others + Volver
        # To be safe, we rebuild a list of codes in the same order as options
        ordered_codes = []
        # Find current
        for code, name in layouts:
            if current == code:
                ordered_codes.append(code)
                break
        # Find others
        for code, name in layouts:
            if current != code:
                ordered_codes.append(code)
        
        if idx < len(ordered_codes):
            set_layout(ordered_codes[idx])

def language_menu():
    while True:
        current = get_current_lang()
        options = []
        
        langs = [
            ("es", ICON_ES, "Español"),
            ("en", ICON_EN, "English"),
            ("pt", ICON_PT, "Português"),
            ("fr", ICON_FR, "Français"),
            ("ru", ICON_RU, "Русский")
        ]
        
        for code, icon, name in langs:
            label = f"{icon} {name}"
            if current == code:
                label = f"{ICON_CHECK} {label}"
            options.append(label)
        
        # Unsupported System Language info
        supported_codes = [l[0] for l in langs]
        if current not in supported_codes:
            sys_label = f"󰗊 {current.upper()} (auto english - no support)"
            options.append(f"{ICON_CHECK} {sys_label}")
        
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        idx = show_rofi(L({"es": "Idioma", "en": "Language", "pt": "Idioma", "fr": "Langue", "ru": "Язык"}), options)
        
        if idx == -1 or idx == len(options) - 1:
            break
        
        # Map back to code
        if idx < len(langs):
            set_lang(langs[idx][0])

TZ_ALIASES = {
    # Norteamérica & Centroamérica
    'America/Chicago': 'Arkansas, US Central, Texas, Dallas, Houston, Chicago, CST, CDT',
    'America/New_York': 'US Eastern, Florida, Miami, Nueva York, Washington DC, Atlanta, EST, EDT',
    'America/Los_Angeles': 'US Pacific, California, Los Angeles, San Francisco, Seattle, PST, PDT',
    'America/Denver': 'US Mountain, Colorado, Denver, Salt Lake City, MST, MDT',
    'America/Phoenix': 'Arizona, Phoenix, MST',
    'America/Anchorage': 'Alaska, Anchorage, AKST',
    'America/Honolulu': 'Hawaii, Honolulu, HST',
    'America/Toronto': 'Canadá, Toronto, Ontario, Quebec, Montreal',
    'America/Vancouver': 'Canadá, Vancouver, British Columbia',
    'America/Panama': 'Panamá, Panama, PTY',
    'America/Costa_Rica': 'Costa Rica, San José',
    'America/El_Salvador': 'El Salvador, San Salvador',
    'America/Guatemala': 'Guatemala',
    'America/Tegucigalpa': 'Honduras, Tegucigalpa',
    'America/Managua': 'Nicaragua, Managua',
    'America/Mexico_City': 'México, Mexico, CDMX, Guadalajara, Monterrey',
    'America/Cancun': 'México, Cancún, Quintana Roo',
    'America/Tijuana': 'México, Tijuana, Baja California',
    # Sudamérica
    'America/Bogota': 'Colombia, Bogotá, Medellin, Cali',
    'America/Lima': 'Perú, Lima',
    'America/Caracas': 'Venezuela, Caracas',
    'America/Santiago': 'Chile, Santiago',
    'America/Buenos_Aires': 'Argentina, Buenos Aires, Córdoba, Rosario',
    'America/Sao_Paulo': 'Brasil, São Paulo, Rio de Janeiro',
    'America/Montevideo': 'Uruguay, Montevideo',
    'America/Asuncion': 'Paraguay, Asunción',
    'America/La_Paz': 'Bolivia, La Paz',
    'America/Guayaquil': 'Ecuador, Guayaquil, Quito',
    # Caribe
    'America/Santo_Domingo': 'República Dominicana, Santo Domingo',
    'America/Puerto_Rico': 'Puerto Rico, San Juan',
    'America/Havana': 'Cuba, La Habana',
    # Europa
    'Europe/Madrid': 'España, Spain, Madrid, Barcelona, Valencia, Sevilla',
    'Atlantic/Canary': 'España, Islas Canarias, Las Palmas, Tenerife',
    'Europe/London': 'Reino Unido, UK, Inglaterra, London, GMT, BST',
    'Europe/Paris': 'Francia, France, Paris',
    'Europe/Berlin': 'Alemania, Germany, Berlin, Frankfurt, Munich',
    'Europe/Rome': 'Italia, Italy, Roma, Milan',
    'Europe/Lisbon': 'Portugal, Lisboa, Porto',
    'Europe/Amsterdam': 'Países Bajos, Netherlands, Amsterdam',
    'Europe/Brussels': 'Bélgica, Belgium, Bruselas',
    'Europe/Zurich': 'Suiza, Switzerland, Zurich, Ginebra',
    'Europe/Vienna': 'Austria, Viena',
    'Europe/Athens': 'Grecia, Greece, Atenas',
    'Europe/Dublin': 'Irlanda, Ireland, Dublín',
    'Europe/Stockholm': 'Suecia, Sweden, Estocolmo',
    'Europe/Oslo': 'Noruega, Norway, Oslo',
    'Europe/Copenhagen': 'Dinamarca, Denmark, Copenhague',
    'Europe/Warsaw': 'Polonia, Poland, Varsovia',
    'Europe/Prague': 'República Checa, Czech Republic, Praga',
    'Europe/Kyiv': 'Ucrania, Ukraine, Kiev',
    'Europe/Moscow': 'Rusia, Russia, Moscú, MSK',
    # Asia & Oceanía & África
    'Asia/Tokyo': 'Japón, Japan, Tokio, JST',
    'Asia/Seoul': 'Corea del Sur, South Korea, Seúl, KST',
    'Asia/Shanghai': 'China, Shanghái, Pekín, Beijing, CST',
    'Asia/Hong_Kong': 'Hong Kong, HK',
    'Asia/Taipei': 'Taiwán, Taiwan, Taipéi',
    'Asia/Singapore': 'Singapur, Singapore',
    'Asia/Bangkok': 'Tailandia, Thailand, Bangkok, Indochina',
    'Asia/Dubai': 'Emiratos Árabes Unidos, UAE, Dubái, Abu Dhabi, GST',
    'Asia/Riyadh': 'Arabia Saudita, Saudi Arabia, Riad',
    'Asia/Kolkata': 'India, Nueva Delhi, Mumbai, IST',
    'Asia/Jerusalem': 'Israel, Jerusalén, Tel Aviv',
    'Australia/Sydney': 'Australia, Sídney, Melbourne, AEST',
    'Australia/Perth': 'Australia, Perth, AWST',
    'Pacific/Auckland': 'Nueva Zelanda, New Zealand, Auckland, NZST',
    'Africa/Cairo': 'Egipto, Egypt, El Cairo',
    'Africa/Johannesburg': 'Sudáfrica, South Africa, Johannesburgo',
    'Africa/Casablanca': 'Marruecos, Morocco, Casablanca',
    'Africa/Lagos': 'Nigeria, Lagos',
    'Africa/Nairobi': 'Kenia, Kenya, Nairobi',
    'UTC': 'Tiempo Universal Coordinado, GMT, Coordinated Universal Time'
}

def get_current_timezone():
    if os.path.exists(TZ_FILE):
        try:
            with open(TZ_FILE, "r") as f:
                tz = f.read().strip()
                if tz: return tz
        except:
            pass
    if "TZ" in os.environ and os.environ["TZ"]:
        return os.environ["TZ"]
    if os.path.islink("/etc/localtime"):
        try:
            target = os.readlink("/etc/localtime")
            parts = target.split("/zoneinfo/")
            if len(parts) > 1:
                return parts[1]
        except:
            pass
    return "America/Chicago"

def set_timezone(tz_name):
    os.makedirs(os.path.dirname(TZ_FILE), exist_ok=True)
    with open(TZ_FILE, "w") as f:
        f.write(tz_name + "\n")
    
    locale_file = os.path.expanduser("~/.config/dotfiles/locale.sh")
    lines = []
    if os.path.exists(locale_file):
        try:
            with open(locale_file, "r") as f:
                for line in f:
                    if not line.startswith("export TZ="):
                        lines.append(line.rstrip("\n"))
        except:
            pass
    lines.append(f'export TZ="{tz_name}"')
    with open(locale_file, "w") as f:
        f.write("\n".join(lines) + "\n")
    
    os.environ["TZ"] = tz_name
    try:
        import time
        time.tzset()
    except:
        pass
    
    try:
        subprocess.run(["systemctl", "--user", "set-environment", f"TZ={tz_name}"], capture_output=True)
    except:
        pass
    try:
        subprocess.run(["dbus-update-activation-environment", "--systemd", f"TZ={tz_name}"], capture_output=True)
    except:
        pass

    try:
        subprocess.run(["killall", "-q", "-USR1", "dynamic_wallpaper.sh"])
    except:
        pass

    # Try setting system timezone via timedatectl (using GUI polkit agent)
    try:
        curr_sys_tz = ""
        if os.path.islink("/etc/localtime"):
            curr_sys_tz = os.readlink("/etc/localtime").split("/zoneinfo/")[-1]
        if curr_sys_tz != tz_name:
            penv = dict(os.environ)
            if "DISPLAY" not in penv:
                penv["DISPLAY"] = ":0"
            subprocess.Popen(
                ["timedatectl", "set-timezone", tz_name],
                env=penv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True
            )
    except:
        pass

    now_str = ""
    try:
        now = datetime.datetime.now(zoneinfo.ZoneInfo(tz_name))
        now_str = now.strftime(" (%H:%M, %Z)")
    except:
        pass

    msg = L({
        "es": f"Zona horaria cambiada a {tz_name}{now_str}",
        "en": f"Timezone changed to {tz_name}{now_str}",
        "pt": f"Fuso horário alterado para {tz_name}{now_str}",
        "fr": f"Fuseau horaire changé en {tz_name}{now_str}",
        "ru": f"Часовой пояс изменен на {tz_name}{now_str}"
    })
    subprocess.Popen(["notify-send", L({"es": "Zona Horaria", "en": "Timezone", "pt": "Fuso Horário", "fr": "Fuseau horaire", "ru": "Часовой пояс"}), msg, "-i", "preferences-system-time"])

def build_tz_entry(tz_name, current_tz, now_utc):
    try:
        tz = zoneinfo.ZoneInfo(tz_name)
        dt = now_utc.astimezone(tz)
        offset = dt.strftime('%z')
        offset_fmt = f"UTC{offset[:3]}:{offset[3:]}"
        time_fmt = dt.strftime("%H:%M")
        tz_abbr = dt.strftime("%Z")
    except:
        offset_fmt = "UTC"
        time_fmt = "--:--"
        tz_abbr = ""
    
    alias = TZ_ALIASES.get(tz_name, "")
    alias_str = f" <span color='#7aa2f7'>[{alias}]</span>" if alias else ""
    check = ICON_CHECK if current_tz == tz_name else "   "
    label = f"{check} <b>{tz_name}</b>{alias_str} <span color='#888888'>({offset_fmt}, {tz_abbr})</span> <span color='#7dcfff'>{time_fmt}</span>"
    return label

def select_tz_from_list(zone_list, title_prompt):
    current_tz = get_current_timezone()
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    
    options = []
    ordered_zones = []
    
    if current_tz in zone_list:
        options.append(build_tz_entry(current_tz, current_tz, now_utc))
        ordered_zones.append(current_tz)
    
    for z in zone_list:
        if z != current_tz:
            options.append(build_tz_entry(z, current_tz, now_utc))
            ordered_zones.append(z)
            
    options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
    
    tz_theme = 'window { width: 800px; } listview { columns: 1; lines: 12; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'
    
    idx = show_rofi(title_prompt, options, markup=True, theme_str=tz_theme)
    if idx == -1 or idx == len(options) - 1:
        return False
        
    if idx < len(ordered_zones):
        chosen_tz = ordered_zones[idx]
        set_timezone(chosen_tz)
        return True
    return False

def timezone_menu():
    while True:
        current_tz = get_current_timezone()
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        
        try:
            curr_dt = now_utc.astimezone(zoneinfo.ZoneInfo(current_tz))
            curr_time = curr_dt.strftime("%H:%M (%Z, UTC%z)")
        except:
            curr_time = ""
            
        cur_header = f"{ICON_CHECK} " + L({
            "es": "Zona Actual (Re-aplicar):",
            "en": "Current Zone (Re-apply):",
            "pt": "Fuso Atual (Re-aplicar):",
            "fr": "Fuseau actuel (Réappliquer):",
            "ru": "Текущий пояс (Применить):"
        }) + f" <b>{current_tz}</b> <span color='#7dcfff'>({curr_time})</span>"
        
        quick_lbl = f"{ICON_BOLT} " + L({"es": "Zonas Populares / Frecuentes", "en": "Popular / Quick Zones", "pt": "Zonas Populares / Rápidas", "fr": "Zones populares / rapides", "ru": "Популярные часовые пояса"})
        americas_lbl = f"{ICON_EARTH} " + L({"es": "América (Norte, Centro, Sur, Caribe)", "en": "Americas (North, Central, South, Caribbean)", "pt": "Américas (Norte, Central, Sul, Caribe)", "fr": "Amériques (Nord, Centre, Sud, Caraïbes)", "ru": "Америка (Северная, Центральная, Южная)"})
        europe_lbl = f"{ICON_MAP} " + L({"es": "Europa", "en": "Europe", "pt": "Europa", "fr": "Europe", "ru": "Европа"})
        asia_lbl = f"{ICON_COMPASS} " + L({"es": "Asia", "en": "Asia", "pt": "Ásia", "fr": "Asie", "ru": "Азия"})
        africa_lbl = f"{ICON_SUN} " + L({"es": "África", "en": "Africa", "pt": "África", "fr": "Afrique", "ru": "Африка"})
        pacific_lbl = f"{ICON_PLANE} " + L({"es": "Oceanía / Pacífico", "en": "Oceania / Pacific", "pt": "Oceania / Pacífico", "fr": "Océanie / Pacifique", "ru": "Океания / Тихий океан"})
        all_lbl = f"{ICON_GLOBE} " + L({"es": "Todas las Zonas (Buscar en 400+ zonas)", "en": "All Timezones (Search across 400+ zones)", "pt": "Todos os Fusos (Buscar em mais de 400 zonas)", "fr": "Tous les fuseaux (Rechercher parmi 400+ zones)", "ru": "Все часовые пояса (Поиск среди 400+ поясов)"})
        back_lbl = f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        
        options = [
            cur_header,
            quick_lbl,
            americas_lbl,
            europe_lbl,
            asia_lbl,
            africa_lbl,
            pacific_lbl,
            all_lbl,
            back_lbl
        ]
        
        idx = show_rofi(L({"es": "Zona Horaria", "en": "Timezone", "pt": "Fuso Horário", "fr": "Fuseau horaire", "ru": "Часовой пояс"}), options, markup=True)
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            set_timezone(current_tz)
            break
        elif idx == 1:
            quick_zones = [
                'America/Chicago', 'America/New_York', 'America/Los_Angeles', 'America/Denver',
                'America/Phoenix', 'America/Anchorage', 'America/Honolulu', 'America/Toronto',
                'America/Vancouver', 'America/Panama', 'America/Bogota', 'America/Mexico_City',
                'America/Cancun', 'America/Tijuana', 'America/Lima', 'America/Caracas',
                'America/Santiago', 'America/Buenos_Aires', 'America/Sao_Paulo', 'America/Montevideo',
                'America/Asuncion', 'America/La_Paz', 'America/Guayaquil', 'America/Costa_Rica',
                'America/El_Salvador', 'America/Guatemala', 'America/Tegucigalpa', 'America/Managua',
                'America/Santo_Domingo', 'America/Puerto_Rico', 'America/Havana', 'Europe/Madrid',
                'Atlantic/Canary', 'Europe/London', 'Europe/Paris', 'Europe/Berlin',
                'Europe/Rome', 'Europe/Lisbon', 'Europe/Amsterdam', 'Europe/Brussels',
                'Europe/Zurich', 'Europe/Vienna', 'Europe/Athens', 'Europe/Dublin',
                'Europe/Stockholm', 'Europe/Oslo', 'Europe/Copenhagen', 'Europe/Warsaw',
                'Europe/Prague', 'Europe/Kyiv', 'Europe/Moscow', 'Asia/Tokyo',
                'Asia/Seoul', 'Asia/Shanghai', 'Asia/Hong_Kong', 'Asia/Taipei',
                'Asia/Singapore', 'Asia/Bangkok', 'Asia/Dubai', 'Asia/Riyadh',
                'Asia/Kolkata', 'Asia/Jerusalem', 'Australia/Sydney', 'Australia/Perth',
                'Pacific/Auckland', 'Africa/Cairo', 'Africa/Johannesburg', 'Africa/Casablanca',
                'Africa/Lagos', 'Africa/Nairobi', 'UTC'
            ]
            if select_tz_from_list(quick_zones, L({"es": "Zonas Populares (Escribe para buscar)", "en": "Popular Zones (Type to search)", "pt": "Zonas Populares (Digite para buscar)", "fr": "Zones populaires (Tapez pour chercher)", "ru": "Популярные пояса (Введите для поиска)"})):
                break
        elif idx == 2:
            am_zones = [z for z in sorted(zoneinfo.available_timezones()) if (z.startswith('America/') or z.startswith('US/') or z.startswith('Canada/')) and not z.startswith(('SystemV/', 'Etc/'))]
            if select_tz_from_list(am_zones, L({"es": "América (Escribe para buscar)", "en": "Americas (Type to search)", "pt": "Américas (Digite para buscar)", "fr": "Amériques (Tapez pour chercher)", "ru": "Америка (Введите для поиска)"})):
                break
        elif idx == 3:
            eu_zones = [z for z in sorted(zoneinfo.available_timezones()) if (z.startswith('Europe/') or z.startswith('Atlantic/')) and not z.startswith(('SystemV/', 'Etc/'))]
            if select_tz_from_list(eu_zones, L({"es": "Europa (Escribe para buscar)", "en": "Europe (Type to search)", "pt": "Europa (Digite para buscar)", "fr": "Europe (Tapez pour chercher)", "ru": "Европа (Введите для поиска)"})):
                break
        elif idx == 4:
            as_zones = [z for z in sorted(zoneinfo.available_timezones()) if (z.startswith('Asia/') or z.startswith('Indian/')) and not z.startswith(('SystemV/', 'Etc/'))]
            if select_tz_from_list(as_zones, L({"es": "Asia (Escribe para buscar)", "en": "Asia (Type to search)", "pt": "Ásia (Digite para buscar)", "fr": "Asie (Tapez pour chercher)", "ru": "Азия (Введите для поиска)"})):
                break
        elif idx == 5:
            af_zones = [z for z in sorted(zoneinfo.available_timezones()) if z.startswith('Africa/') and not z.startswith(('SystemV/', 'Etc/'))]
            if select_tz_from_list(af_zones, L({"es": "África (Escribe para buscar)", "en": "Africa (Type to search)", "pt": "África (Digite para buscar)", "fr": "Afrique (Tapez pour chercher)", "ru": "Африка (Введите для поиска)"})):
                break
        elif idx == 6:
            oc_zones = [z for z in sorted(zoneinfo.available_timezones()) if (z.startswith('Pacific/') or z.startswith('Australia/')) and not z.startswith(('SystemV/', 'Etc/'))]
            if select_tz_from_list(oc_zones, L({"es": "Oceanía / Pacífico (Escribe para buscar)", "en": "Oceania / Pacific (Type to search)", "pt": "Oceania / Pacífico (Digite para buscar)", "fr": "Océanie / Pacifique (Tapez pour chercher)", "ru": "Океания / Тихий океан (Введите для поиска)"})):
                break
        elif idx == 7:
            all_clean = [z for z in sorted(zoneinfo.available_timezones()) if ('/' in z or z == 'UTC') and not z.startswith(('Etc/', 'SystemV/'))]
            if select_tz_from_list(all_clean, L({"es": "Todas las Zonas (Escribe para buscar)", "en": "All Timezones (Type to search)", "pt": "Todos os Fusos (Digite para buscar)", "fr": "Tous les fuseaux (Tapez pour chercher)", "ru": "Все пояса (Введите для поиска)"})):
                break


def get_enabled_polybar_modules():
    default_modules = ["temperature", "cpu", "memory", "nvidia", "npu", "pulseaudio", "mic", "wlan", "bluetooth", "battery", "powermenu"]
    if not os.path.exists(POLY_ENABLED_FILE):
        return default_modules
    try:
        with open(POLY_ENABLED_FILE, "r") as f:
            content = f.read().strip()
            # return empty list if content is empty, instead of returning default_modules
            return content.split()
    except:
        return default_modules

def set_enabled_polybar_modules(modules):
    os.makedirs(os.path.dirname(POLY_ENABLED_FILE), exist_ok=True)
    with open(POLY_ENABLED_FILE, "w") as f:
        f.write(" ".join(modules))
    
    # Restart polybar to apply changes
    # Use launch.sh to ensure everything is reloaded correctly
    launch_script = os.path.expanduser("~/dotfiles/config/polybar/launch.sh")
    if os.path.exists(launch_script):
        subprocess.Popen([launch_script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["pkill", "-USR1", "polybar"]) # Fallback

def border_submenu():
    import json
    CONFIG_FILE = os.path.expanduser("~/.config/bspwm/border_config.json")
    
    def load_config():
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    return json.load(f)
            except:
                pass
        return {"enabled": True, "profile": "blue_teal", "speed": "medium"}

    def save_config(config):
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)

    def profile_submenu(config):
        profiles = [
            ("blue_teal", L({"es": "Azul-Turquesa", "en": "Blue-Teal", "pt": "Azul-Turquesa", "fr": "Bleu-Turquoise", "ru": "Сине-Бирюзовый"})),
            ("cyberpunk", L({"es": "Cyberpunk", "en": "Cyberpunk", "pt": "Cyberpunk", "fr": "Cyberpunk", "ru": "Киберпанк"})),
            ("sunset", L({"es": "Atardecer", "en": "Sunset", "pt": "Pôr do sol", "fr": "Coucher de soleil", "ru": "Закат"})),
            ("ocean", L({"es": "Océano", "en": "Ocean", "pt": "Oceano", "fr": "Océan", "ru": "Океан"}))
        ]
        while True:
            current = config.get("profile", "blue_teal")
            options = [f"{ICON_CHECK if current == p[0] else '   '} {p[1]}" for p in profiles]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(L({"es": "Perfil", "en": "Profile", "pt": "Perfil", "fr": "Profil", "ru": "Профиль"}), options)
            if idx == -1 or idx == len(options) - 1: break
            config["profile"] = profiles[idx][0]
            save_config(config)

    def intensity_submenu(config):
        intensities = [
            ("high", L({"es": "Alta", "en": "High", "pt": "Alta", "fr": "Haute", "ru": "Высокая"})),
            ("medium", L({"es": "Media", "en": "Medium", "pt": "Média", "fr": "Moyenne", "ru": "Средняя"})),
            ("low", L({"es": "Baja", "en": "Low", "pt": "Baixa", "fr": "Basse", "ru": "Низкая"}))
        ]
        while True:
            current = config.get("intensity", "medium")
            options = [f"{ICON_CHECK if current == i[0] else '   '} {i[1]}" for i in intensities]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(L({"es": "Intensidad", "en": "Intensity", "pt": "Intensidade", "fr": "Intensité", "ru": "Интенсивность"}), options)
            if idx == -1 or idx == len(options) - 1: break
            config["intensity"] = intensities[idx][0]
            save_config(config)

    def speed_submenu(config):
        speeds = [
            ("fast", L({"es": "Rápida", "en": "Fast", "pt": "Rápida", "fr": "Rapide", "ru": "Быстро"})),
            ("medium", L({"es": "Media", "en": "Medium", "pt": "Média", "fr": "Moyenne", "ru": "Средняя"})),
            ("slow", L({"es": "Lenta", "en": "Slow", "pt": "Lenta", "fr": "Lente", "ru": "Медленно"}))
        ]
        while True:
            current = config.get("speed", "medium")
            options = [f"{ICON_CHECK if current == s[0] else '   '} {s[1]}" for s in speeds]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(L({"es": "Velocidad", "en": "Speed", "pt": "Velocidade", "fr": "Vitesse", "ru": "Скорость"}), options)
            if idx == -1 or idx == len(options) - 1: break
            config["speed"] = speeds[idx][0]
            save_config(config)

    while True:
        config = load_config()
        enabled = config.get("enabled", True)
        show_border = config.get("show_border", True)
        
        options = [
            f"{ICON_CHECK if show_border else '   '} " + L({"es": "Mostrar marco de color", "en": "Show colored border", "pt": "Mostrar borda colorida", "fr": "Afficher bordure colorée", "ru": "Показывать цветную рамку"}),
            f"{ICON_CHECK if enabled else '   '} " + L({"es": "Animación activada", "en": "Animation enabled", "pt": "Animação ativada", "fr": "Animation activée", "ru": "Анимация включена"}),
            L({"es": "Seleccionar perfil de color", "en": "Select color profile", "pt": "Selecionar perfil de cor", "fr": "Sélectionner profil couleur", "ru": "Выбрать профиль цвета"}),
            L({"es": "Seleccionar intensidad", "en": "Select intensity", "pt": "Selecionar intensidade", "fr": "Sélectionner intensité", "ru": "Выбрать интенсивность"}),
            L({"es": "Seleccionar velocidad", "en": "Select speed", "pt": "Selecionar velocidade", "fr": "Sélectionner vitesse", "ru": "Выбрать скорость"}),
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        ]
        
        idx = show_rofi(L({"es": "Configuración Borde", "en": "Border Config", "pt": "Configuração Borda", "fr": "Config. Bordure", "ru": "Настройка рамки"}), options)
        
        if idx == -1 or idx == 5: break
        elif idx == 0:
            config["show_border"] = not show_border
            save_config(config)
        elif idx == 1:
            config["enabled"] = not enabled
            save_config(config)
        elif idx == 2: profile_submenu(config)
        elif idx == 3: intensity_submenu(config)
        elif idx == 4: speed_submenu(config)

def bspwm_heatmap_submenu(config, save_config):
    variants = [
        ("heatmap_red_cyan", L({"es": "Blanco->Rojo (Foco Cyan)", "en": "White->Red (Focus Cyan)", "pt": "Branco->Vermelho (Foco Ciano)", "fr": "Blanc->Rouge (Focus Cyan)", "ru": "Белый->Красный (Фокус Голубой)"})),
        ("heatmap_red_teal", L({"es": "Blanco->Rojo (Foco Turquesa)", "en": "White->Red (Focus Teal)", "pt": "Branco->Vermelho (Foco Turquesa)", "fr": "Blanc->Rouge (Focus Sarcelle)", "ru": "Белый->Красный (Фокус Бирюзовый)"})),
        ("heatmap_cyan_teal", L({"es": "Blanco->Cyan (Foco Turquesa)", "en": "White->Cyan (Focus Teal)", "pt": "Branco->Ciano (Foco Turquesa)", "fr": "Blanc->Cyan (Focus Sarcelle)", "ru": "Белый->Голубой (Фокус Бирюзовый)"})),
        ("heatmap_neon", L({"es": "Blanco->Magenta (Foco Turquesa)", "en": "White->Magenta (Focus Teal)", "pt": "Branco->Magenta (Foco Turquesa)", "fr": "Blanc->Magenta (Focus Sarcelle)", "ru": "Белый->Пурпурный (Фокус Бирюзовый)"}))
    ]
    
    while True:
        current = config.get("color_mode", "heatmap_red_cyan")
        if not current.startswith("heatmap"):
            current = "heatmap_red_cyan"
            
        options = []
        for v_val, v_lbl in variants:
            options.append(f"{ICON_CHECK if current == v_val else '   '} {v_lbl}")
        
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        title = L({"es": "Variantes Heatmap", "en": "Heatmap Variants", "pt": "Variantes Heatmap", "fr": "Variantes Heatmap", "ru": "Варианты Heatmap"})
        idx = show_rofi(title, options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if 0 <= idx < len(variants):
            config["color_mode"] = variants[idx][0]
            save_config(config)

def bspwm_submenu():
    import json
    CONFIG_FILE = os.path.expanduser("~/.config/polybar/bspwm.json")
    
    def load_config():
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    return json.load(f)
            except:
                pass
        return {
            "style": "circles",
            "color_mode": "heatmap_red_cyan",
            "hide_empty": False
        }

    def save_config(config):
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)
        launch_script = os.path.expanduser("~/dotfiles/config/polybar/launch.sh")
        if os.path.exists(launch_script):
            subprocess.Popen([launch_script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    styles = [
        ("circles", L({"es": "Estilo: Círculos (  )", "en": "Style: Circles (  )", "pt": "Estilo: Círculos (  )", "fr": "Style: Cercles (  )", "ru": "Стиль: Круги (  )"})),
        ("numbers", L({"es": "Estilo: Números Normales (1 2 3)", "en": "Style: Normal Numbers (1 2 3)", "pt": "Estilo: Números Normais (1 2 3)", "fr": "Style: Nombres Normaux (1 2 3)", "ru": "Стиль: Обычные Числа (1 2 3)"})),
        ("roman", L({"es": "Estilo: Números Romanos (I II III)", "en": "Style: Roman Numerals (I II III)", "pt": "Estilo: Numerais Romanos (I II III)", "fr": "Style: Chiffres Romains (I II III)", "ru": "Стиль: Римские Цифры (I II III)"})),
        ("icons_numbers", L({"es": "Estilo: Números + Iconos", "en": "Style: Numbers + Icons", "pt": "Estilo: Números + Ícones", "fr": "Style: Nombres + Icônes", "ru": "Стиль: Числа + Значки"})),
        ("squares", L({"es": "Estilo: Cuadrados (■ ◩ □)", "en": "Style: Squares (■ ◩ □)", "pt": "Estilo: Quadrados (■ ◩ □)", "fr": "Style: Carrés (■ ◩ □)", "ru": "Стиль: Квадраты (■ ◩ □)"}))
    ]
    
    color_modes = [
        ("heatmap", L({"es": "Color: Mapa de Calor 󰁕", "en": "Color: Heatmap 󰁕", "pt": "Cor: Mapa de Calor 󰁕", "fr": "Couleur: Carte Thermique 󰁕", "ru": "Цвет: Тепловая карта 󰁕"})),
        ("static", L({"es": "Color: Estático (Blanco)", "en": "Color: Static (White)", "pt": "Cor: Estático (Branco)", "fr": "Couleur: Statique (Blanc)", "ru": "Цвет: Статический (Белый)"}))
    ]

    while True:
        config = load_config()
        current_style = config.get("style", "circles")
        current_color = config.get("color_mode", "heatmap_red_cyan")
        if current_color == "heatmap": current_color = "heatmap_red_cyan"
        is_heatmap = current_color.startswith("heatmap")
        
        hide_empty = config.get("hide_empty", False)
        
        options = []
        
        for s_val, s_lbl in styles:
            options.append(f"{ICON_CHECK if current_style == s_val else '   '} {s_lbl}")
            
        for c_val, c_lbl in color_modes:
            checked = '   '
            if c_val == "heatmap" and is_heatmap:
                checked = ICON_CHECK
            elif c_val == current_color:
                checked = ICON_CHECK
            options.append(f"{checked} {c_lbl}")
            
        # Add a new option for border settings
        options.append(f"󰈈 " + L({"es": "Configuración de borde", "en": "Border Config", "pt": "Configuração da borda", "fr": "Configuration de bordure", "ru": "Настройка рамки"}))

        options.append(f"{ICON_CHECK if hide_empty else '   '} " + L({"es": "Ocultar espacios vacíos", "en": "Hide empty spaces", "pt": "Ocultar espaços vazios", "fr": "Masquer les espaces vides", "ru": "Скрывать пустые рабочие места"}))
        
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        title = L({"es": "Configuración BSPWM", "en": "BSPWM Config", "pt": "Configuração BSPWM", "fr": "Configuration BSPWM", "ru": "Настройка BSPWM"})
        idx = show_rofi(title, options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        # Map idx to actions
        if 0 <= idx < len(styles):
            config["style"] = styles[idx][0]
            save_config(config)
        elif len(styles) <= idx < len(styles) + len(color_modes):
            c_val = color_modes[idx - len(styles)][0]
            if c_val == "heatmap":
                bspwm_heatmap_submenu(config, save_config)
            else:
                config["color_mode"] = c_val
                save_config(config)
        elif idx == len(styles) + len(color_modes):
            border_submenu()
        elif idx == len(styles) + len(color_modes) + 1:
            config["hide_empty"] = not hide_empty
            save_config(config)

def polybar_menu():
    while True:
        enabled = get_enabled_polybar_modules()
        all_modules = ["date", "temperature", "cpu", "memory", "nvidia", "npu", "pulseaudio", "mic", "brightness", "wlan", "bluetooth", "battery", "camera", "powermenu"]
        
        # Mapping of module names to their Polybar icons
        module_icons = {
            "date": "󰃰",
            "temperature": "",
            "cpu": "",
            "memory": "",
            "nvidia": "󰢮",
            "npu": "󱚟",
            "pulseaudio": "",
            "mic": "󰍬",
            "brightness": "󰃠",
            "wlan": "󰖩",
            "bluetooth": "",
            "battery": "󰁹",
            "camera": "",
            "powermenu": ""
        }
        
        module_names = {
            "date": L({"es": "Fecha", "en": "Date &amp; Time", "pt": "Data", "fr": "Date", "ru": "Дата"}),
            "temperature": L({"es": "Temperatura", "en": "Temperature", "pt": "Temperatura", "fr": "Température", "ru": "Температура"}),
            "cpu": L({"es": "CPU", "en": "CPU", "pt": "CPU", "fr": "CPU", "ru": "ЦП"}),
            "memory": L({"es": "RAM", "en": "RAM", "pt": "RAM", "fr": "RAM", "ru": "ОЗУ"}),
            "nvidia": L({"es": "NVIDIA", "en": "NVIDIA", "pt": "NVIDIA", "fr": "NVIDIA", "ru": "NVIDIA"}),
            "npu": L({"es": "NPU", "en": "NPU", "pt": "NPU", "fr": "NPU", "ru": "NPU"}),
            "pulseaudio": L({"es": "Volumen", "en": "Volume", "pt": "Volume", "fr": "Volume", "ru": "Громкость"}),
            "mic": L({"es": "Micrófono", "en": "Microphone", "pt": "Microfone", "fr": "Microphone", "ru": "Микрофон"}),
            "brightness": L({"es": "Brillo", "en": "Brightness", "pt": "Brilho", "fr": "Luminosité", "ru": "Яркость"}),
            "wlan": L({"es": "Wi-Fi", "en": "Wi-Fi", "pt": "Wi-Fi", "fr": "Wi-Fi", "ru": "Wi-Fi"}),
            "bluetooth": L({"es": "Bluetooth", "en": "Bluetooth", "pt": "Bluetooth", "fr": "Bluetooth", "ru": "Bluetooth"}),
            "battery": L({"es": "Batería", "en": "Battery", "pt": "Bateria", "fr": "Batterie", "ru": "Батарея"}),
            "camera": L({"es": "Cámara", "en": "Camera", "pt": "Câmera", "fr": "Caméra", "ru": "Камера"}),
            "powermenu": L({"es": "Apagado", "en": "Power Menu", "pt": "Energia", "fr": "Alimentation", "ru": "Питание"})
        }
        
        options = []
        
        # Removed bspwm from here
        
        for mod in all_modules:
            icon = module_icons.get(mod, "󰅪") # Fallback to a generic icon
            mod_name = module_names.get(mod, mod)
            label = f"{icon} {mod_name}"
            if mod in enabled:
                label = f"{ICON_CHECK} {label}"
            else:
                label = f"   {label}" # Alignment
            options.append(label)
        
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        prompt = L({
            "es": "Módulos Polybar",
            "en": "Polybar Modules",
            "pt": "Módulos Polybar",
            "fr": "Modules Polybar",
            "ru": "Модули Polybar"
        })
        
        custom_theme = 'window { width: 500px; } listview { columns: 2; lines: 8; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'
        idx = show_rofi(prompt, options, theme_str=custom_theme)
        
        if idx == -1 or idx == len(options) - 1: # Cancel or Back
            break
            
        # The offset for togglable modules is 0 because BSPWM is no longer here
        selected_mod = all_modules[idx]

        if selected_mod == "temperature":
            temperature_submenu(enabled, all_modules)
        elif selected_mod == "date":
            date_submenu(enabled, all_modules)
        elif selected_mod == "pulseaudio":
            display_submenu("pulseaudio", enabled, all_modules, module_names["pulseaudio"], "~/.config/polybar/volume.json")
        elif selected_mod == "mic":
            display_submenu("mic", enabled, all_modules, module_names["mic"], "~/.config/polybar/mic.json")
        elif selected_mod == "brightness":
            display_submenu("brightness", enabled, all_modules, module_names["brightness"], "~/.config/polybar/brightness.json")
        elif selected_mod == "camera":
            camera_submenu(enabled, all_modules)
        else:
            if selected_mod in enabled:
                enabled.remove(selected_mod)
            else:
                enabled.append(selected_mod)
            
            # Sort enabled modules based on their original order in all_modules
            ordered_enabled = [mod for mod in all_modules if mod in enabled]
            set_enabled_polybar_modules(ordered_enabled)

def display_submenu(module_name, enabled, all_modules, title_str, config_path):
    import json
    CONFIG_FILE = os.path.expanduser(config_path)
    
    def load_config():
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    return json.load(f)
            except:
                pass
        return {"display_mode": "icon_only"}

    def save_config(config):
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)

    while True:
        config = load_config()
        display_mode = config.get("display_mode", "icon_only")
        
        is_module_enabled = module_name in enabled
        
        toggle_lbl_text = L({
            "es": "Módulo Polybar: ACTIVADO",
            "en": "Polybar Module: ENABLED",
            "pt": "Módulo Polybar: ATIVADO",
            "fr": "Module Polybar: ACTIVÉ",
            "ru": "Модуль Polybar: ВКЛЮЧЕН"
        }) if is_module_enabled else L({
            "es": "Módulo Polybar: DESACTIVADO",
            "en": "Polybar Module: DISABLED",
            "pt": "Módulo Polybar: DESATIVADO",
            "fr": "Module Polybar: DÉSACTIVÉ",
            "ru": "Модуль Polybar: ОТКЛЮЧЕН"
        })
        toggle_lbl = f"{ICON_CHECK if is_module_enabled else '   '} {toggle_lbl_text}"
        
        label_always = f"{ICON_CHECK if display_mode == 'always' else '   '} " + L({"es": "Mostrar siempre icono y números", "en": "Always show icon and numbers", "pt": "Sempre mostrar ícone e números", "fr": "Toujours afficher l'icône et les nombres", "ru": "Всегда показывать значок и числа"})
        label_icon_only = f"{ICON_CHECK if display_mode == 'icon_only' else '   '} " + L({"es": "Mostrar solo icono (ocultar números)", "en": "Show icon only (hide numbers)", "pt": "Mostrar apenas ícone (ocultar números)", "fr": "Afficher uniquement l'icône", "ru": "Показывать только значок"})
        
        options = [toggle_lbl, label_always, label_icon_only]
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        idx = show_rofi(title_str, options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            if module_name in enabled:
                enabled.remove(module_name)
            else:
                enabled.append(module_name)
            ordered_enabled = [mod for mod in all_modules if mod in enabled]
            set_enabled_polybar_modules(ordered_enabled)
        elif idx == 1:
            config["display_mode"] = "always"
            save_config(config)
        elif idx == 2:
            config["display_mode"] = "icon_only"
            save_config(config)

def temperature_submenu(enabled, all_modules):
    import json
    CONFIG_FILE = os.path.expanduser("~/.config/polybar/temperature.json")
    
    def load_config():
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    config = json.load(f)
                    if "show_text" in config:
                        config["display_mode"] = "always" if config["show_text"] else "never"
                        del config["show_text"]
                    if "display_mode" not in config:
                        config["display_mode"] = "never"
                    return config
            except:
                pass
        old_state = os.path.exists("/tmp/polybar_temp_state")
        return {"display_mode": "always" if old_state else "never", "unit": "C"}

    def save_config(config):
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)
        subprocess.run(["polybar-msg", "action", "temperature", "hook", "0"], capture_output=True)

    while True:
        config = load_config()
        display_mode = config.get("display_mode", "never")
        unit = config.get("unit", "C")
        
        is_module_enabled = "temperature" in enabled
        
        toggle_lbl_text = L({
            "es": "Módulo Polybar: ACTIVADO",
            "en": "Polybar Module: ENABLED",
            "pt": "Módulo Polybar: ATIVADO",
            "fr": "Module Polybar: ACTIVÉ",
            "ru": "Модуль Polybar: ВКЛЮЧЕН"
        }) if is_module_enabled else L({
            "es": "Módulo Polybar: DESACTIVADO",
            "en": "Polybar Module: DISABLED",
            "pt": "Módulo Polybar: DESATIVADO",
            "fr": "Module Polybar: DÉSACTIVÉ",
            "ru": "Модуль Polybar: ОТКЛЮЧЕН"
        })
        toggle_lbl = f"{ICON_CHECK if is_module_enabled else '   '} {toggle_lbl_text}"
        
        label_always = f"{ICON_CHECK if display_mode == 'always' else '   '} " + L({"es": "Mostrar icono y cantidad siempre", "en": "Always show icon and value", "pt": "Sempre mostrar ícone e valor", "fr": "Toujours afficher l'icône et la valeur", "ru": "Всегда показывать значок и значение"})
        label_never = f"{ICON_CHECK if display_mode == 'never' else '   '} " + L({"es": "Mostrar solo icono", "en": "Show icon only", "pt": "Mostrar apenas ícone", "fr": "Afficher uniquement l'icône", "ru": "Показывать только значок"})
        label_warning = f"{ICON_CHECK if display_mode == 'warning' else '   '} " + L({"es": "Mostrar cantidad si está caliente", "en": "Show value if hot", "pt": "Mostrar valor se estiver quente", "fr": "Afficher la valeur si chaud", "ru": "Показывать значение, если горячо"})
        
        label_c = f"{ICON_CHECK if unit == 'C' else '   '} Celsius (°C)"
        label_f = f"{ICON_CHECK if unit == 'F' else '   '} Fahrenheit (°F)"
        label_k = f"{ICON_CHECK if unit == 'K' else '   '} Kelvin (K)"
        
        options = [
            toggle_lbl,
            label_always,
            label_never,
            label_warning,
            label_c,
            label_f,
            label_k,
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        ]
        
        idx = show_rofi(L({"es": "Temperatura", "en": "Temperature", "pt": "Temperatura", "fr": "Température", "ru": "Температура"}), options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            if "temperature" in enabled:
                enabled.remove("temperature")
            else:
                enabled.append("temperature")
            ordered_enabled = [mod for mod in all_modules if mod in enabled]
            set_enabled_polybar_modules(ordered_enabled)
        elif idx == 1:
            config["display_mode"] = "always"
            save_config(config)
        elif idx == 2:
            config["display_mode"] = "never"
            save_config(config)
        elif idx == 3:
            config["display_mode"] = "warning"
            save_config(config)
        elif idx == 4:
            config["unit"] = "C"
            save_config(config)
        elif idx == 5:
            config["unit"] = "F"
            save_config(config)
        elif idx == 6:
            config["unit"] = "K"
            save_config(config)

def date_submenu(enabled, all_modules):
    import json
    import time
    import locale
    CONFIG_FILE = os.path.expanduser("~/.config/polybar/date.json")
    
    lang = get_current_lang()
    locale_map = {
        "es": "es_ES.UTF-8",
        "en": "en_US.UTF-8",
        "pt": "pt_BR.UTF-8",
        "fr": "fr_FR.UTF-8",
        "ru": "ru_RU.UTF-8"
    }
    loc = locale_map.get(lang, "en_US.UTF-8")
    try:
        locale.setlocale(locale.LC_TIME, loc)
    except locale.Error:
        try:
            locale.setlocale(locale.LC_TIME, "C")
        except:
            pass

    def load_config():
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    return json.load(f)
            except:
                pass
        return {"format": "%H:%M", "show_alt": False}

    def save_config(config):
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)

    formats = [
        ("%H:%M", L({"es": "14:30 (24h)", "en": "14:30 (24h)", "pt": "14:30 (24h)", "fr": "14:30 (24h)", "ru": "14:30 (24h)"})),
        ("%H:%M:%S", L({"es": "14:30:05 (24h+seg)", "en": "14:30:05 (24h+sec)", "pt": "14:30:05 (24h+seg)", "fr": "14:30:05 (24h+sec)", "ru": "14:30:05 (24h+сек)"})),
        ("%I:%M %p", L({"es": "02:30 PM (12h)", "en": "02:30 PM (12h)", "pt": "02:30 PM (12h)", "fr": "02:30 PM (12h)", "ru": "02:30 PM (12h)"})),
        ("%I:%M:%S %p", L({"es": "02:30:05 PM (12h+seg)", "en": "02:30:05 PM (12h+sec)", "pt": "02:30:05 PM (12h+seg)", "fr": "02:30:05 PM (12h+sec)", "ru": "02:30:05 PM (12h+сек)"})),
        ("%Y-%m-%d %H:%M", L({"es": "2023-10-25 14:30 (Fecha)", "en": "2023-10-25 14:30 (Date)", "pt": "2023-10-25 14:30 (Data)", "fr": "2023-10-25 14:30 (Date)", "ru": "2023-10-25 14:30 (Дата)"})),
        ("%Y-%m-%d %H:%M:%S", L({"es": "2023-10-25 14:30:05 (Fecha+s)", "en": "2023-10-25 14:30:05 (Date+s)", "pt": "2023-10-25 14:30:05 (Data+s)", "fr": "2023-10-25 14:30:05 (Date+s)", "ru": "2023-10-25 14:30:05 (Дата+с)"})),
        ("%a, %d %b - %H:%M", L({"es": "Wed, 25 Oct - 14:30 (Día)", "en": "Wed, 25 Oct - 14:30 (Day)", "pt": "Wed, 25 Oct - 14:30 (Dia)", "fr": "Wed, 25 Oct - 14:30 (Jour)", "ru": "Wed, 25 Oct - 14:30 (День)"})),
        ("%a, %d %b - %H:%M:%S", L({"es": "Wed, 25 Oct - 14:30:05 (Día+s)", "en": "Wed, 25 Oct - 14:30:05 (Day+s)", "pt": "Wed, 25 Oct - 14:30:05 (Dia+s)", "fr": "Wed, 25 Oct - 14:30:05 (Jour+s)", "ru": "Wed, 25 Oct - 14:30:05 (День+с)"}))
    ]

    while True:
        config = load_config()
        current_fmt = config.get("format", "%H:%M")
        
        is_module_enabled = "date" in enabled
        
        toggle_lbl_text = L({
            "es": "Módulo Polybar: ACTIVADO",
            "en": "Polybar Module: ENABLED",
            "pt": "Módulo Polybar: ATIVADO",
            "fr": "Module Polybar: ACTIVÉ",
            "ru": "Модуль Polybar: ВКЛЮЧЕН"
        }) if is_module_enabled else L({
            "es": "Módulo Polybar: DESACTIVADO",
            "en": "Polybar Module: DISABLED",
            "pt": "Módulo Polybar: DESATIVADO",
            "fr": "Module Polybar: DÉSACTIVÉ",
            "ru": "Модуль Polybar: ОТКЛЮЧЕН"
        })
        toggle_lbl = f"{ICON_CHECK if is_module_enabled else '   '} {toggle_lbl_text}"
        
        options = [toggle_lbl]
        
        for fmt, desc in formats:
            example = time.strftime(fmt)
            label = f"{desc} -> {example}"
            options.append(f"{ICON_CHECK if current_fmt == fmt else '   '} {label}")
            
        tz_opt_label = f"󰥔 " + L({"es": "Cambiar Zona Horaria...", "en": "Change Timezone...", "pt": "Alterar Fuso Horário...", "fr": "Changer le fuseau horaire...", "ru": "Изменить часовой пояс..."})
        options.append(tz_opt_label)

        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        idx = show_rofi(L({"es": "Fecha y Hora", "en": "Date & Time", "pt": "Data e Hora", "fr": "Date et Heure", "ru": "Дата и время"}), options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            if "date" in enabled:
                enabled.remove("date")
            else:
                enabled.append("date")
            ordered_enabled = [mod for mod in all_modules if mod in enabled]
            set_enabled_polybar_modules(ordered_enabled)
        elif 1 <= idx <= len(formats):
            config["format"] = formats[idx-1][0]
            save_config(config)
        elif idx == len(options) - 2:
            timezone_menu()

def get_current_cursor():
    cursor_file = os.path.expanduser("~/.config/dotfiles/cursor")
    if os.path.exists(cursor_file):
        with open(cursor_file, "r") as f:
            return f.read().strip()
    return "Bibata-Modern-Ice"

def set_cursor(cursor_theme):
    # Save to dotfiles state
    cursor_file = os.path.expanduser("~/.config/dotfiles/cursor")
    os.makedirs(os.path.dirname(cursor_file), exist_ok=True)
    with open(cursor_file, "w") as f:
        f.write(cursor_theme)

    # Update ~/.icons/default/index.theme
    index_theme_dir = os.path.expanduser("~/.icons/default")
    os.makedirs(index_theme_dir, exist_ok=True)
    with open(os.path.join(index_theme_dir, "index.theme"), "w") as f:
        f.write(f"[Icon Theme]\nInherits={cursor_theme}\n")

    # Update ~/.config/gtk-3.0/settings.ini
    gtk_settings = os.path.expanduser("~/.config/gtk-3.0/settings.ini")
    if os.path.exists(gtk_settings):
        with open(gtk_settings, "r") as f:
            lines = f.readlines()
        with open(gtk_settings, "w") as f:
            for line in lines:
                if line.startswith("gtk-cursor-theme-name"):
                    f.write(f"gtk-cursor-theme-name={cursor_theme}\n")
                else:
                    f.write(line)
    else:
        os.makedirs(os.path.dirname(gtk_settings), exist_ok=True)
        with open(gtk_settings, "w") as f:
            f.write(f"[Settings]\ngtk-cursor-theme-name={cursor_theme}\n")

    # Update ~/.Xresources
    xresources = os.path.expanduser("~/.Xresources")
    if os.path.exists(xresources):
        with open(xresources, "r") as f:
            lines = f.readlines()
        with open(xresources, "w") as f:
            found = False
            for line in lines:
                if line.startswith("Xcursor.theme:"):
                    f.write(f"Xcursor.theme: {cursor_theme}\n")
                    found = True
                else:
                    f.write(line)
            if not found:
                f.write(f"Xcursor.theme: {cursor_theme}\n")
    else:
        with open(xresources, "w") as f:
            f.write(f"Xcursor.theme: {cursor_theme}\n")

    # Apply
    subprocess.run(["xrdb", "-merge", xresources])
    subprocess.run(["xsetroot", "-cursor_name", "left_ptr"])

    msg = L({
        "es": f"Cursor cambiado a {cursor_theme}",
        "en": f"Cursor changed to {cursor_theme}",
        "pt": f"Cursor alterado para {cursor_theme}",
        "fr": f"Curseur changé en {cursor_theme}",
        "ru": f"Курсор изменен на {cursor_theme}"
    })
    subprocess.Popen(["notify-send", L({"es": "Sistema", "en": "System", "pt": "Sistema", "fr": "Système", "ru": "Система"}), msg, "-i", "input-mouse"])

def cursor_submenu():
    cursors = [
        ("Bibata-Modern-Ice", "Bibata Modern Ice"),
        ("Bibata-Modern-Classic", "Bibata Modern Classic"),
        ("macOS-Monterey", "macOS Monterey"),
        ("Nordzy-cursors", "Nordzy Cursors"),
        ("breeze_cursors", "Breeze Snow"),
        ("LyraB-cursors", "LyraB Cursors"),
        ("WinSur-dark-cursors", "WinSur Dark Cursors")
    ]
    
    while True:
        current = get_current_cursor()
        options = []
        
        # Add "Base/Default" option (Adwaita)
        if current == "Adwaita":
            options.append(f"{ICON_CHECK} Base (Adwaita)")
        else:
            options.append(f"   Base (Adwaita)")
        
        for code, name in cursors:
            if current == code:
                options.append(f"{ICON_CHECK} {name}")
            else:
                options.append(f"   {name}")
        
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        
        idx = show_rofi(L({"es": "Cursor", "en": "Cursor", "pt": "Cursor", "fr": "Curseur", "ru": "Курсор"}), options)
        
        if idx == -1 or idx == len(options) - 1:
            break
        
        if idx == 0:
            set_cursor("Adwaita")
        elif 0 < idx <= len(cursors):
            set_cursor(cursors[idx-1][0])

def wallpaper_menu():
    mode_file = os.path.expanduser("~/.config/dotfiles/wallpaper_mode")
    custom_file = os.path.expanduser("~/.config/dotfiles/custom_wallpaper_path")
    
    while True:
        current_mode = "dynamic"
        if os.path.exists(mode_file):
            with open(mode_file, "r") as f:
                current_mode = f.read().strip()
                
        dynamic_lbl = L({"es": "Modo Dinámico (Por hora)", "en": "Dynamic Mode (Time of day)", "pt": "Modo Dinâmico (Por hora)", "fr": "Mode Dynamique (Par heure)", "ru": "Динамический режим (По времени)"})
        custom_lbl = L({"es": "Elegir Wallpaper...", "en": "Choose Wallpaper...", "pt": "Escolher Wallpaper...", "fr": "Choisir Fond d'écran...", "ru": "Выбрать обои..."})
        
        options = [
            f"{ICON_CHECK if current_mode == 'dynamic' else '   '} {dynamic_lbl}",
            f"{ICON_CHECK if current_mode == 'custom' else '   '} {custom_lbl}",
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        ]
        
        title = L({"es": "Fondo de Pantalla", "en": "Wallpaper", "pt": "Papel de Parede", "fr": "Fond d'écran", "ru": "Обои"})
        idx = show_rofi(title, options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        os.makedirs(os.path.dirname(mode_file), exist_ok=True)
        if idx == 0:
            with open(mode_file, "w") as f: f.write("dynamic")
            subprocess.run(["pkill", "-USR1", "-f", "dynamic_wallpaper.sh"])
        elif idx == 1:
            wp_dir = os.path.expanduser("~/Pictures/Wallpapers")
            if os.path.exists(wp_dir):
                images = sorted([f for f in os.listdir(wp_dir) if f.lower().endswith(('.png', '.jpg', '.jpeg'))])
                while True:
                    current_custom = ""
                    if os.path.exists(custom_file):
                        with open(custom_file, "r") as f:
                            current_custom = f.read().strip()
                    
                    img_options = []
                    for img in images:
                        is_active = current_custom == os.path.join(wp_dir, img)
                        img_options.append(f"{ICON_CHECK if is_active else '   '} {img}")
                    
                    img_options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
                    
                    img_idx = show_rofi("Select Image", img_options)
                    if img_idx == -1 or img_idx == len(images):
                        break
                    
                    selected_path = os.path.join(wp_dir, images[img_idx])
                    with open(custom_file, "w") as f: f.write(selected_path)
                    with open(mode_file, "w") as f: f.write("custom")
                    subprocess.run(["pkill", "-USR1", "-f", "dynamic_wallpaper.sh"])

def get_current_lockscreen_mode():
    mode_file = os.path.expanduser("~/.config/dotfiles/lockscreen_mode")
    if os.path.exists(mode_file):
        try:
            with open(mode_file, "r") as f:
                val = f.read().strip()
                if val in ("wallpaper", "screen"):
                    return val
        except OSError:
            pass
    return "wallpaper"

def set_lockscreen_mode(mode):
    mode_file = os.path.expanduser("~/.config/dotfiles/lockscreen_mode")
    os.makedirs(os.path.dirname(mode_file), exist_ok=True)
    with open(mode_file, "w") as f:
        f.write(mode + "\n")

    if mode == "wallpaper" and not os.path.exists("/tmp/current_wallpaper_blurred.png"):
        subprocess.run(["killall", "-q", "-USR1", "dynamic_wallpaper.sh"])

    if mode == "screen":
        msg = L({
            "es": "Bloqueo configurado: Pantalla actual difuminada",
            "en": "Lock screen set to: Blurred current screen",
            "pt": "Bloqueio definido: Tela atual desfocada",
            "fr": "Verrouillage défini : Écran actuel flouté",
            "ru": "Блокировка: Размытый текущий экран"
        })
    else:
        msg = L({
            "es": "Bloqueo configurado: Fondo de pantalla difuminado",
            "en": "Lock screen set to: Blurred wallpaper",
            "pt": "Bloqueio definido: Papel de parede desfocado",
            "fr": "Verrouillage défini : Fond d'écran flouté",
            "ru": "Блокировка: Размытые обои"
        })

    title = L({
        "es": "Pantalla de Bloqueo",
        "en": "Lock Screen",
        "pt": "Tela de Bloqueio",
        "fr": "Écran de verrouillage",
        "ru": "Экран блокировки"
    })
    subprocess.Popen(["notify-send", title, msg, "-i", "system-lock-screen"])

def is_face_auth_user_enrolled():
    import getpass, glob
    user = os.environ.get("USER") or getpass.getuser()
    per_user_markers = glob.glob("/run/face-auth/enrolled.*")
    if per_user_markers:
        return os.path.exists(f"/run/face-auth/enrolled.{user}")
    return os.path.exists("/run/face-auth/enrolled")

def get_face_auth_enabled():
    flag_file = os.path.expanduser("~/.config/dotfiles/face_auth_enabled")
    if os.path.exists(flag_file):
        try:
            with open(flag_file, "r", encoding="utf-8", errors="ignore") as f:
                return f.read().strip().lower() != "off"
        except OSError:
            pass
    return True

def set_face_auth_enabled(enabled):
    flag_file = os.path.expanduser("~/.config/dotfiles/face_auth_enabled")
    os.makedirs(os.path.dirname(flag_file), exist_ok=True)
    with open(flag_file, "w") as f:
        f.write("on\n" if enabled else "off\n")

    title = L({
        "es": "Pantalla de Bloqueo",
        "en": "Lock Screen",
        "pt": "Tela de Bloqueio",
        "fr": "Écran de verrouillage",
        "ru": "Экран блокировки"
    })
    if enabled:
        msg = L({
            "es": "Desbloqueo facial IR: ACTIVADO (presiona Enter en i3lock)",
            "en": "IR Face Unlock: ENABLED (press Enter in i3lock)",
            "pt": "Desbloqueio facial IR: ATIVADO (pressione Enter no i3lock)",
            "fr": "Déverrouillage facial IR : ACTIVÉ (appuyez sur Entrée)",
            "ru": "IR разблокировка лицом: ВКЛЮЧЕНА"
        })
    else:
        msg = L({
            "es": "Desbloqueo facial IR: DESACTIVADO",
            "en": "IR Face Unlock: DISABLED",
            "pt": "Desbloqueio facial IR: DESATIVADO",
            "fr": "Déverrouillage facial IR : DÉSACTIVÉ",
            "ru": "IR разблокировка лицом: ОТКЛЮЧЕНА"
        })
    subprocess.Popen(["notify-send", title, msg, "-i", "system-lock-screen"])

def lockscreen_menu():
    while True:
        current_mode = get_current_lockscreen_mode()
        has_face_auth = (
            (os.path.exists("/run/face-auth/face-auth.sock") or os.path.exists("/etc/systemd/system/face-auth.service"))
            and is_face_auth_user_enrolled()
        )
        face_enabled = get_face_auth_enabled() if has_face_auth else False

        wp_lbl = L({
            "es": "Fondo de pantalla difuminado",
            "en": "Blurred wallpaper",
            "pt": "Papel de parede desfocado",
            "fr": "Fond d'écran flouté",
            "ru": "Размытые обои"
        })
        screen_lbl = L({
            "es": "Pantalla actual difuminada",
            "en": "Blurred current screen",
            "pt": "Tela atual desfocada",
            "fr": "Écran actuel flouté",
            "ru": "Размытый текущий экран"
        })

        options = [
            f"{ICON_CHECK if current_mode == 'wallpaper' else '   '} {ICON_WALLPAPER}{wp_lbl}",
            f"{ICON_CHECK if current_mode == 'screen' else '   '} {ICON_SCREEN}{screen_lbl}",
        ]
        if has_face_auth:
            face_lbl = L({
                "es": "Desbloqueo Facial IR: ACTIVADO",
                "en": "IR Face Unlock: ENABLED",
                "pt": "Desbloqueio Facial IR: ATIVADO",
                "fr": "Déverrouillage Facial IR : ACTIVÉ",
                "ru": "IR Распознавание лица: ВКЛ"
            }) if face_enabled else L({
                "es": "Desbloqueo Facial IR: DESACTIVADO",
                "en": "IR Face Unlock: DISABLED",
                "pt": "Desbloqueio Facial IR: DESATIVADO",
                "fr": "Déverrouillage Facial IR : DÉSACTIVÉ",
                "ru": "IR Распознавание лица: ВЫКЛ"
            })
            options.append(f"{ICON_CHECK if face_enabled else '   '} {ICON_FACE}{face_lbl}")

        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))

        title = L({
            "es": "Pantalla de Bloqueo",
            "en": "Lock Screen",
            "pt": "Tela de Bloqueio",
            "fr": "Écran de verrouillage",
            "ru": "Экран блокировки"
        })
        idx = show_rofi(title, options)

        if idx == -1 or idx == len(options) - 1:
            break

        if idx == 0:
            set_lockscreen_mode("wallpaper")
        elif idx == 1:
            set_lockscreen_mode("screen")
        elif has_face_auth and idx == 2:
            set_face_auth_enabled(not face_enabled)

def picom_submenu():
    import re
    picom_conf_path = os.path.expanduser("~/dotfiles/config/picom/picom.conf")
    
    def read_picom_conf():
        try:
            with open(picom_conf_path, "r") as f:
                return f.read()
        except:
            return ""

    def write_picom_conf(content):
        with open(picom_conf_path, "w") as f:
            f.write(content)
        # Wait for picom to fully exit before restarting to avoid losing the compositor
        restart_cmd = "killall -q picom; while pgrep -x picom >/dev/null; do sleep 0.1; done; picom -b --config ~/dotfiles/config/picom/picom.conf"
        subprocess.Popen(restart_cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    while True:
        conf = read_picom_conf()
        
        has_animations = re.search(r'^animations\s*=\s*\(', conf, re.MULTILINE) is not None
        has_shadow = re.search(r'^shadow\s*=\s*true;', conf, re.MULTILINE) is not None
        has_vsync = re.search(r'^vsync\s*=\s*true;', conf, re.MULTILINE) is not None
        
        lbl_anim = f"{ICON_CHECK if has_animations else '   '} " + L({"es": "Animaciones de ventanas", "en": "Window Animations", "pt": "Animações de janelas", "fr": "Animations de fenêtres", "ru": "Анимации окон"})
        lbl_shadow = f"{ICON_CHECK if has_shadow else '   '} " + L({"es": "Sombras", "en": "Shadows", "pt": "Sombras", "fr": "Ombres", "ru": "Тени"})
        lbl_vsync = f"{ICON_CHECK if has_vsync else '   '} " + L({"es": "VSync (Anti-tearing)", "en": "VSync (Anti-tearing)", "pt": "VSync (Anti-tearing)", "fr": "VSync (Anti-déchirure)", "ru": "VSync (Анти-разрыв)"})
        
        options = [
            lbl_anim,
            lbl_shadow,
            lbl_vsync,
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        ]
        
        idx = show_rofi(L({"es": "Efectos Visuales (Picom)", "en": "Visual Effects (Picom)", "pt": "Efeitos Visuais (Picom)", "fr": "Effets Visuels (Picom)", "ru": "Визуальные эффекты (Picom)"}), options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            if has_animations:
                new_conf = re.sub(r'^animations\s*=\s*\([\s\S]*?^\);', lambda m: "\n".join(["# " + line for line in m.group(0).split("\n")]), conf, flags=re.MULTILINE)
            else:
                new_conf = re.sub(r'^# animations\s*=\s*\([\s\S]*?^# \);', lambda m: "\n".join([line.replace("# ", "", 1) if line.startswith("# ") else line.replace("#", "", 1) if line.startswith("#") else line for line in m.group(0).split("\n")]), conf, flags=re.MULTILINE)
            write_picom_conf(new_conf)
        elif idx == 1:
            if has_shadow:
                new_conf = re.sub(r'^shadow\s*=\s*true;', 'shadow = false;', conf, flags=re.MULTILINE)
            else:
                new_conf = re.sub(r'^shadow\s*=\s*false;', 'shadow = true;', conf, flags=re.MULTILINE)
            write_picom_conf(new_conf)
        elif idx == 2:
            if has_vsync:
                new_conf = re.sub(r'^vsync\s*=\s*true;', 'vsync = false;', conf, flags=re.MULTILINE)
            else:
                new_conf = re.sub(r'^vsync\s*=\s*false;', 'vsync = true;', conf, flags=re.MULTILINE)
            write_picom_conf(new_conf)

def desktop_menu():
    while True:
        bspwm_text = L({"es": "Gestor de ventanas (BSPWM)", "en": "Window Manager (BSPWM)", "pt": "Gerenciador de Janelas (BSPWM)", "fr": "Gestionnaire de fenêtres (BSPWM)", "ru": "Оконный менеджер (BSPWM)"})
        polybar_text = L({"es": "Barra de estado (Polybar)", "en": "Status Bar (Polybar)", "pt": "Barra de status (Polybar)", "fr": "Barre d'état (Polybar)", "ru": "Строка состояния (Polybar)"})
        picom_text = L({"es": "Efectos Visuales (Picom)", "en": "Visual Effects (Picom)", "pt": "Efeitos Visuais (Picom)", "fr": "Effets Visuels (Picom)", "ru": "Визуальные эффекты (Picom)"})
        
        options = [
            f"󰕮 {bspwm_text}",
            f"{ICON_POLYBAR} {polybar_text}",
            f"󰗈 {picom_text}",
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        ]
        
        title = L({"es": "Entorno", "en": "Desktop", "pt": "Ambiente", "fr": "Environnement", "ru": "Окружение"})
        idx = show_rofi(title, options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            bspwm_submenu()
        elif idx == 1:
            polybar_menu()
        elif idx == 2:
            picom_submenu()

def whisper_menu():
    import json
    from pathlib import Path

    CONFIG_FILE = os.path.expanduser("~/.config/dotfiles/whisper.json")
    VENV_PYTHON = os.path.expanduser("~/.local/share/dotfiles-whisper/venv/bin/python")
    DICTATE_SCRIPT = os.path.expanduser("~/.config/bspwm/scripts/whisper_dictate.py")
    SETUP_SCRIPT = os.path.expanduser("~/dotfiles/scripts/setup_whisper.sh")

    DEFAULT_CFG = {
        "model": "large-v3-turbo",
        "language": "auto",
        "mode": "hybrid",
        "idle_timeout": 300,
        "device": "auto",
        "post_action": "copy",
    }

    def load_cfg():
        cfg = dict(DEFAULT_CFG)
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        cfg.update(data)
            except Exception:
                pass
        return cfg

    def save_cfg(cfg, apply_daemon=False):
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        if apply_daemon and os.path.exists(DICTATE_SCRIPT):
            subprocess.Popen(
                [DICTATE_SCRIPT, "--apply-config"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

    def get_daemon_status():
        if not os.path.exists(DICTATE_SCRIPT):
            return {"running": False}
        try:
            out = subprocess.check_output(
                [DICTATE_SCRIPT, "--daemon-status"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).strip()
            return json.loads(out)
        except Exception:
            return {"running": False}

    def is_model_cached(model_name):
        hf_hub = Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface")) / "hub"
        if not hf_hub.exists():
            return False
        key = model_name.lower()
        suffixes = [f"-{key}"]
        if key == "large-v3-turbo":
            suffixes.append("-turbo")
        for d in hf_hub.glob("models--*whisper*"):
            name = d.name.lower()
            if any(name.endswith(suf) for suf in suffixes):
                snaps = d / "snapshots"
                if snaps.exists() and any((p / "model.bin").exists() for p in snaps.iterdir() if p.is_dir()):
                    return True
        return False

    def model_submenu():
        models = [
            ("tiny",           "tiny",           "~75 MB",  L({"es": "Ultra rápido · básico",       "en": "Ultra fast · basic",       "pt": "Ultra rápido · básico",       "fr": "Ultra rapide · basique",   "ru": "Очень быстрая · базовая"})),
            ("base",           "base",           "~145 MB", L({"es": "Muy rápido · ligero",         "en": "Very fast · light",        "pt": "Muito rápido · leve",         "fr": "Très rapide · léger",      "ru": "Очень быстрая · лёгкая"})),
            ("small",          "small",          "~480 MB", L({"es": "Equilibrado · ideal CPU",     "en": "Balanced · ideal for CPU", "pt": "Equilibrado · ideal CPU",     "fr": "Équilibré · idéal CPU",    "ru": "Баланс · идеально для CPU"})),
            ("medium",         "medium",         "~1.5 GB", L({"es": "Intermedio · alta precisión", "en": "Mid-size · high accuracy", "pt": "Intermediário · alta prec.",  "fr": "Intermédiaire · précis",   "ru": "Средняя · высокая точность"})),
            ("large-v3-turbo", "large-v3-turbo", "~1.6 GB", L({"es": "Recomendado · rápido ES/EN",  "en": "Recommended · fast ES/EN", "pt": "Recomendado · rápido ES/EN",  "fr": "Recommandé · rapide",      "ru": "Рекомендуется · быстрая"})),
            ("large-v3",       "large-v3",       "~3.0 GB", L({"es": "Máxima precisión · pesado",   "en": "Max accuracy · heavy",     "pt": "Precisão máxima · pesado",    "fr": "Précision max · lourd",    "ru": "Макс. точность · тяжёлая"})),
        ]
        cached_tag = L({"es": "local", "en": "cached", "pt": "local", "fr": "en cache", "ru": "в кэше"})
        model_theme = 'window { width: 700px; } listview { columns: 1; lines: 8; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'
        while True:
            cfg = load_cfg()
            curr = cfg.get("model", "large-v3-turbo")
            options = []
            for key, name, size, desc in models:
                check = ICON_CHECK if curr == key else "   "
                badge = f" <span color='#00FFB3'>[{cached_tag}]</span>" if is_model_cached(key) else ""
                options.append(
                    f"{check} <b>{name}</b> <span color='#888888'>({size})</span> — {desc}{badge}"
                )
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(
                L({"es": "Modelo Whisper", "en": "Whisper Model", "pt": "Modelo Whisper", "fr": "Modèle Whisper", "ru": "Модель Whisper"}),
                options,
                markup=True,
                theme_str=model_theme,
            )
            if idx == -1 or idx == len(options) - 1:
                break
            if 0 <= idx < len(models):
                cfg["model"] = models[idx][0]
                save_cfg(cfg, apply_daemon=True)
                subprocess.Popen([
                    "notify-send",
                    L({"es": "Dictado Whisper", "en": "Whisper Dictation", "pt": "Ditado Whisper", "fr": "Dictée Whisper", "ru": "Диктовка Whisper"}),
                    L({
                        "es": f"Modelo cambiado a {models[idx][1]}",
                        "en": f"Model changed to {models[idx][1]}",
                        "pt": f"Modelo alterado para {models[idx][1]}",
                        "fr": f"Modèle changé pour {models[idx][1]}",
                        "ru": f"Модель изменена на {models[idx][1]}",
                    }),
                    "-i", "audio-input-microphone",
                ])

    def mode_submenu():
        modes = [
            ("hybrid",  ICON_BOLT, L({"es": "Híbrido (auto-descarga tras inactividad)", "en": "Hybrid (auto-unload when idle)", "pt": "Híbrido (descarrega ao ficar ocioso)", "fr": "Hybride (déchargement auto)", "ru": "Гибридный (автовыгрузка)"})),
            ("cold",    ICON_SNOW, L({"es": "Frío (libera RAM/GPU al terminar)",        "en": "Cold (frees RAM/GPU immediately)", "pt": "Frio (libera RAM/GPU ao terminar)",   "fr": "Froid (libère RAM/GPU)",     "ru": "Холодный (сразу освобождает)"})),
            ("instant", ICON_CLOCK, L({"es": "Instantáneo (siempre cargado)",           "en": "Instant (always loaded)",          "pt": "Instantâneo (sempre carregado)",      "fr": "Instantané (toujours prêt)", "ru": "Мгновенный (всегда в памяти)"})),
        ]
        timeouts = [
            (60,  L({"es": "1 minuto",   "en": "1 minute",   "pt": "1 minuto",   "fr": "1 minute",   "ru": "1 минута"})),
            (180, L({"es": "3 minutos",  "en": "3 minutes",  "pt": "3 minutos",  "fr": "3 minutes",  "ru": "3 минуты"})),
            (300, L({"es": "5 minutos",  "en": "5 minutes",  "pt": "5 minutos",  "fr": "5 minutes",  "ru": "5 минут"})),
            (900, L({"es": "15 minutos", "en": "15 minutes", "pt": "15 minutos", "fr": "15 minutes", "ru": "15 минут"})),
        ]
        mode_theme = 'window { width: 680px; } listview { columns: 1; lines: 8; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'
        while True:
            cfg = load_cfg()
            curr_mode = cfg.get("mode", "hybrid")
            curr_timeout = int(cfg.get("idle_timeout", 300))
            options = [f"{ICON_CHECK if curr_mode == m[0] else '   '} {m[1]}{m[2]}" for m in modes]
            if curr_mode == "hybrid":
                mins = max(1, curr_timeout // 60)
                options.append(
                    f"    {ICON_CLOCK}" + L({
                        "es": f"Auto-descarga tras: {mins} min...",
                        "en": f"Auto-unload after: {mins} min...",
                        "pt": f"Descarregar após: {mins} min...",
                        "fr": f"Déchargement après : {mins} min...",
                        "ru": f"Выгрузка через: {mins} мин...",
                    })
                )
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(
                L({"es": "Modo de Carga", "en": "Loading Mode", "pt": "Modo de Carga", "fr": "Mode de chargement", "ru": "Режим загрузки"}),
                options,
                theme_str=mode_theme,
            )
            if idx == -1 or idx == len(options) - 1:
                break
            if 0 <= idx < len(modes):
                cfg["mode"] = modes[idx][0]
                save_cfg(cfg, apply_daemon=True)
            elif curr_mode == "hybrid" and idx == len(modes):
                t_opts = [f"{ICON_CHECK if curr_timeout == sec else '   '} {ICON_CLOCK}{lbl}" for sec, lbl in timeouts]
                t_opts.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
                t_idx = show_rofi(
                    L({"es": "Tiempo de inactividad", "en": "Idle Timeout", "pt": "Tempo de inatividade", "fr": "Délai d'inactivité", "ru": "Таймаут простоя"}),
                    t_opts,
                )
                if 0 <= t_idx < len(timeouts):
                    cfg["idle_timeout"] = timeouts[t_idx][0]
                    save_cfg(cfg, apply_daemon=False)

    def whisper_lang_submenu():
        langs = [
            ("auto", L({"es": "Auto-detectar (mezcla ES/EN/...)", "en": "Auto-detect (mixed ES/EN/...)", "pt": "Detectar automaticamente", "fr": "Détection automatique", "ru": "Автоопределение"})),
            ("es",   "Español (ES)"),
            ("en",   "English (EN)"),
            ("pt",   "Português (PT)"),
            ("fr",   "Français (FR)"),
            ("ru",   "Русский (RU)"),
        ]
        while True:
            cfg = load_cfg()
            curr = cfg.get("language", "auto")
            options = [f"{ICON_CHECK if curr == code else '   '} {ICON_LANG}{lbl}" for code, lbl in langs]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(
                L({"es": "Idioma de Dictado", "en": "Dictation Language", "pt": "Idioma do Ditado", "fr": "Langue de dictée", "ru": "Язык диктовки"}),
                options,
            )
            if idx == -1 or idx == len(options) - 1:
                break
            if 0 <= idx < len(langs):
                cfg["language"] = langs[idx][0]
                save_cfg(cfg, apply_daemon=False)

    def device_submenu():
        devices = [
            ("auto", L({"es": "Automático (GPU CUDA si disponible, si no CPU)", "en": "Auto (GPU CUDA if available, else CPU)", "pt": "Automático (GPU CUDA ou CPU)", "fr": "Automatique (GPU CUDA ou CPU)", "ru": "Авто (GPU CUDA или CPU)"})),
            ("cuda", L({"es": "GPU NVIDIA (CUDA · máxima velocidad)",           "en": "NVIDIA GPU (CUDA · fastest)",           "pt": "GPU NVIDIA (CUDA · mais rápido)", "fr": "GPU NVIDIA (CUDA · rapide)",   "ru": "GPU NVIDIA (CUDA · быстро)"})),
            ("cpu",  L({"es": "Solo CPU (ahorro de batería en laptop)",         "en": "CPU only (laptop battery saver)",       "pt": "Apenas CPU (economiza bateria)",  "fr": "CPU uniquement (économie)",    "ru": "Только CPU (экономия заряда)"})),
        ]
        dev_theme = 'window { width: 680px; } listview { columns: 1; lines: 6; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'
        while True:
            cfg = load_cfg()
            curr = cfg.get("device", "auto")
            options = [f"{ICON_CHECK if curr == code else '   '} {ICON_CHIP}{lbl}" for code, lbl in devices]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            idx = show_rofi(
                L({"es": "Dispositivo Whisper", "en": "Whisper Device", "pt": "Dispositivo Whisper", "fr": "Périphérique Whisper", "ru": "Устройство Whisper"}),
                options,
                theme_str=dev_theme,
            )
            if idx == -1 or idx == len(options) - 1:
                break
            if 0 <= idx < len(devices):
                cfg["device"] = devices[idx][0]
                save_cfg(cfg, apply_daemon=True)

    menu_theme = 'window { width: 680px; } listview { columns: 1; lines: 10; } element-text { font: "JetBrainsMono Nerd Font Mono 11"; }'
    while True:
        cfg = load_cfg()
        installed = os.path.exists(VENV_PYTHON)
        st = get_daemon_status() if installed else {"running": False}

        mode_names = {
            "hybrid": L({"es": f"Híbrido ({max(1, int(cfg.get('idle_timeout', 300)) // 60)}m)", "en": f"Hybrid ({max(1, int(cfg.get('idle_timeout', 300)) // 60)}m)", "pt": f"Híbrido ({max(1, int(cfg.get('idle_timeout', 300)) // 60)}m)", "fr": f"Hybride ({max(1, int(cfg.get('idle_timeout', 300)) // 60)}m)", "ru": f"Гибридный ({max(1, int(cfg.get('idle_timeout', 300)) // 60)}м)"}),
            "cold": L({"es": "Frío", "en": "Cold", "pt": "Frio", "fr": "Froid", "ru": "Холодный"}),
            "instant": L({"es": "Instantáneo", "en": "Instant", "pt": "Instantâneo", "fr": "Instantané", "ru": "Мгновенный"}),
        }
        lang_val = "Auto" if cfg.get("language", "auto") == "auto" else str(cfg.get("language", "auto")).upper()
        dev_names = {
            "auto": L({"es": "Auto", "en": "Auto", "pt": "Auto", "fr": "Auto", "ru": "Авто"}),
            "cuda": "GPU (CUDA)",
            "cpu": "CPU",
        }
        post_paste = cfg.get("post_action") == "copy_paste"

        options = []
        actions = []

        if not installed:
            options.append(
                f"{ICON_DOWNLOAD}" + L({
                    "es": "Instalar entorno Whisper (setup_whisper.sh)",
                    "en": "Install Whisper environment (setup_whisper.sh)",
                    "pt": "Instalar ambiente Whisper (setup_whisper.sh)",
                    "fr": "Installer l'environnement Whisper",
                    "ru": "Установить окружение Whisper",
                })
            )
            actions.append("install")

        options.append(
            f"{ICON_BRAIN}" + L({"es": "Modelo", "en": "Model", "pt": "Modelo", "fr": "Modèle", "ru": "Модель"})
            + f": <b>{cfg.get('model', 'large-v3-turbo')}</b>"
        )
        actions.append("model")

        options.append(
            f"{ICON_BOLT}" + L({"es": "Modo de carga", "en": "Loading Mode", "pt": "Modo de carga", "fr": "Mode de chargement", "ru": "Режим загрузки"})
            + f": <b>{mode_names.get(cfg.get('mode', 'hybrid'), 'Hybrid')}</b>"
        )
        actions.append("mode")

        options.append(
            f"{ICON_LANG}" + L({"es": "Idioma", "en": "Language", "pt": "Idioma", "fr": "Langue", "ru": "Язык"})
            + f": <b>{lang_val}</b>"
        )
        actions.append("lang")

        options.append(
            f"{ICON_CHIP}" + L({"es": "Dispositivo", "en": "Device", "pt": "Dispositivo", "fr": "Périphérique", "ru": "Устройство"})
            + f": <b>{dev_names.get(cfg.get('device', 'auto'), 'Auto')}</b>"
        )
        actions.append("device")

        post_lbl = L({
            "es": "Copiar y pegar automáticamente",
            "en": "Copy and auto-paste",
            "pt": "Copiar e colar automaticamente",
            "fr": "Copier et coller automatiquement",
            "ru": "Копировать и вставлять авто",
        }) if post_paste else L({
            "es": "Solo copiar al portapapeles",
            "en": "Copy to clipboard only",
            "pt": "Apenas copiar",
            "fr": "Copier uniquement",
            "ru": "Только копировать в буфер",
        })
        options.append(
            f"{ICON_PASTE if post_paste else ICON_COPY}"
            + L({"es": "Al terminar", "en": "On finish", "pt": "Ao terminar", "fr": "À la fin", "ru": "По завершении"})
            + f": <b>{post_lbl}</b>"
        )
        actions.append("post_action")

        if installed and st.get("running"):
            loaded_info = f"{st.get('model') or cfg.get('model')} · {(st.get('device') or '').upper()}".strip(" ·")
            options.append(
                f"{ICON_POWER}"
                + L({
                    "es": f"Descargar modelo de memoria ahora ({loaded_info})",
                    "en": f"Unload model from memory now ({loaded_info})",
                    "pt": f"Descarregar modelo da memória ({loaded_info})",
                    "fr": f"Décharger le modèle maintenant ({loaded_info})",
                    "ru": f"Выгрузить модель из памяти ({loaded_info})",
                })
            )
            actions.append("unload")

        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        actions.append("back")

        prompt = L({
            "es": "Dictado Whisper (Super+Shift+A)",
            "en": "Whisper Dictation (Super+Shift+A)",
            "pt": "Ditado Whisper (Super+Shift+A)",
            "fr": "Dictée Whisper (Super+Shift+A)",
            "ru": "Диктовка Whisper (Super+Shift+A)",
        })
        idx = show_rofi(prompt, options, markup=True, theme_str=menu_theme)
        if idx == -1 or idx >= len(actions):
            break

        act = actions[idx]
        if act == "back":
            break
        elif act == "install":
            if os.path.exists(SETUP_SCRIPT):
                subprocess.Popen(
                    ["kitty", "-e", "bash", "-c", f'"{SETUP_SCRIPT}"; echo ""; read -p "Enter..."'],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            break
        elif act == "model":
            model_submenu()
        elif act == "mode":
            mode_submenu()
        elif act == "lang":
            whisper_lang_submenu()
        elif act == "device":
            device_submenu()
        elif act == "post_action":
            cfg["post_action"] = "copy" if post_paste else "copy_paste"
            save_cfg(cfg, apply_daemon=False)
        elif act == "unload":
            subprocess.run([DICTATE_SCRIPT, "--daemon-stop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.Popen([
                "notify-send",
                L({"es": "Dictado Whisper", "en": "Whisper Dictation", "pt": "Ditado Whisper", "fr": "Dictée Whisper", "ru": "Диктовка Whisper"}),
                L({
                    "es": "Modelo descargado de memoria (RAM/GPU liberada)",
                    "en": "Model unloaded from memory (RAM/GPU freed)",
                    "pt": "Modelo descarregado da memória",
                    "fr": "Modèle déchargé de la mémoire",
                    "ru": "Модель выгружена из памяти",
                }),
                "-i", "audio-input-microphone",
            ])


def displays_menu():
    import json
    script = os.path.expanduser("~/.config/bspwm/scripts/monitor_manager.py")
    if not os.path.exists(script):
        subprocess.Popen([
            "notify-send",
            L({"es": "Pantallas", "en": "Displays", "pt": "Telas", "fr": "Écrans", "ru": "Экраны"}),
            "monitor_manager.py not found",
            "-i", "video-display",
        ])
        return

    def get_status():
        try:
            res = subprocess.run([script, "--status", "--json"], capture_output=True, text=True, timeout=6)
            if res.returncode == 0:
                return json.loads(res.stdout)
        except Exception:
            pass
        return {}

    def run_mgr(*mgr_args):
        subprocess.run([script, *mgr_args], capture_output=True, text=True, timeout=15)

    def mode_submenu(current_mode):
        modes = [
            ("extend", L({"es": "Extendido", "en": "Extended", "pt": "Estendido", "fr": "Étendu", "ru": "Расширенный"})),
            ("mirror", L({"es": "Espejo (Duplicar)", "en": "Mirror (Duplicate)", "pt": "Espelho (Duplicar)", "fr": "Miroir (Dupliquer)", "ru": "Зеркало (Дублировать)"})),
            ("external-only", L({"es": "Solo pantalla externa", "en": "External display only", "pt": "Apenas tela externa", "fr": "Écran externe uniquement", "ru": "Только внешний экран"})),
            ("internal-only", L({"es": "Solo pantalla interna", "en": "Internal display only", "pt": "Apenas tela interna", "fr": "Écran interne uniquement", "ru": "Только встроенный экран"})),
        ]
        options = [f"{ICON_CHECK if current_mode == k else '   '} {lbl}" for k, lbl in modes]
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        idx = show_rofi(L({"es": "Modo de Pantalla", "en": "Display Mode", "pt": "Modo de Tela", "fr": "Mode d'affichage", "ru": "Режим экрана"}), options)
        if 0 <= idx < len(modes):
            run_mgr("--set-mode", modes[idx][0])

    def position_submenu(current_pos):
        positions = [
            ("right", L({"es": "Derecha", "en": "Right", "pt": "Direita", "fr": "Droite", "ru": "Справа"})),
            ("left", L({"es": "Izquierda", "en": "Left", "pt": "Esquerda", "fr": "Gauche", "ru": "Слева"})),
            ("above", L({"es": "Arriba", "en": "Above", "pt": "Acima", "fr": "Au-dessus", "ru": "Сверху"})),
            ("below", L({"es": "Abajo", "en": "Below", "pt": "Abaixo", "fr": "En dessous", "ru": "Снизу"})),
        ]
        options = [f"{ICON_CHECK if current_pos == k else '   '} {lbl}" for k, lbl in positions]
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        idx = show_rofi(L({"es": "Posición Monitor Externo", "en": "External Monitor Position", "pt": "Posição do Monitor Externo", "fr": "Position de l'écran externe", "ru": "Положение внешнего монитора"}), options)
        if 0 <= idx < len(positions):
            run_mgr("--set-position", positions[idx][0])

    def scale_submenu(current_scale, current_src, is_reverse_prime):
        if is_reverse_prime:
            subprocess.Popen([
                "notify-send",
                L({"es": "Pantallas / HDMI", "en": "Displays / HDMI", "pt": "Telas / HDMI", "fr": "Écrans / HDMI", "ru": "Экраны / HDMI"}),
                L({
                    "es": "Este monitor usa NVIDIA Reverse PRIME en X11: solo admite escala nativa 1.0x (escalarlo recorta la imagen). Se usa Polybar compacta automáticamente.",
                    "en": "This display uses NVIDIA Reverse PRIME on X11: only native 1.0x scale is supported (scaling crops the image). Compact Polybar is used automatically.",
                    "pt": "Este monitor usa NVIDIA Reverse PRIME no X11: suporta apenas escala nativa 1.0x (escalar recorta a imagem). Polybar compacta é usada automaticamente.",
                    "fr": "Cet écran utilise NVIDIA Reverse PRIME sous X11 : seule l'échelle native 1.0x est prise en charge (le redimensionnement rogne l'image).",
                    "ru": "Этот монитор использует NVIDIA Reverse PRIME в X11: поддерживается только нативный масштаб 1.0x (масштабирование обрезает изображение).",
                }),
                "-i", "video-display",
            ])
            return
        scales = [
            ("1.0", L({"es": "1.0x (Nativa / recomendada)", "en": "1.0x (Native / recommended)", "pt": "1.0x (Nativa / recomendada)", "fr": "1.0x (Native / recommandée)", "ru": "1.0x (Нативный / рекомендуется)"})),
            ("1.15", "1.15x"),
            ("1.25", "1.25x"),
            ("1.4", "1.4x"),
            ("1.5", "1.5x"),
            ("auto", L({"es": "Automática (solo pantallas directas)", "en": "Auto (direct GPU outputs only)", "pt": "Automática (apenas saídas diretas)", "fr": "Automatique (sorties directes)", "ru": "Авто (только прямые выходы)"})),
        ]
        options = []
        for val, lbl in scales:
            is_cur = (val == "auto" and current_src == "auto") or (
                val != "auto" and abs(float(val) - float(current_scale)) < 0.02 and current_src != "auto"
            )
            options.append(f"{ICON_CHECK if is_cur else '   '} {lbl}")
        options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
        idx = show_rofi(L({"es": "Escala Monitor Externo", "en": "External Monitor Scale", "pt": "Escala do Monitor Externo", "fr": "Échelle écran externe", "ru": "Масштаб внешнего монитора"}), options)
        if 0 <= idx < len(scales):
            run_mgr("--set-scale", scales[idx][0])

    def rename_desktop_submenu(ext_mons):
        if not ext_mons:
            subprocess.Popen([
                "notify-send",
                L({"es": "Pantallas / HDMI", "en": "Displays / HDMI", "pt": "Telas / HDMI", "fr": "Écrans / HDMI", "ru": "Экраны / HDMI"}),
                L({
                    "es": "No hay ningún monitor externo conectado.",
                    "en": "No external monitor is connected.",
                    "pt": "Nenhum monitor externo conectado.",
                    "fr": "Aucun écran externe connecté.",
                    "ru": "Внешний монитор не подключён.",
                }),
                "-i", "video-display",
            ])
            return

        target = ext_mons[0]
        if len(ext_mons) > 1:
            mon_opts = [f"{ICON_SCREEN} {m.get('label')}  [{m.get('desktop_name') or 'Desktop'}]" for m in ext_mons]
            mon_opts.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            sel = show_rofi(
                L({"es": "Elegir monitor a renombrar", "en": "Select monitor to rename", "pt": "Escolher monitor", "fr": "Choisir l'écran", "ru": "Выберите монитор"}),
                mon_opts,
            )
            if sel < 0 or sel >= len(ext_mons):
                return
            target = ext_mons[sel]

        cur_name = target.get("desktop_name") or "Desktop"
        reset_lbl = "↺ " + L({"es": "Restaurar nombre predeterminado", "en": "Restore default name", "pt": "Restaurar nome padrão", "fr": "Rétablir le nom par défaut", "ru": "Сбросить имя по умолчанию"})
        prompt = L({
            "es": f"Nuevo nombre ({target.get('name')}, actual: {cur_name})",
            "en": f"New name ({target.get('name')}, current: {cur_name})",
            "pt": f"Novo nome ({target.get('name')}, atual: {cur_name})",
            "fr": f"Nouveau nom ({target.get('name')}, actuel : {cur_name})",
            "ru": f"Новое имя ({target.get('name')}, текущее: {cur_name})",
        })
        res = subprocess.run(
            ["rofi", "-dmenu", "-theme-str", THEME_STR, "-p", prompt],
            input=reset_lbl + "\n",
            text=True,
            capture_output=True,
        )
        if res.returncode != 0:
            return
        typed = res.stdout.strip()
        if not typed:
            return
        new_val = "default" if typed == reset_lbl else typed
        run_mgr("--set-desktop-name", new_val, "--monitor", target.get("id_key") or target.get("name"))

    while True:
        st = get_status()
        cfg = st.get("config", {})
        cur_mode = cfg.get("mode", "extend")
        cur_pos = cfg.get("position", "right")
        ext_polybar = bool(cfg.get("external_polybar", True))
        monitors = st.get("monitors", [])
        ext_mons = [m for m in monitors if not m.get("is_primary")]
        ext_scale = ext_mons[0].get("configured_scale", 1.0) if ext_mons else 1.0
        ext_src = ext_mons[0].get("scale_source", "native") if ext_mons else "native"
        ext_rp = bool(ext_mons[0].get("reverse_prime", False)) if ext_mons else False
        ext_summary = ext_mons[0].get("label", "") if ext_mons else L({"es": "Sin monitor externo", "en": "No external display", "pt": "Sem monitor externo", "fr": "Aucun écran externe", "ru": "Нет внешнего монитора"})
        ext_desk_disp = (
            ", ".join(m.get("desktop_name") or "Desktop" for m in ext_mons)
            if ext_mons
            else L({"es": "Sin monitor externo", "en": "No external display", "pt": "Sem monitor externo", "fr": "Aucun écran externe", "ru": "Нет внешнего монитора"})
        )

        mode_names = {
            "extend": L({"es": "Extendido", "en": "Extended", "pt": "Estendido", "fr": "Étendu", "ru": "Расширенный"}),
            "mirror": L({"es": "Espejo", "en": "Mirror", "pt": "Espelho", "fr": "Miroir", "ru": "Зеркало"}),
            "external-only": L({"es": "Solo externa", "en": "External only", "pt": "Apenas externa", "fr": "Externe seul", "ru": "Только внешний"}),
            "internal-only": L({"es": "Solo interna", "en": "Internal only", "pt": "Apenas interna", "fr": "Interne seul", "ru": "Только внутренний"}),
        }
        pos_names = {
            "right": L({"es": "Derecha", "en": "Right", "pt": "Direita", "fr": "Droite", "ru": "Справа"}),
            "left": L({"es": "Izquierda", "en": "Left", "pt": "Esquerda", "fr": "Gauche", "ru": "Слева"}),
            "above": L({"es": "Arriba", "en": "Above", "pt": "Acima", "fr": "Au-dessus", "ru": "Сверху"}),
            "below": L({"es": "Abajo", "en": "Below", "pt": "Abaixo", "fr": "En dessous", "ru": "Снизу"}),
        }

        poly_state = (
            L({"es": "ACTIVADA", "en": "ON", "pt": "ATIVADA", "fr": "ACTIVÉE", "ru": "ВКЛ"})
            if ext_polybar
            else L({"es": "DESACTIVADA", "en": "OFF", "pt": "DESATIVADA", "fr": "DÉSACTIVÉE", "ru": "ВЫКЛ"})
        )
        if ext_rp:
            scale_disp = L({"es": "1.0x (Nativa — Reverse PRIME)", "en": "1.0x (Native — Reverse PRIME)", "pt": "1.0x (Nativa — Reverse PRIME)", "fr": "1.0x (Native — Reverse PRIME)", "ru": "1.0x (Нативный — Reverse PRIME)"})
        elif ext_mons:
            scale_disp = f"{ext_scale:g}x ({ext_src})"
        else:
            scale_disp = "1.0x"

        options = [
            f"{ICON_SCREEN} " + L({"es": "Modo", "en": "Mode", "pt": "Modo", "fr": "Mode", "ru": "Режим"}) + f": {mode_names.get(cur_mode, cur_mode)}",
            f"{ICON_COMPASS} " + L({"es": "Posición", "en": "Position", "pt": "Posição", "fr": "Position", "ru": "Положение"}) + f": {pos_names.get(cur_pos, cur_pos)}",
            f"{ICON_POLYBAR} " + L({"es": "Polybar en monitor externo", "en": "Polybar on external monitor", "pt": "Polybar no monitor externo", "fr": "Polybar sur écran externe", "ru": "Polybar на внешнем мониторе"}) + f": {poly_state}",
            f"󰏫  " + L({"es": "Nombre de escritorio externo", "en": "External desktop name", "pt": "Nome do desktop externo", "fr": "Nom du bureau externe", "ru": "Имя внешнего стола"}) + f": {ext_desk_disp}",
            f"{ICON_BOLT} " + L({"es": "Escala externa", "en": "External scale", "pt": "Escala externa", "fr": "Échelle externe", "ru": "Внешний масштаб"}) + f": {scale_disp}",
            f"󰑓  " + L({"es": "Detectar / Reaplicar ahora", "en": "Detect / Reapply now", "pt": "Detectar / Reaplicar agora", "fr": "Détecter / Réappliquer", "ru": "Обнаружить / Применить"}) + f" ({ext_summary})",
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}),
        ]

        idx = show_rofi(L({"es": "Pantallas / HDMI", "en": "Displays / HDMI", "pt": "Telas / HDMI", "fr": "Écrans / HDMI", "ru": "Экраны / HDMI"}), options)
        if idx == -1 or idx == len(options) - 1:
            break
        if idx == 0:
            mode_submenu(cur_mode)
        elif idx == 1:
            position_submenu(cur_pos)
        elif idx == 2:
            run_mgr("--set-external-polybar", "toggle")
        elif idx == 3:
            rename_desktop_submenu(ext_mons)
        elif idx == 4:
            scale_submenu(ext_scale, ext_src, ext_rp)
        elif idx == 5:
            run_mgr("--apply", "--force")


def open_mouse_speed():
    script = os.path.expanduser("~/.config/bspwm/scripts/mouse_speed.py")
    if os.path.exists(script):
        subprocess.Popen(
            [script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        subprocess.Popen([
            "notify-send",
            "Mouse Speed",
            L({
                "es": "No se encontró mouse_speed.py",
                "en": "mouse_speed.py not found",
                "pt": "mouse_speed.py não encontrado",
                "fr": "mouse_speed.py introuvable",
                "ru": "mouse_speed.py не найден",
            }),
            "-i", "input-mouse",
        ])


def main_menu():
    while True:
        lang_text = L({"es": "Idioma", "en": "Language", "pt": "Idioma", "fr": "Langue", "ru": "Язык"})
        tz_text = L({"es": "Zona Horaria", "en": "Timezone", "pt": "Fuso Horário", "fr": "Fuseau horaire", "ru": "Часовой пояс"})
        kb_text = L({"es": "Teclado", "en": "Keyboard", "pt": "Teclado", "fr": "Clavier", "ru": "Клавиатура"})
        env_text = L({"es": "Entorno", "en": "Desktop", "pt": "Ambiente", "fr": "Environnement", "ru": "Окружение"})
        cursor_text = L({"es": "Cursor", "en": "Cursor", "pt": "Cursor", "fr": "Curseur", "ru": "Курсор"})
        mouse_text = L({"es": "Mouse / Velocidad", "en": "Mouse / Speed", "pt": "Mouse / Velocidade", "fr": "Souris / Vitesse", "ru": "Мышь / Скорость"})
        displays_text = L({"es": "Pantallas / HDMI", "en": "Displays / HDMI", "pt": "Telas / HDMI", "fr": "Écrans / HDMI", "ru": "Экраны / HDMI"})
        wallpaper_text = L({"es": "Fondo", "en": "Wallpaper", "pt": "Papel de Parede", "fr": "Fond d'écran", "ru": "Обои"})
        lock_text = L({"es": "Pantalla de Bloqueo", "en": "Lock Screen", "pt": "Tela de Bloqueio", "fr": "Écran de verrouillage", "ru": "Экран блокировки"})
        whisper_text = L({"es": "Dictado (Whisper)", "en": "Dictation (Whisper)", "pt": "Ditado (Whisper)", "fr": "Dictée (Whisper)", "ru": "Диктовка (Whisper)"})
        config_text = L({"es": "Configuración", "en": "Configuration", "pt": "Configuração", "fr": "Configuration", "ru": "Настройка"})
        
        options = [
            f"{ICON_LANG} {lang_text}",
            f"{ICON_TIME} {tz_text}",
            f"{ICON_KB} {kb_text}",
            f"󰕮 {env_text}",
            f"{ICON_CURSOR} {cursor_text}",
            f"{ICON_MOUSE} {mouse_text}",
            f"{ICON_SCREEN} {displays_text}",
            f"{ICON_WALLPAPER} {wallpaper_text}",
            f"{ICON_LOCK} {lock_text}",
            f"{ICON_WHISPER} {whisper_text}"
        ]
        
        idx = show_rofi(config_text, options)
        
        if idx == -1:
            break
            
        if idx == 0:
            language_menu()
        elif idx == 1:
            timezone_menu()
        elif idx == 2:
            keyboard_menu()
        elif idx == 3:
            desktop_menu()
        elif idx == 4:
            cursor_submenu()
        elif idx == 5:
            open_mouse_speed()
            break
        elif idx == 6:
            displays_menu()
        elif idx == 7:
            wallpaper_menu()
        elif idx == 8:
            lockscreen_menu()
        elif idx == 9:
            whisper_menu()
        else:
            break

def camera_submenu(enabled, all_modules):
    import json
    CONFIG_FILE = os.path.expanduser("~/.config/polybar/camera.json")
    
    def load_config():
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r") as f:
                    return json.load(f)
            except:
                pass
        return {"color": "#00FF00", "blink": True, "speed": "medium"}

    def save_config(config):
        os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f)

    def camera_color_submenu(config):
        colors = [
            ("#00FF00", L({"es": "Verde (Batería)", "en": "Green (Battery)", "pt": "Verde (Bateria)", "fr": "Vert (Batterie)", "ru": "Зеленый (Батарея)"})),
            ("#FF0000", L({"es": "Rojo Oscuro", "en": "Dark Red", "pt": "Vermelho Escuro", "fr": "Rouge Foncé", "ru": "Темно-красный"})),
            ("#00BCD4", L({"es": "Cian", "en": "Cyan", "pt": "Ciano", "fr": "Cyan", "ru": "Голубой"})),
            ("#FFFFFF", L({"es": "Blanco", "en": "White", "pt": "Branco", "fr": "Blanc", "ru": "Белый"})),
            ("#00FFB3", L({"es": "Turquesa", "en": "Teal", "pt": "Turquesa", "fr": "Sarcelle", "ru": "Бирюзовый"}))
        ]
        while True:
            current_color = config.get("color", "#00FF00")
            options = [f"{ICON_CHECK if current_color == hex_val else '   '} {name}" for hex_val, name in colors]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            
            idx = show_rofi(L({"es": "Color", "en": "Color", "pt": "Cor", "fr": "Couleur", "ru": "Цвет"}), options)
            if idx == -1 or idx == len(options) - 1:
                break
            if 0 <= idx < len(colors):
                config["color"] = colors[idx][0]
                save_config(config)

    def camera_speed_submenu(config):
        speeds = [
            ("fast", L({"es": "Rápida (0.3s)", "en": "Fast (0.3s)", "pt": "Rápida (0.3s)", "fr": "Rapide (0.3s)", "ru": "Быстро (0.3s)"})),
            ("medium", L({"es": "Media (0.6s)", "en": "Medium (0.6s)", "pt": "Média (0.6s)", "fr": "Moyenne (0.6s)", "ru": "Средняя (0.6s)"})),
            ("slow", L({"es": "Lenta (1.2s)", "en": "Slow (1.2s)", "pt": "Lenta (1.2s)", "fr": "Lente (1.2s)", "ru": "Медленно (1.2s)"}))
        ]
        while True:
            current_speed = config.get("speed", "medium")
            options = [f"{ICON_CHECK if current_speed == s_val else '   '} {name}" for s_val, name in speeds]
            options.append(f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"}))
            
            idx = show_rofi(L({"es": "Velocidad", "en": "Speed", "pt": "Velocidade", "fr": "Vitesse", "ru": "Скорость"}), options)
            if idx == -1 or idx == len(options) - 1:
                break
            if 0 <= idx < len(speeds):
                config["speed"] = speeds[idx][0]
                save_config(config)

    while True:
        config = load_config()
        is_module_enabled = "camera" in enabled
        is_blinking = config.get("blink", True)
        
        toggle_lbl = f"{ICON_CHECK if is_module_enabled else '   '} " + (L({"es": "Módulo: ACTIVADO", "en": "Module: ENABLED", "pt": "Módulo: ATIVADO", "fr": "Module: ACTIVÉ", "ru": "Модуль: ВКЛЮЧЕН"}) if is_module_enabled else L({"es": "Módulo: DESACTIVADO", "en": "Module: DISABLED", "pt": "Módulo: DESATIVADO", "fr": "Module: DÉSACTIVÉ", "ru": "Модуль: ОТКЛЮЧЕН"}))
        color_lbl = f"  " + L({"es": "Cambiar Color...", "en": "Change Color...", "pt": "Alterar Cor...", "fr": "Changer Couleur...", "ru": "Изменить цвет..."})
        blink_lbl = f"{ICON_CHECK if is_blinking else '   '} " + (L({"es": "Parpadeo: ACTIVADO", "en": "Blink: ON", "pt": "Piscar: LIGADO", "fr": "Clignotement: ACTIVÉ", "ru": "Мерцание: ВКЛЮЧЕНО"}) if is_blinking else L({"es": "Parpadeo: DESACTIVADO", "en": "Blink: OFF", "pt": "Piscar: DESLIGADO", "fr": "Clignotement: DÉSACTIVÉ", "ru": "Мерцание: ВЫКЛЮЧЕНО"}))
        speed_lbl = f"󰥔  " + L({"es": "Velocidad...", "en": "Speed...", "pt": "Velocidade...", "fr": "Vitesse...", "ru": "Скорость..."})
        
        options = [
            toggle_lbl,
            color_lbl,
            blink_lbl,
            speed_lbl,
            f"{ICON_BACK} " + L({"es": "Volver", "en": "Back", "pt": "Voltar", "fr": "Retour", "ru": "Назад"})
        ]
        
        idx = show_rofi(L({"es": "Configuración Cámara", "en": "Camera Config", "pt": "Config. Câmera", "fr": "Config. Caméra", "ru": "Настройки Камеры"}), options)
        
        if idx == -1 or idx == len(options) - 1:
            break
            
        if idx == 0:
            if "camera" in enabled:
                enabled.remove("camera")
            else:
                enabled.append("camera")
            ordered_enabled = [mod for mod in all_modules if mod in enabled]
            set_enabled_polybar_modules(ordered_enabled)
        elif idx == 1:
            camera_color_submenu(config)
        elif idx == 2:
            config["blink"] = not is_blinking
            save_config(config)
        elif idx == 3:
            camera_speed_submenu(config)

def main():
    if len(sys.argv) > 1:
        enabled = get_enabled_polybar_modules()
        all_modules = ["date", "temperature", "cpu", "memory", "nvidia", "npu", "pulseaudio", "mic", "brightness", "wlan", "bluetooth", "battery", "camera", "powermenu"]
        if sys.argv[1] == "date":
            date_submenu(enabled, all_modules)
        elif sys.argv[1] == "timezone":
            timezone_menu()
        elif sys.argv[1] == "temperature":
            temperature_submenu(enabled, all_modules)
        elif sys.argv[1] == "pulseaudio":
            display_submenu("pulseaudio", enabled, all_modules, L({"es": "Volumen", "en": "Volume", "pt": "Volume", "fr": "Volume", "ru": "Громкость"}), "~/.config/polybar/volume.json")
        elif sys.argv[1] == "mic":
            display_submenu("mic", enabled, all_modules, L({"es": "Micrófono", "en": "Microphone", "pt": "Microfone", "fr": "Microphone", "ru": "Микрофон"}), "~/.config/polybar/mic.json")
        elif sys.argv[1] == "brightness":
            display_submenu("brightness", enabled, all_modules, L({"es": "Brillo", "en": "Brightness", "pt": "Brilho", "fr": "Luminosité", "ru": "Яркость"}), "~/.config/polybar/brightness.json")
        elif sys.argv[1] == "camera":
            camera_submenu(enabled, all_modules)
        elif sys.argv[1] == "lockscreen":
            lockscreen_menu()
        elif sys.argv[1] == "whisper":
            whisper_menu()
        elif sys.argv[1] == "mouse":
            open_mouse_speed()
        elif sys.argv[1] in ("displays", "monitors"):
            displays_menu()
        return
    main_menu()

if __name__ == "__main__":
    main()
