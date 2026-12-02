"""Relay protocol tests — embedded server and standalone multi-room mode.
Pure stdlib; runs anywhere: python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

RELAY_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RELAY_DIR)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# the Kodi addon's own client (a copy of its resources/lib/client.py), so the
# relay is tested against what Kodi actually sends
from kodi_client import RelayClient, RelayError  # noqa: E402
from relay import RelayServer  # noqa: E402

STANDALONE = os.path.join(RELAY_DIR, 'relay_standalone.py')

ITEM = {'file': 'smb://nas/movies/Inception (2010).mkv',
        'label': 'Inception', 'plugin': 'plugin://x/?id=1',
        'type': 'movie', 'title': 'Inception', 'year': 2010,
        'ids': {'imdb': 'tt1375666', 'tmdb': '27205'}}


class EmbeddedRelayTest(unittest.TestCase):
    def setUp(self):
        self.server = RelayServer(port=0, room_code='TEST')
        self.port = self.server._httpd.server_address[1]
        self.server.start()
        self.host = RelayClient('127.0.0.1', self.port, 'TEST')
        self.host.join('host')
        self.guest = RelayClient('127.0.0.1', self.port, 'TEST')
        self.guest.join('guest')

    def tearDown(self):
        self.server.stop()

    def test_item_fields_roundtrip(self):
        self.host.command('open', position=12.0, item=ITEM)
        state = self.guest.poll(0, False, '')
        self.assertEqual(state['item']['plugin'], ITEM['plugin'])
        self.assertEqual(state['item']['ids']['imdb'], 'tt1375666')
        self.assertEqual(state['item']['title'], 'Inception')
        self.assertEqual(state['item']['year'], 2010)
        self.assertEqual(state['set_by'], self.host.member_id)

    def test_wrong_room_rejected(self):
        bad = RelayClient('127.0.0.1', self.port, 'WRONG')
        with self.assertRaises(RelayError):
            bad.join('x')

    def test_stop_clears_item(self):
        self.host.command('open', position=0.0, item=ITEM)
        self.host.command('stop')
        state = self.guest.poll(0, False, '')
        self.assertIsNone(state['item'])

    def test_last_member_leaving_drops_the_item(self):
        self.host.command('open', position=0.0, item=ITEM)
        self.host.leave()
        self.assertEqual(self.guest.poll(0, False, '')['item']['file'], ITEM['file'])  # someone's still here
        self.guest.leave()
        self.guest.join('guest')     # whoever comes next starts fresh
        self.assertIsNone(self.guest.poll(0, False, '')['item'])

    def test_last_member_timing_out_drops_the_item(self):
        import relay as relay_mod
        self.host.command('open', position=0.0, item=ITEM)
        original_timeout = relay_mod.MEMBER_TIMEOUT
        relay_mod.MEMBER_TIMEOUT = 0.2
        try:
            time.sleep(0.4)
            self.server.room.snapshot()   # prunes both
        finally:
            relay_mod.MEMBER_TIMEOUT = original_timeout
        self.guest.join('guest')
        self.assertIsNone(self.guest.poll(0, False, '')['item'])

    def _get(self, path):
        try:
            with urllib.request.urlopen('http://127.0.0.1:%d%s' % (self.port, path)) as r:
                return r.status, r.headers.get('Content-Type'), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get('Content-Type'), e.read()

    def test_remote_page_and_its_files(self):
        status, ctype, body = self._get('/remote')
        self.assertEqual((status, ctype), (200, 'text/html; charset=utf-8'))
        self.assertIn(b'/remote/remote.js', body)
        for path, kind in (('/remote/remote.js', 'text/javascript'), ('/remote/screens.js', 'text/javascript'),
                           ('/remote/room.css', 'text/css'), ('/remote/fonts/Figtree-Regular.ttf', 'font/ttf')):
            status, ctype, _ = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertTrue(ctype.startswith(kind), (path, ctype))
        for path in ('/remote/../relay.py', '/remote/%2e%2e/lib/relay.py', '/remote/VENDORED.txt',
                     '/remote/a/b/c.js', '/remote/nothing.js'):
            self.assertEqual(self._get(path)[0], 404, path)

    def _remote_fetch(self, member_id, url, method='POST'):
        req = urllib.request.Request(
            'http://127.0.0.1:%d/remote/fetch' % self.port,
            data=json.dumps({'room': 'TEST', 'member_id': member_id, 'url': url,
                             'method': method, 'body': '{}'}).encode(),
            headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_remote_fetch_is_for_members_and_two_sites_only(self):
        jw = 'https://apis.justwatch.com/graphql'
        self.assertEqual(self._remote_fetch('nobody', jw)[0], 410)
        for url, method in (('https://example.com/', 'GET'), ('http://apis.justwatch.com/graphql', 'POST'),
                            ('https://apis.justwatch.com/graphql?x=1', 'POST'), (jw, 'GET'),
                            ('https://www.hbomax.com/x', 'POST'), ('https://www.hbomax.com.evil.com/', 'GET'),
                            ('http://127.0.0.1:%d/status.json' % self.port, 'GET')):
            status, data = self._remote_fetch(self.host.member_id, url, method)
            self.assertEqual((status, data['error']), (403, 'not an allowed address'), url)

    def test_member_listing(self):
        state = self.guest.poll(1.5, True, 'somefile')
        names = sorted(m['name'] for m in state['members'])
        self.assertEqual(names, ['guest', 'host'])

    def test_buffer_hold_pause_and_resume(self):
        self.host.command('open', position=0.0, item=ITEM)
        state = self.guest.poll(0, False, 'x', caching=True, on_item=True)
        self.assertTrue(state['paused'])
        self.assertEqual(state['set_by'], self.guest.member_id)
        state = self.guest.poll(0, True, 'x', caching=False, on_item=True)
        self.assertFalse(state['paused'])

    def test_buffer_hold_ignores_off_item_caching(self):
        self.host.command('open', position=0.0, item=ITEM)
        state = self.guest.poll(0, False, 'y', caching=True, on_item=False)
        self.assertFalse(state['paused'])

    def test_manual_pause_survives_buffer_resume(self):
        self.host.command('open', position=0.0, item=ITEM)
        self.guest.poll(0, False, 'x', caching=True, on_item=True)
        self.host.command('pause', position=10.0)
        state = self.guest.poll(10, True, 'x', caching=False, on_item=True)
        self.assertTrue(state['paused'])

    def test_pruned_member_gets_specific_error_and_can_rejoin(self):
        import relay as relay_mod
        original_timeout = relay_mod.MEMBER_TIMEOUT
        relay_mod.MEMBER_TIMEOUT = 0.2
        try:
            time.sleep(0.4)
            self.host.poll(0, False, '')  # host's poll prunes silent guest
            with self.assertRaises(RelayError) as ctx:
                self.guest.poll(0, False, '')
            self.assertIn('not a member', str(ctx.exception))
            self.guest.join('guest')       # rejoin works with same client
            state = self.guest.poll(0, False, '')
            names = sorted(m['name'] for m in state['members'])
            self.assertIn('guest', names)
        finally:
            relay_mod.MEMBER_TIMEOUT = original_timeout

    def test_playlist_passthrough_cap_and_identity(self):
        entries = [{'file': f'https://x.plex.direct/{i}.m4a',
                    'label': f'Track {i}', 'type': 'song',
                    'title': f'Track {i}', 'artist': ['Ed Sheeran'],
                    'album': '='} for i in range(120)]
        item = dict(ITEM, type='song', playlist=entries, playlist_pos=2)
        self.host.command('open', position=0.0, item=item)
        state = self.guest.poll(0, False, '')
        stored = state['item']['playlist']
        self.assertEqual(len(stored), 100)              # capped
        self.assertEqual(stored[0]['artist'], ['Ed Sheeran'])
        self.assertEqual(stored[0]['album'], '=')
        self.assertEqual(state['item']['playlist_pos'], 2)

    def test_modes_command_updates_without_moving_the_anchor(self):
        self.host.command('open', position=100.0, item=ITEM)
        before = self.guest.poll(0, False, '')
        time.sleep(0.05)
        self.host.command('modes', item={'repeat': 'all',
                                         'shuffled': True})
        state = self.guest.poll(0, False, '')
        self.assertEqual(state['item']['repeat'], 'all')
        self.assertTrue(state['item']['shuffled'])
        # playback anchor untouched: no position jump for the party
        self.assertEqual(state['position'], before['position'])
        self.assertEqual(state['set_at'], before['set_at'])
        self.assertGreater(state['seq'], before['seq'])
        # shuffle off again removes the flag
        self.host.command('modes', item={'shuffled': False})
        state = self.guest.poll(0, False, '')
        self.assertNotIn('shuffled', state['item'])

    def test_modes_can_carry_a_reshuffled_queue(self):
        entries = [{'file': f'smb://nas/t{i}.mp3', 'label': f't{i}'}
                   for i in range(5)]
        item = dict(ITEM, type='song', playlist=entries, playlist_pos=0)
        self.host.command('open', position=0.0, item=item)
        reshuffled = list(reversed(entries))
        self.host.command('modes', item={'shuffled': True,
                                         'playlist': reshuffled,
                                         'playlist_pos': 4})
        state = self.guest.poll(0, False, '')
        stored = state['item']['playlist']
        self.assertEqual(stored[0]['file'], 'smb://nas/t4.mp3')
        self.assertEqual(state['item']['playlist_pos'], 4)

    def test_modes_without_item_rejected(self):
        self.host.command('open', position=0.0, item=ITEM)
        self.host.command('stop')
        with self.assertRaises(RelayError):
            self.host.command('modes', item={'repeat': 'all'})

    def test_repeat_and_shuffle_passthrough(self):
        item = dict(ITEM, repeat='one', shuffled=True)
        self.host.command('open', position=0.0, item=item)
        state = self.guest.poll(0, False, '')
        self.assertEqual(state['item']['repeat'], 'one')
        self.assertTrue(state['item']['shuffled'])
        # 'off' passes through too (guests reconcile back to off)
        self.host.command('open', position=0.0,
                          item=dict(ITEM, repeat='off'))
        state = self.guest.poll(0, False, '')
        self.assertEqual(state['item']['repeat'], 'off')
        self.assertNotIn('shuffled', state['item'])

    def test_single_entry_playlist_dropped(self):
        item = dict(ITEM, playlist=[{'file': 'smb://nas/x.mkv',
                                     'label': 'x'}], playlist_pos=0)
        self.host.command('open', position=0.0, item=item)
        state = self.guest.poll(0, False, '')
        self.assertNotIn('playlist', state['item'])

    def test_join_reports_protocol_version(self):
        import relay as relay_mod
        self.assertEqual(self.host.relay_protocol,
                         relay_mod.PROTOCOL_VERSION)

    def test_state_roundtrip(self):
        from relay import RoomState
        self.host.command('open', position=42.0, item=ITEM, lock=True)
        room = self.server.room
        restored = RoomState.from_state(room.state_dict())
        self.assertEqual(restored.item['ids']['imdb'], 'tt1375666')
        self.assertEqual(restored.position, 42.0)
        self.assertEqual(restored.room_code, 'TEST')
        # member-bound state must not survive a restart
        self.assertIsNone(restored.locked_by)
        self.assertIsNone(restored.buffer_hold)
        self.assertEqual(len(restored.members), 0)

    def test_art_upload_and_serving(self):
        png = (b'\x89PNG\r\n\x1a\n' + b'\x00' * 64)
        self.host.command('open', position=0.0, item=ITEM)
        path = self.host.upload_art('image/png', png)
        self.assertTrue(path.startswith('/art/'))
        # the opaque id must not be derived from the room code
        self.assertNotIn('TEST', path)
        base = f'http://127.0.0.1:{self.port}'
        with urllib.request.urlopen(base + path) as resp:
            self.assertEqual(resp.read(), png)
            self.assertEqual(resp.headers.get('Content-Type'), 'image/png')
        # and the dashboard is pointed at it
        with urllib.request.urlopen(base + '/status.json') as resp:
            room = json.load(resp)['rooms'][0]
        self.assertEqual(room['now']['art_url'], path)

    def test_art_rejects_non_images_and_unknown_rooms(self):
        with self.assertRaises(RelayError):
            self.host.upload_art('text/html', b'<script>alert(1)</script>')
        stranger = RelayClient('127.0.0.1', self.port, 'WRONG')
        stranger.member_id = 'nobody'
        with self.assertRaises(RelayError):
            stranger.upload_art('image/png', b'\x89PNG\r\n\x1a\n')

    def test_unknown_art_id_is_404(self):
        url = f'http://127.0.0.1:{self.port}/art/deadbeef'
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(url)
        self.assertEqual(ctx.exception.code, 404)
    def test_status_json_never_publishes_credentials(self):
        # exactly what a Plex/PKC party puts on the wire
        token = 'X-Plex-Token=f2GG45UKwr4yEKJc3Q8u'
        stream = ('https://192-168-1-28.plex.direct:32400/library/parts/'
                  '9906/1661732320/file.m4a?' + token)
        art = ('https://192-168-1-28.plex.direct:32400/photo/:/transcode'
               '?width=1920&height=1920&url=/library/metadata/5248/thumb'
               '&' + token)
        self.host.command('open', position=0.0,
                          item={'file': stream, 'label': '', 'plugin': '',
                                'type': 'song', 'title': 'Whispers',
                                'art': art})
        self.guest.poll(1.0, False, stream, on_item=True)
        url = f'http://127.0.0.1:{self.port}/status.json'
        with urllib.request.urlopen(url) as resp:
            body = resp.read().decode()
        self.assertNotIn('X-Plex-Token', body)
        self.assertNotIn('f2GG45UKwr4yEKJc3Q8u', body)
        room = json.loads(body)['rooms'][0]
        # the rest of the URL survives, only the credential is dropped
        self.assertIn('/library/parts/9906/', room['item'])
        self.assertIn('width=1920', room['now']['art'])
        guest = [m for m in room['members'] if m['name'] == 'guest'][0]
        self.assertIn('/library/parts/9906/', guest['file'])

    def test_redaction_leaves_clean_urls_alone(self):
        from relay import redact_url
        plain = 'https://img.youtube.com/vi/abc/hqdefault.jpg'
        self.assertEqual(redact_url(plain), plain)
        self.assertEqual(redact_url('smb://nas/movies/x.mkv'),
                         'smb://nas/movies/x.mkv')
        self.assertEqual(redact_url('plugin://plugin.video.x/?id=7'),
                         'plugin://plugin.video.x/?id=7')
        self.assertEqual(redact_url(''), '')
        self.assertEqual(
            redact_url('https://s.example/a.jpg?api_key=k&w=5'),
            'https://s.example/a.jpg?w=5')

    def test_status_json_exposes_dashboard_fields(self):
        rich = dict(ITEM, duration=612.0, artist=['Ed Sheeran'],
                    album='=', repeat='all')
        self.host.command('open', position=30.0, item=rich, lock=True)
        self.guest.poll(24.0, False, 'x', caching=True, on_item=True,
                        corrections=2)
        url = f'http://127.0.0.1:{self.port}/status.json'
        with urllib.request.urlopen(url) as resp:
            data = json.load(resp)
        self.assertEqual(data['protocol'], 3)
        self.assertGreaterEqual(data['uptime'], 0)
        room = data['rooms'][0]
        # item detail for the now-playing block
        self.assertEqual(room['now']['title'], 'Inception')
        self.assertEqual(room['now']['artist'], ['Ed Sheeran'])
        self.assertEqual(room['now']['repeat'], 'all')
        self.assertEqual(room['duration'], 612.0)
        self.assertIsNotNone(room['seq'])
        # flat label kept for older clients
        self.assertEqual(room['item'], 'Inception')
        # names resolved, ids never leaked
        self.assertEqual(room['locked_by_name'], 'host')
        self.assertEqual(room['buffer_hold_name'], 'guest')
        self.assertNotIn('locked_by', room)
        self.assertEqual(room['corrections'], 2)
        self.assertGreaterEqual(room['commands_per_min'], 1)
        guest = [m for m in room['members'] if m['name'] == 'guest'][0]
        self.assertTrue(guest['caching'])
        self.assertTrue(guest['on_item'])
        self.assertIsNotNone(guest['drift'])
        self.assertLess(guest['age'], 5)
        host = [m for m in room['members'] if m['name'] == 'host'][0]
        self.assertTrue(host['is_host'])

    def test_drift_is_none_off_item(self):
        self.host.command('open', position=0.0, item=ITEM)
        self.guest.poll(0.0, False, '', on_item=False)
        url = f'http://127.0.0.1:{self.port}/status.json'
        with urllib.request.urlopen(url) as resp:
            room = json.load(resp)['rooms'][0]
        guest = [m for m in room['members'] if m['name'] == 'guest'][0]
        self.assertIsNone(guest['drift'])

    def test_root_serves_the_dashboard(self):
        base = f'http://127.0.0.1:{self.port}'
        with urllib.request.urlopen(base + '/') as resp:
            body = resp.read().decode()
            self.assertIn('text/html', resp.headers.get('Content-Type'))
        self.assertIn('Watch Party relay', body)
        with urllib.request.urlopen(base + '/status') as resp:
            self.assertEqual(body, resp.read().decode())

    def test_embedded_dashboard(self):
        # the embedded (in-Kodi) relay serves the same dashboard as the
        # standalone one, scoped to its single room, code masked
        base = f'http://127.0.0.1:{self.port}'
        with urllib.request.urlopen(f'{base}/status.json') as resp:
            data = json.load(resp)
        self.assertEqual([r['room'] for r in data['rooms']], ['····'])
        names = sorted(m['name'] for m in data['rooms'][0]['members'])
        self.assertEqual(names, ['guest', 'host'])
        with urllib.request.urlopen(f'{base}/status') as resp:
            self.assertIn('Watch Party relay', resp.read().decode())

    def test_lock_lifecycle(self):
        self.host.command('open', position=0.0, item=ITEM, lock=True)
        # members don't get the lock (no app reads it); the relay has it
        self.assertNotIn('locked_by', self.guest.poll(0, False, ''))
        self.assertEqual(self.server.room.locked_by, self.host.member_id)
        with self.assertRaises(RelayError) as ctx:
            self.guest.command('pause', position=5.0)
        self.assertIn('locked', str(ctx.exception))
        self.host.command('pause', position=5.0)  # controller still can
        self.host.command('stop')                 # stop releases the lock
        self.assertIsNone(self.server.room.locked_by)
        self.guest.command('open', position=0.0, item=ITEM)  # free again


class StopTest(unittest.TestCase):
    def test_stopping_ends_kept_alive_connections(self):
        # the app, the extension and Kodi keep their connection open; a
        # Kodi host that stops hosting must stop answering them too
        import http.client
        server = RelayServer(port=0, room_code='TEST')
        server.start()
        conn = http.client.HTTPConnection('127.0.0.1', server._httpd.server_address[1], timeout=5)
        conn.request('POST', '/join', json.dumps({'room': 'TEST', 'name': 'app'}),
                     {'Content-Type': 'application/json'})
        self.assertTrue(json.loads(conn.getresponse().read())['ok'])
        server.stop()
        with self.assertRaises((OSError, http.client.HTTPException)):
            conn.request('POST', '/poll', json.dumps({'room': 'TEST'}),
                         {'Content-Type': 'application/json'})
            conn.getresponse().read()
        conn.close()

    def test_the_kodi_client_keeps_one_connection(self):
        server = RelayServer(port=0, room_code='TEST')
        server.start()
        try:
            c = RelayClient('127.0.0.1', server._httpd.server_address[1], 'TEST')
            c.join('kodi')
            conn = c._local.conn
            for t in range(5):
                c.poll(float(t), False, '')
            self.assertIs(c._local.conn, conn)
        finally:
            server.stop()


class StandaloneRelayTest(unittest.TestCase):
    PORT = 28765

    @classmethod
    def setUpClass(cls):
        cls.proc = subprocess.Popen(
            [sys.executable, STANDALONE, '--port', str(cls.PORT)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        client = RelayClient('127.0.0.1', cls.PORT, 'PING')
        for _ in range(50):
            try:
                client.ping()
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError('standalone relay did not start')

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_open_mode_url_base_and_code_normalization(self):
        a = RelayClient(f'http://127.0.0.1:{self.PORT}', 0, 'MOVIE')
        a.join('device-a')
        b = RelayClient('127.0.0.1', self.PORT, 'movie')  # lowercase
        b.join('device-b')
        state = b.poll(0, False, '')
        self.assertEqual(len(state['members']), 2)

    def test_room_isolation(self):
        a = RelayClient('127.0.0.1', self.PORT, 'ROOMA')
        a.join('a')
        a.command('open', position=0.0, item=ITEM)
        b = RelayClient('127.0.0.1', self.PORT, 'ROOMB')
        b.join('b')
        state = b.poll(0, False, '')
        self.assertIsNone(state['item'])
        self.assertEqual(len(state['members']), 1)

    def test_junk_code_rejected_with_reason(self):
        bad = RelayClient('127.0.0.1', self.PORT, 'x' * 40)
        with self.assertRaises(RelayError) as ctx:
            bad.join('bad')
        self.assertIn('letters or digits', str(ctx.exception))

    def test_status_json_masks_codes(self):
        c = RelayClient('127.0.0.1', self.PORT, 'DASH')
        c.join('living-room')
        url = f'http://127.0.0.1:{self.PORT}/status.json'
        with urllib.request.urlopen(url) as resp:
            data = json.load(resp)
        rooms = {r['room'] for r in data['rooms']}
        # nothing of the code shows: not even its first and last characters
        self.assertIn('····', rooms)
        self.assertFalse(any('D' in r or 'H' in r for r in rooms))

    def test_status_page_serves(self):
        url = f'http://127.0.0.1:{self.PORT}/status'
        with urllib.request.urlopen(url) as resp:
            html = resp.read().decode()
        self.assertIn('Watch Party relay', html)


class CompressionTest(unittest.TestCase):
    def setUp(self):
        self.server = RelayServer(port=0, room_code='TEST')
        self.port = self.server._httpd.server_address[1]
        self.server.start()
        self.addCleanup(self.server.stop)

    def raw(self, method, path, body=None, accept=None):
        import http.client
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        headers = {'Content-Type': 'application/json'}
        if accept is not None:
            headers['Accept-Encoding'] = accept
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def _room_of_five(self):
        clients = [RelayClient('127.0.0.1', self.port, 'TEST') for _ in range(5)]
        for i, c in enumerate(clients):
            c.join(f'Living room TV {i}')
        clients[0].command('open', position=1.0, item=ITEM)
        return clients

    def test_polls_are_gzipped_for_clients_that_ask(self):
        import gzip
        member = self._room_of_five()[1].member_id
        poll = {'room': 'TEST', 'member_id': member, 'position': 1.0, 'paused': False,
                'file': ITEM['file'], 'on_item': True}
        plain, plain_body = self.raw('POST', '/poll', poll)
        self.assertIsNone(plain.getheader('Content-Encoding'))
        zipped, zipped_body = self.raw('POST', '/poll', poll, accept='gzip, deflate')
        self.assertEqual(zipped.getheader('Content-Encoding'), 'gzip')
        self.assertEqual(zipped.getheader('Vary'), 'Accept-Encoding')
        state = json.loads(gzip.decompress(zipped_body))['state']
        self.assertEqual(len(state['members']), 5)
        self.assertLess(len(zipped_body), len(plain_body) * 0.5)
        # refused explicitly, or only another coding: plain
        for accept in ('gzip;q=0', 'br', 'identity'):
            resp, _ = self.raw('POST', '/poll', poll, accept=accept)
            self.assertIsNone(resp.getheader('Content-Encoding'), accept)

    def test_small_replies_stay_plain(self):
        resp, _ = self.raw('GET', '/ping', accept='gzip')
        self.assertIsNone(resp.getheader('Content-Encoding'))

    def test_the_kodi_client_asks_and_decodes(self):
        clients = self._room_of_five()
        state = clients[2].poll(1.0, False, ITEM['file'], on_item=True)
        self.assertEqual(state['item']['label'], ITEM['label'])
        self.assertEqual(len(state['members']), 5)

    def test_the_dashboard_and_remote_files_are_gzipped(self):
        for path in ('/status', '/remote', '/remote/remote.js', '/remote/room.css'):
            resp, _ = self.raw('GET', path, accept='gzip')
            self.assertEqual(resp.status, 200, path)
            self.assertEqual(resp.getheader('Content-Encoding'), 'gzip', path)
        resp, _ = self.raw('GET', '/remote/fonts/Figtree-Regular.ttf', accept='gzip')
        self.assertIsNone(resp.getheader('Content-Encoding'))


class SlimRepliesTest(unittest.TestCase):
    """Members get back only what the apps read; the dashboard keeps all."""

    def setUp(self):
        self.server = RelayServer(port=0, room_code='TEST')
        self.port = self.server._httpd.server_address[1]
        self.server.start()
        self.addCleanup(self.server.stop)

    def test_members_get_what_the_apps_read(self):
        a = RelayClient('127.0.0.1', self.port, 'TEST')
        a.join('Living room')
        a.command('open', position=12.3456789, item=ITEM)
        state = a.poll(12.3456789, False, ITEM['file'], on_item=True)
        self.assertEqual(sorted(state), ['item', 'members', 'paused', 'position', 'seq',
                                         'set_at', 'set_by', 'speed'])
        self.assertEqual(sorted(state['members'][0]), ['caching', 'drift', 'name', 'on_item', 'paused'])
        self.assertEqual(state['set_by'], a.member_id)
        self.assertEqual(state['item']['label'], ITEM['label'])
        for value in (state['position'], state['set_at']):
            self.assertEqual(value, round(value, 3))

    def test_the_dashboard_keeps_the_full_member_list(self):
        a = RelayClient('127.0.0.1', self.port, 'TEST')
        a.join('Living room')
        a.command('open', position=1.0, item=ITEM)
        a.poll(1.0, False, ITEM['file'], on_item=True)
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/status.json') as resp:
            member = json.load(resp)['rooms'][0]['members'][0]
        for key in ('position', 'file', 'age', 'is_owner', 'drift'):
            self.assertIn(key, member)
        self.assertTrue(member['file'])

    def test_a_poll_without_file_keeps_the_last_one(self):
        # clients send their file only when it changes
        a = RelayClient('127.0.0.1', self.port, 'TEST')
        a.join('Living room')
        a._post('/poll', {'member_id': a.member_id, 'position': 1.0, 'paused': False,
                          'file': 'https://www.netflix.com/watch/1'})
        a._post('/poll', {'member_id': a.member_id, 'position': 2.0, 'paused': False})
        self.assertEqual(next(iter(self.server.room.members.values()))['file'],
                         'https://www.netflix.com/watch/1')

    def test_short_server_header_and_rounded_server_time(self):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/ping') as resp:
            self.assertEqual(resp.headers['Server'], 'WatchParty')
            t = json.load(resp)['server_time']
        self.assertEqual(t, round(t, 3))


class CapacityTest(unittest.TestCase):
    PORT = 28769

    def _start(self, *args, env=None):
        proc = subprocess.Popen([sys.executable, STANDALONE, '--port', str(self.PORT), *args],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=dict(os.environ, **(env or {})))
        self.addCleanup(lambda: (proc.terminate(), proc.wait(timeout=5)))
        for _ in range(50):
            try:
                RelayClient('127.0.0.1', self.PORT, 'PING').ping()
                return proc
            except Exception:
                time.sleep(0.2)
        raise RuntimeError('standalone relay did not start')

    def test_max_rooms_is_a_setting(self):
        self._start('--max-rooms', '2')
        RelayClient('127.0.0.1', self.PORT, 'ONE').join('a')
        RelayClient('127.0.0.1', self.PORT, 'TWO').join('b')
        with self.assertRaisesRegex(RelayError, 'too many rooms'):
            RelayClient('127.0.0.1', self.PORT, 'THREE').join('c')

    def test_max_rooms_from_the_environment(self):
        self._start(env={'WATCHPARTY_MAX_ROOMS': '1'})
        RelayClient('127.0.0.1', self.PORT, 'ONE').join('a')
        with self.assertRaisesRegex(RelayError, 'too many rooms'):
            RelayClient('127.0.0.1', self.PORT, 'TWO').join('b')

    def test_many_members_joining_at_once(self):
        # everyone reconnecting after a restart: with socketserver's queue
        # of 5, most of these were reset
        import threading
        self._start()
        errors, barrier = [], threading.Barrier(200)

        def join(i):
            c = RelayClient('127.0.0.1', self.PORT, f'ROOM{i // 5}', timeout=20)
            barrier.wait()
            try:
                c.join(f'm{i}')
            except RelayError as e:
                errors.append(str(e))
            finally:
                c.close()
        threads = [threading.Thread(target=join, args=(i,)) for i in range(200)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


class PersistenceTest(unittest.TestCase):
    PORT = 28767

    def _start(self, state_file):
        proc = subprocess.Popen(
            [sys.executable, STANDALONE, '--port', str(self.PORT),
             '--state-file', state_file],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        client = RelayClient('127.0.0.1', self.PORT, 'PING')
        for _ in range(50):
            try:
                client.ping()
                return proc
            except Exception:
                time.sleep(0.2)
        proc.terminate()
        raise RuntimeError('standalone relay did not start')

    def test_party_survives_relay_restart(self):
        import tempfile
        state_file = os.path.join(tempfile.mkdtemp(), 'state.json')
        proc = self._start(state_file)
        try:
            c = RelayClient('127.0.0.1', self.PORT, 'MOVIE')
            c.join('host')
            c.command('open', position=90.0, item=ITEM)
        finally:
            proc.terminate()       # SIGTERM — clean shutdown saves state
            proc.wait(timeout=5)

        proc = self._start(state_file)
        try:
            c = RelayClient('127.0.0.1', self.PORT, 'MOVIE')
            c.join('host-again')
            state = c.poll(0, False, '')
            self.assertIsNotNone(state['item'])
            self.assertEqual(state['item']['title'], 'Inception')
            self.assertEqual(state['item']['ids']['imdb'], 'tt1375666')
            self.assertGreaterEqual(state['position'], 90.0)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


class FixedModeTest(unittest.TestCase):
    PORT = 28766

    @classmethod
    def setUpClass(cls):
        cls.proc = subprocess.Popen(
            [sys.executable, STANDALONE, '--port', str(cls.PORT),
             '--room', 'ABCD'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        client = RelayClient('127.0.0.1', cls.PORT, 'ABCD')
        for _ in range(50):
            try:
                client.ping()
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError('standalone relay did not start')

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def test_fixed_room_joinable(self):
        c = RelayClient('127.0.0.1', self.PORT, 'ABCD')
        c.join('ok')

    def test_unknown_room_rejected(self):
        c = RelayClient('127.0.0.1', self.PORT, 'ZZZZ')
        with self.assertRaises(RelayError) as ctx:
            c.join('nope')
        self.assertIn('fixed room codes', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()


def post(port, path, body, client=None, raw=None, headers=None):
    """(status, reply) of a POST; [client] poses as a client behind a proxy
    on this machine (X-Forwarded-For): requests from this machine itself
    aren't limited."""
    data = raw if raw is not None else json.dumps(body).encode()
    req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=data, method='POST',
                                 headers=dict({'Content-Type': 'application/json'}, **(headers or {})))
    if client:
        req.add_header('X-Forwarded-For', client)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b'{}')


class AbuseTest(unittest.TestCase):
    """The audit of 2026-11-22: guessing codes, joining without end, bad
    bodies, NaN, malformed items, the dashboard's escaping."""

    def setUp(self):
        self.server = RelayServer(port=0, room_code='ABCDEF')
        self.port = self.server._httpd.server_address[1]
        self.server.start()
        self.addCleanup(self.server.stop)

    def test_guessing_codes_is_cut_off(self):
        import relay
        for i in range(relay.BAD_CODE_LIMIT):
            status, reply = post(self.port, '/join', {'room': f'GUESS{i}', 'name': 'x'}, client='203.0.113.5')
            self.assertEqual(status, 403)
        # now even the right code is refused for that client…
        status, reply = post(self.port, '/join', {'room': 'ABCDEF', 'name': 'x'}, client='203.0.113.5')
        self.assertEqual(status, 429)
        self.assertIn('too many wrong room codes', reply['error'])
        # …but not for anyone else, nor this machine
        self.assertEqual(post(self.port, '/join', {'room': 'ABCDEF', 'name': 'y'}, client='203.0.113.6')[0], 200)
        self.assertEqual(post(self.port, '/join', {'room': 'ABCDEF', 'name': 'z'})[0], 200)

    def test_joins_are_limited(self):
        import relay
        for i in range(relay.JOIN_LIMIT):
            self.assertEqual(post(self.port, '/join', {'room': 'ABCDEF', 'name': 'm'}, client='198.51.100.7')[0], 200)
        status, reply = post(self.port, '/join', {'room': 'ABCDEF', 'name': 'm'}, client='198.51.100.7')
        self.assertEqual(status, 429)

    def test_forwarded_address_only_from_a_proxy(self):
        # Cloudflare's header wins; X-Forwarded-For's last entry is the proxy's own
        import relay
        handler = relay._Handler.__new__(relay._Handler)
        handler.headers = {'X-Forwarded-For': '1.1.1.1, 9.9.9.9'}
        handler.client_address = ('127.0.0.1', 1)
        self.assertEqual(handler.client_ip(), '9.9.9.9')
        handler.headers = {'CF-Connecting-IP': '8.8.8.8', 'X-Forwarded-For': '9.9.9.9'}
        self.assertEqual(handler.client_ip(), '8.8.8.8')
        handler.headers = {}
        self.assertIsNone(handler.client_ip())   # this machine: not limited
        handler.client_address = ('8.8.4.4', 1)
        handler.headers = {'X-Forwarded-For': '9.9.9.9'}   # not a proxy: ignored
        self.assertEqual(handler.client_ip(), '8.8.4.4')

    def test_bad_bodies_are_answered(self):
        self.assertEqual(post(self.port, '/join', None, raw=b'[1, 2]')[0], 400)
        self.assertEqual(post(self.port, '/join', None, raw=b'"text"')[0], 400)
        self.assertEqual(post(self.port, '/join', None, raw=b'{not json')[0], 400)
        import socket
        with socket.create_connection(('127.0.0.1', self.port), timeout=5) as sock:
            sock.sendall(b'POST /join HTTP/1.1\r\nHost: x\r\nContent-Length: abc\r\n\r\n')
            self.assertIn(b' 400 ', sock.recv(4096).split(b'\r\n')[0] + b' ')
        # a command whose fields have the wrong types
        _, joined = post(self.port, '/join', {'room': 'ABCDEF', 'name': 'm'})
        member = joined['member_id']
        for payload in ({'cmd': 'open', 'item': 'not an item'}, {'cmd': 'modes', 'item': [1]},
                        {'cmd': 'seek', 'position': 'later'}, {'cmd': 'seek', 'position': float('nan')}):
            status, _ = post(self.port, '/command', dict(payload, room='ABCDEF', member_id=member))
            self.assertEqual(status, 400, payload)

    def test_nan_never_reaches_json(self):
        _, joined = post(self.port, '/join', {'room': 'ABCDEF', 'name': 'm'})
        member = joined['member_id']
        for value in (float('nan'), float('inf'), '1e999'):
            status, _ = post(self.port, '/poll', {'room': 'ABCDEF', 'member_id': member,
                                                  'position': value, 'paused': False},
                             raw=json.dumps({'room': 'ABCDEF', 'member_id': member,
                                             'position': value, 'paused': False}).encode())
            self.assertEqual(status, 200)
        with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/status.json') as resp:
            text = resp.read().decode()
        self.assertNotIn('NaN', text)
        self.assertNotIn('Infinity', text)

    def test_malformed_item_fields_are_dropped(self):
        _, joined = post(self.port, '/join', {'room': 'ABCDEF', 'name': 'm'})
        item = {'file': 'https://example.com/a', 'label': 'A', 'season': 'S01', 'episode': '2',
                'year': '"><img src=x onerror=alert(1)>', 'ids': [], 'title': {'x': 1},
                'artist': ['a', 3], 'duration': 'long', 'playlist_pos': True}
        status, reply = post(self.port, '/command', {'room': 'ABCDEF', 'member_id': joined['member_id'],
                                                     'cmd': 'open', 'item': item})
        self.assertEqual(status, 200)
        stored = reply['state']['item']
        self.assertEqual(stored['episode'], 2)
        self.assertEqual(stored['artist'], ['a'])
        for key in ('season', 'year', 'ids', 'title', 'duration', 'playlist_pos'):
            self.assertNotIn(key, stored)

    def test_dashboard_escapes_quotes(self):
        import relay
        self.assertIn("replace(/\"/g,'&quot;')", relay.DASH_HTML)
        self.assertIn("esc(n.season)", relay.DASH_HTML)
        self.assertIn("esc(n.year)", relay.DASH_HTML)


class RoomCreationLimitTest(CapacityTest):
    PORT = 28771

    # CapacityTest's own tests aren't run again here
    test_max_rooms_is_a_setting = None
    test_max_rooms_from_the_environment = None
    test_many_members_joining_at_once = None

    def test_one_client_cant_fill_the_relay(self):
        import relay_standalone
        self._start()
        for i in range(relay_standalone.ROOMS_PER_CLIENT):
            self.assertEqual(post(self.PORT, '/join', {'room': f'ROOM{i}', 'name': 'x'}, client='203.0.113.20')[0], 200)
        status, reply = post(self.PORT, '/join', {'room': 'ONEMORE', 'name': 'x'}, client='203.0.113.20')
        self.assertEqual(status, 429)
        self.assertIn('too many new rooms', reply['error'])
        # an existing room still takes them; others still create rooms
        self.assertEqual(post(self.PORT, '/join', {'room': 'ROOM0', 'name': 'y'}, client='203.0.113.20')[0], 200)
        self.assertEqual(post(self.PORT, '/join', {'room': 'OTHER', 'name': 'z'}, client='203.0.113.21')[0], 200)


class InvitePageTest(unittest.TestCase):
    """/join/<code>: a web link that opens the Android app on the room."""

    def setUp(self):
        self.server = RelayServer(port=0, room_code='AB12CD')
        self.port = self.server._httpd.server_address[1]
        self.server.start()
        self.addCleanup(self.server.stop)

    def _get(self, path, headers=None):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ''

    def test_android_gets_chromes_intent_link(self):
        status, page = self._get('/join/ab12cd', {'User-Agent': 'Mozilla/5.0 (Linux; Android 14) Chrome/131'})
        self.assertEqual(status, 200)
        self.assertIn('AB12CD', page)
        self.assertIn(f'intent://join?relay=127.0.0.1%3A{self.port}&amp;room=AB12CD#Intent;scheme=watchparty;'
                      'package=io.github.breezyslasher.watchparty;'
                      f'S.browser_fallback_url=http%3A%2F%2F127.0.0.1%3A{self.port}%2Fremote%3Froom%3DAB12CD;end', page)
        self.assertIn('href="/remote?room=AB12CD"', page)

    def test_other_browsers_get_the_app_scheme(self):
        status, page = self._get('/join/AB12CD', {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Firefox/131'})
        self.assertIn(f'href="watchparty://join?relay=127.0.0.1%3A{self.port}&amp;room=AB12CD"', page)

    def test_behind_an_https_proxy(self):
        status, page = self._get('/join/AB12CD', {'X-Forwarded-Proto': 'https', 'X-Forwarded-Host': 'party.example.com',
                                                  'User-Agent': 'Firefox'})
        self.assertIn('watchparty://join?relay=https%3A%2F%2Fparty.example.com&amp;room=AB12CD', page)

    def test_junk_refused(self):
        for path in ('/join/', '/join/A', '/join/AB<script>', '/join/ab12cd/x'):
            self.assertEqual(self._get(path)[0], 404, path)
        self.assertEqual(self._get('/join/AB12CD', {'Host': 'evil"><script>'})[0], 404)
