import asyncio
import contextlib
import logging
import os
import signal

import uvicorn

from . import main, public

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# pyvips reicht jede Info von libvips als INFO weiter – rund ein Dutzend Zeilen je Vorschaubild. Das
# verdrängte Fehlermeldungen aus dem Log; Warnungen und Fehler von libvips kommen weiterhin durch.
logging.getLogger("pyvips").setLevel(logging.WARNING)
log = logging.getLogger("fotoarchiv")


class _Server(uvicorn.Server):
    """uvicorn ohne eigene Signalbehandlung: Es würde das Signal nach dem Herunterfahren mit dem
    Standard-Handler erneut auslösen, der Prozess endete dann mit Code 143 statt 0 (Supervisor-Meldung
    „did not handle SIGTERM“). Das Beenden steuert serve() selbst."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


async def serve():
    app = main.create_app()
    ctx = app.state.ctx
    main_port = int(os.environ.get("FOTOARCHIV_PORT", "8300"))
    # proxy_headers aus: die Adresse des Gegenübers soll echt sein; Weiterleitungs-Header wertet
    # der Internetzugang selbst aus – und nur von vertrauenswürdigen Proxys
    # timeout_graceful_shutdown: offene (z. B. Stream-)Verbindungen blockieren das Beenden höchstens 5 s
    servers = [_Server(uvicorn.Config(app, host="0.0.0.0", port=main_port, log_level="warning",
                                      access_log=False, proxy_headers=False, timeout_graceful_shutdown=5))]
    if ctx.settings.public_enabled:
        public_app = public.create_public_app(ctx, main.STATIC_DIR)
        servers.append(_Server(uvicorn.Config(public_app, host="0.0.0.0", port=ctx.settings.public_port,
                                              log_level="warning", access_log=False, proxy_headers=False,
                                              lifespan="off", timeout_graceful_shutdown=5)))
        log.info("Internetzugang aktiv auf Port %d – nur über einen Reverse Proxy mit TLS veröffentlichen",
                 ctx.settings.public_port)

    def stop(signame: str):
        log.info("%s empfangen – fahre herunter", signame)
        for server in servers:
            server.should_exit = True

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop, sig.name)
    await asyncio.gather(*(server.serve() for server in servers))
    # Der Lebenszyklus (main.py) hat Hintergrunddienste beendet und die Datenbank geschlossen
    log.info("Fotoarchiv sauber beendet")


asyncio.run(serve())
