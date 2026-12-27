"""Keep a page's server-side session while its browser window is only *silent*.

A form being filled in lives in the page's NiceGUI session on the server. NiceGUI drops
that session 3 s after the connection breaks; when the page comes back it is unknown and
is told to reload, which loses the form. With unsaved edits the reload first raises the
browser's "leave page?" dialog, and an open dialog freezes the page: it cannot answer the
server, so close-to-quit (auto_shutdown.py) took the window for closed and stopped the
server underneath it (seen 2026-12-24).

So silence and closing are told apart:

- **Silent** (dialog open, frozen tab, laptop asleep): the session is kept, in effect for as long
  as the server runs (``RECONNECT_SECONDS``), and the page resumes it with the form intact. No
  shorter time works: on Windows asyncio's clock goes on during sleep, so any timeout is over
  the moment the computer wakes, before the page is back. This is set on the
  page (``ui.page(reconnect_timeout=…)``), not in ``ui.run``, because NiceGUI derives its
  ping interval from the global value (nicegui.py ``_startup``) and a lost connection
  would then go unnoticed for minutes.
- **Closed**: the page says so itself. ``pagehide`` fires only once the page is really
  left (after the "leave page?" dialog is confirmed), and sends a beacon here.

NiceGUI 2.24.2 also deletes every disconnected session older than 60 s in a 10 s timer,
whatever the reconnect timeout is (client.py ``prune_instances``). ``install`` replaces
that with a version that spares sessions still inside their reconnect window.

A server that answers late (a computer waking from hibernation) is waited for as well: NiceGUI's page
reloads when a connection attempt times out, and the form was gone (server frozen for 45 s, 2026-12-27).
Only a page that never was connected still does.

**Input made while disconnected must not get lost**, or the field shows one text and Save stores
another. The socket sends what it queued as soon
as it reconnects, *before* the page's handshake, and the server drops events from a page
without one (nicegui.py ``_on_event``): the field showed the new text, the server kept the
old and would have saved it. And a page notices only after 6 s that the server is silent: what was
typed until then went into a connection already lost (server frozen for 10 s, 2026-12-27). So the
page script numbers every event at the one call they all go through, ``window.socket.emit``
(NiceGUI's own, the coordinate paste hook, the map pin), and keeps it until the server has
confirmed it (``_receive``). What is open is sent again after the handshake **in the order it was
made** (separate retry loops let a Save overtake the coordinates pasted just before it), and the
number keeps the server from doing anything twice.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable

from nicegui import Client, background_tasks, core, ui

_log = logging.getLogger(__name__)

RECONNECT_SECONDS = 365 * 86400.0      # how long a silent page may come back to its form
_CLOSED_GRACE_SECONDS = 5.0  # let the socket of a closed page finish disconnecting

_MAX_BYTES = 16_000_000      # uvicorn takes 16 MiB; engineio only 1 MB unless told, less than some borders
_MAX_TEXT = 14_000_000       # in one field, less than a whole message

_CLOSED_ROUTE = "/_window_closed"
_HEAD = f"""<script>
window.addEventListener('pagehide', function(){{
  if (window.clientId) navigator.sendBeacon('{_CLOSED_ROUTE}/' + window.clientId);
}});
// A message over the server's limit breaks the connection, and again when it is sent again. Refused
// before it is in the field, or the field would show one text and the server have another.
function tooLong(text, limit){{ return text.length > limit / 4 && new Blob([text]).size > limit; }}
function tellTooLong(what, timeout){{
  Quasar.Notify.create({{type: 'negative', position: 'bottom', timeout: timeout, closeBtn: 'Close', message:
    what + ': the text is too long ({_MAX_TEXT // 1_000_000} MB at most).'}});
}}
document.addEventListener('paste', function(e){{
  var text = e.clipboardData && e.clipboardData.getData('text'), f = e.target, old = (f && f.value) || '';
  if (!text) return;
  text = old.slice(0, f.selectionStart || 0) + text + old.slice(f.selectionEnd || 0);
  if (text.length < {_MAX_TEXT // 12} || !tooLong(JSON.stringify(JSON.stringify(text)), {_MAX_TEXT})) return;     // as it is sent
  e.preventDefault(); e.stopImmediatePropagation();
  tellTooLong('Not pasted', 8000);
}}, true);
(function sendInputUntilConfirmed(){{
  var s = window.socket;
  if (!s) {{ setTimeout(sendInputUntilConfirmed, 20); return; }}
  var send = s.emit.bind(s), away = !s.connected, open = [], count = 0;   // open: not confirmed yet, in order
  function sendEvent(d){{
    send('event', d, function(ok){{ if (ok) open = open.filter(function(o){{ return o !== d; }}); }});
  }}
  s.on('disconnect', function(){{
    away = true;
    if (window.did_handshake) s.off('connect_error');     // NiceGUI's: it reloads after 20 s without an answer
  }});
  s.emit = function(name, data, ack){{
    if (name === 'event') {{
      if (tooLong(JSON.stringify(data), {_MAX_BYTES - 500_000})) {{   // dropped into the field, or a label with a picture
        tellTooLong('Not taken, enter it again before you save', 0);        // stays: the field shows what is not there
        return s;
      }}
      var d = Object.assign({{}}, data, {{n: ++count}});
      open.push(d);
      if (!away) sendEvent(d);
      return s;
    }}
    if (name === 'handshake' && ack) {{
      return send(name, data, function(ok){{
        ack(ok);
        if (!ok) return;            // unknown session: the page reloads
        away = false;
        open.slice().forEach(sendEvent);
      }});
    }}
    return send.apply(null, arguments);
  }};
}})();
</script>"""

_closed_handlers: list[Callable[[str], None]] = []


def on_window_closed(handler: Callable[[str], None]) -> Callable[[str], None]:
    """Call *handler* with the client id when a page reports that it was really left.

    It is called again once the page's session is dropped, so it must tolerate repeats.
    """
    _closed_handlers.append(handler)
    return handler


def _prune_instances(cls, *, client_age_threshold: float = 60.0) -> None:
    """NiceGUI's prune, minus sessions still waiting for their page to reconnect.

    A disconnected session has a pending entry in ``_delete_tasks`` until its reconnect
    timeout runs out, and that task deletes it. What is left to prune here are pages that
    were built but never connected.
    """
    limit = time.time() - client_age_threshold
    for client in list(cls.instances.values()):
        if (not client.shared and not client.has_socket_connection
                and not client._delete_tasks and client.created <= limit):
            client.delete()


async def _drop_closed(client_id: str) -> None:
    """Free a closed page's session now instead of after RECONNECT_SECONDS."""
    client = Client.instances.get(client_id)
    before = set(client._socket_to_document_id) if client else set()     # may take long to end, page or not
    await asyncio.sleep(_CLOSED_GRACE_SECONDS)
    client = Client.instances.get(client_id)
    if client is None or set(client._socket_to_document_id) - before:   # gone, or the page came back
        return
    for document_id in list(client._delete_tasks):
        client._cancel_delete_task(document_id)
    client.delete()
    # A handshake still under way when the page closed can arrive after its report and count
    # the page as open again. NiceGUI's own disconnect handlers will not correct that (their
    # task was just cancelled), so report the close once more: without this, close-to-quit
    # would wait for the vanished page for good.
    for handler in _closed_handlers:
        handler(client_id)


_nicegui_disconnect = Client.handle_disconnect


def _handle_disconnect(self, socket_id: str) -> None:
    """The end of a lost connection can come after its page is back on a new one (45 keys typed while the
    server hung, 2026-12-27). NiceGUI then takes the page for gone and hears nothing more from it."""
    tab_id = self.tab_id
    _nicegui_disconnect(self, socket_id)
    if self._socket_to_document_id:
        self.tab_id = tab_id


def _receive(sid: str, msg: dict) -> bool:
    """NiceGUI's event handler, once per numbered event. The answer confirms it to the page; False:
    not taken, send it again after the handshake."""
    from nicegui.nicegui import _on_event
    client = Client.instances.get(msg["client_id"])
    if client is None or not client.has_socket_connection:
        return False
    number = msg.pop("n", None)
    if number is not None:
        if number <= getattr(client, "_last_event", 0):
            return True                         # done before; only the confirmation was lost
        client._last_event = number
    _on_event(sid, msg)
    return True


def install(app) -> None:
    """Wire this onto the NiceGUI *app*. Call before ``ui.run()``."""
    core.sio.on("event", _receive)
    core.sio.eio.max_http_buffer_size = _MAX_BYTES
    Client.handle_disconnect = _handle_disconnect
    Client.prune_instances = classmethod(_prune_instances)
    ui.add_head_html(_HEAD, shared=True)

    @app.post(_CLOSED_ROUTE + "/{client_id}", status_code=204)
    async def _window_closed(client_id: str) -> None:
        if client_id not in Client.instances:
            return
        for handler in _closed_handlers:
            handler(client_id)
        background_tasks.create(_drop_closed(client_id), name=f"drop closed {client_id}")
