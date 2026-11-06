"""
User-facing text of the e-ink screen, the web page and the battery summary,
per LOCALE in .env: "en" (default) or "es". Short strings on purpose - the
e-ink has 250x122 pixels. To add a language, copy the "en" block.
"""

import satellite_config as cfg

STRINGS = {
    "en": {
        # e-ink
        "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],  # datetime.weekday() order
        "months": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        # wificanary detection motors (the raw names don't fit)
        "motors": {
            "evil_twin": "evil twin",
            "absent_baseline_clone": "clone",
            "duplicate_ssid_diff_vendor": "dup. SSID",
            "security_downgrade": "downgrade",
            "pwnagotchi_nearby": "pwnagotchi",
            "pineapple_oui": "pineapple",
        },
        "no_data": "no data",
        "down": "down",
        "weather": "Weather",
        "max": "max",
        "min": "min",
        "off": "off",
        # web page
        "lang": "en",
        "title": "Satellite",
        "screen_alt": "e-ink screen",
        "loading": "loading…",
        "refresh": "Refresh",
        "reboot": "Reboot",
        "shutdown": "Power off",
        "confirm_reboot": "Reboot the satellite?",
        "confirm_shutdown": "Power off the satellite? Turning it back on takes the UPS switch.",
        "screen_age": "screen from {time} ({mins} min ago)",
        "no_image": "no image yet (it comes with the next cron run)",
        "offline": "no connection to the satellite",
        "no_reply": "no reply (already powering off?)",
        "refreshing": "refreshing the screen…",
        "rebooting": "rebooting…",
        "shutting_down": "powering off…",
        "not_found": "not found",
        "bad_origin": "origin not allowed",
        "busy": "an action is already running",
        "update_available": "{latest} available",
        "update": "Update NetAlertX",
        "confirm_update": "Update NetAlertX to the new release? It stops for a few minutes; if it "
                          "doesn't start on the new one, it goes back. Keep the hub on the same "
                          "release or newer.",
        "updating": "updating NetAlertX… (several minutes on a Zero W)",
        "update_ok": "NetAlertX updated",
        "update_failed": "the update failed; NetAlertX stays on the previous release "
                         "(see ~/satellite-web.log)",
        "no_update": "no newer release to install",
        # battery summary (ups/log_battery.py)
        "bat_start": "On battery since {when} ({percent}%, {volts} V)",
        "bat_last": "Last reading       {when} ({percent}%, {volts} V)",
        "bat_time": "Time on battery: {duration}  ({reads} readings, mean CPU load {load:.2f})",
        "bat_drain": "Drain: {drop:.1f} points -> {rate:.1f} %/h",
        "bat_runtime": "Projected runtime 100%->0%: {duration}",
        "bat_left": "Estimated time left: {duration}",
        "bat_no_drain": "No measurable drain yet (the gauge's % takes a while to settle).",
        "bat_note": "If the Pi powered off on battery, 'Last reading' is the end of the measurement.",
    },
    "es": {
        "days": ["lun", "mar", "mie", "jue", "vie", "sab", "dom"],
        "months": ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"],
        "motors": {
            "evil_twin": "gemelo",
            "absent_baseline_clone": "clon s/base",
            "duplicate_ssid_diff_vendor": "SSID dup.",
            "security_downgrade": "downgrade",
            "pwnagotchi_nearby": "pwnagotchi",
            "pineapple_oui": "pineapple",
        },
        "no_data": "sin datos",
        "down": "caído",
        "weather": "Clima",
        "max": "máx",
        "min": "mín",
        "off": "apagado",
        "lang": "es",
        "title": "Satélite",
        "screen_alt": "pantalla e-ink",
        "loading": "cargando…",
        "refresh": "Actualizar",
        "reboot": "Reiniciar",
        "shutdown": "Apagar",
        "confirm_reboot": "¿Reiniciar el satélite?",
        "confirm_shutdown": "¿Apagar el satélite? Para volver a prenderlo hay que usar el switch del UPS.",
        "screen_age": "pantalla de las {time} (hace {mins} min)",
        "no_image": "todavía no hay imagen (llega en la próxima corrida del cron)",
        "offline": "sin conexión con el satélite",
        "no_reply": "sin respuesta (¿ya se está apagando?)",
        "refreshing": "actualizando la pantalla…",
        "rebooting": "reiniciando…",
        "shutting_down": "apagando…",
        "not_found": "no existe",
        "bad_origin": "origen no permitido",
        "busy": "ya hay una orden en curso",
        "update_available": "{latest} disponible",
        "update": "Actualizar NetAlertX",
        "confirm_update": "¿Actualizar NetAlertX a la nueva versión? Se detiene unos minutos; si no "
                          "arranca con la nueva, vuelve a la anterior. Mantené el hub en la misma "
                          "versión o una más nueva.",
        "updating": "actualizando NetAlertX… (varios minutos en una Zero W)",
        "update_ok": "NetAlertX actualizado",
        "update_failed": "la actualización falló; NetAlertX sigue en la versión anterior "
                         "(ver ~/satellite-web.log)",
        "no_update": "no hay una versión más nueva para instalar",
        "bat_start": "Sesión a batería desde {when} ({percent}%, {volts} V)",
        "bat_last": "Última lectura          {when} ({percent}%, {volts} V)",
        "bat_time": "Tiempo a batería: {duration}  ({reads} lecturas, carga CPU media {load:.2f})",
        "bat_drain": "Descarga: {drop:.1f} puntos -> {rate:.1f} %/h",
        "bat_runtime": "Autonomía proyectada 100%->0%: {duration}",
        "bat_left": "Tiempo restante estimado: {duration}",
        "bat_no_drain": "Aún sin descarga medible (el % del medidor tarda en estabilizarse).",
        "bat_note": "Si la Pi se apagó por batería, la 'Última lectura' es el final de la medición.",
    },
}

LOCALE = cfg.get("LOCALE", "en").lower()
T = STRINGS.get(LOCALE, STRINGS["en"])
