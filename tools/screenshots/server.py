"""The dashboard, with a script that tells the browser when the page is ready.

Firefox takes its screenshot at the load event. A hidden image that only loads
when the page has drawn its data holds that event back. Runs inside the image.
"""
import sys
import threading

sys.path.insert(0, '/app')
import dashboard as d
from flask import request

ready = {}


def event(name):
    return ready.setdefault(name, threading.Event())


@d.app.route('/__wait/<name>')
def wait(name):
    event(name).wait(25)
    return ''


@d.app.route('/__done/<name>', methods=['POST'])
def done(name):
    print('RESULT', name, request.get_data(as_text=True), flush=True)
    event(name).set()
    return ''


SCRIPT = r'''<script>
const Q = new URLSearchParams(location.search), T = Q.get('t');
const until = async (f, n) => { for (let i = 0; i < 250; i++) { if (f()) return; await new Promise(r => setTimeout(r, 40)); } throw Error('timeout ' + n); };
const set = (id, v, e) => { $(id).value = v; $(id).dispatchEvent(new Event(e)); };
(async () => { const R = {}; try {
  await until(() => $('updated').textContent.startsWith('Updated'), 'load');
  if (Q.get('days')) set('p-days', Q.get('days'), 'change');
  if (location.hash === '#overview' || !location.hash) {
    await until(() => $('c-ping').querySelector('svg') && $('c-speed').querySelector('svg') && !$('p-isp').hidden, 'charts');
    await new Promise(r => setTimeout(r, 500));
    if (Q.get('hover')) { const sv = $('c-speed').querySelector('svg'), b = sv.getBoundingClientRect(); sv.dispatchEvent(new PointerEvent('pointermove', {clientX: b.left + b.width * .72, clientY: b.top + 60})); }
  }
  if (location.hash === '#devices') await until(() => $('d-body').children.length > 0, 'devices');
  if (location.hash === '#events') await until(() => $('e-body').children.length > 0, 'events');
  if (Q.get('rename')) { [...$('d-body').children].find(x => x.textContent.includes('esp-garden')).querySelector('.rename').click(); $('r-name').value = 'Garden sensor'; }
  await new Promise(r => setTimeout(r, 300));
  R.height = document.documentElement.scrollHeight; R.overflow = document.documentElement.scrollWidth > innerWidth;
} catch (e) { R.error = String(e); }
await fetch('/__done/' + T, {method: 'POST', body: JSON.stringify(R)});
})()</script><img src="/__wait/NAME" hidden>'''


@d.app.after_request
def add_script(response):
    if request.path == '/' and request.args.get('t'):
        page = response.get_data(as_text=True)
        response.set_data(page.replace('</body>', SCRIPT.replace('NAME', request.args['t']) + '</body>'))
    return response


d.app.run(host='0.0.0.0', port=5000, threaded=True)
