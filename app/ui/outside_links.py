"""In the app window, links open in the user's default browser.

An app window belongs to a Chromium-class browser, and that one would open them itself, although
the user may work with another. So the page hands the address to the server, which asks the system.
In a tab nothing changes: there the link opens beside it."""
from __future__ import annotations

import asyncio
import logging
import webbrowser

from fastapi import HTTPException, Request

_log = logging.getLogger(__name__)
ROUTE = "/open-in-browser"

# display-mode: standalone is what an --app window says, a tab says "browser" (measured 2026-12-27,
# Chromium). Full screen (F11) both say "fullscreen", so a window remembers that it was one. NiceGUI's ui.navigate.to(new_tab=True) calls window.open. If it fails, the old way.
HEAD_HTML = """<script>(function(){
  if (window._tpOutside) return;
  window._tpOutside = true;
  var alone = matchMedia('(display-mode: standalone)');
  function note(){ if (alone.matches) sessionStorage.setItem('tp-app-window', '1'); }
  note();
  alone.addEventListener('change', note);
  function isWindow(){
    return alone.matches || (matchMedia('(display-mode: fullscreen)').matches &&
                             sessionStorage.getItem('tp-app-window') === '1');
  }
  var open = window.open.bind(window);
  function outside(address){
    if (!isWindow()) return false;
    try { var url = new URL(address, location.href); } catch (e) { return false; }
    if (!/^https?:$/.test(url.protocol)) return false;
    fetch('__ROUTE__', {method: 'POST', headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({url: url.href})})
      .then(function(r){ if (!r.ok) throw r.status; })
      .catch(function(){ open(url.href, '_blank'); });
    return true;
  }
  window.open = function(address, target){
    if (address && target !== '_self' && outside(address)) return null;
    return open.apply(null, arguments);
  };
  function clicked(e){
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a || a.hasAttribute('download') || e.button > 1) return;
    if (a.getAttribute('target') !== '_blank' && !e.button && !e.ctrlKey && !e.metaKey) return;
    if (outside(a.getAttribute('href'))) e.preventDefault();
  }
  window.addEventListener('click', clicked, true);
  window.addEventListener('auxclick', clicked, true);      // the middle button
})();</script>""".replace("__ROUTE__", ROUTE)


def install(app) -> None:
    @app.post(ROUTE, status_code=204, include_in_schema=False)
    async def open_in_browser(request: Request) -> None:
        # Only our own page may ask: any website could send something to this address.
        own = f"http://{request.headers.get('host')}"
        if request.url.hostname not in ("127.0.0.1", "localhost") or request.headers.get("origin") != own:
            raise HTTPException(403)
        url = (await request.json()).get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise HTTPException(400)
        try:
            opened = await asyncio.to_thread(webbrowser.open, url)
        except Exception:
            _log.warning("The default browser could not be opened", exc_info=True)
            opened = False
        if not opened:
            raise HTTPException(500)
