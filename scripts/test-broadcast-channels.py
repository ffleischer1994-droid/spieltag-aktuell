import importlib.util
import unittest
import json
import tempfile
from unittest.mock import patch
from pathlib import Path
from bs4 import BeautifulSoup

spec=importlib.util.spec_from_file_location("refresh",Path(__file__).with_name("refresh-games.py"))
refresh=importlib.util.module_from_spec(spec);spec.loader.exec_module(refresh)

class CoverageTests(unittest.TestCase):
 def test_moved_games_keep_original_source_day_until_they_leave_window(self):
  self.assertEqual(refresh.source_dates_for(['2026-12-19', '2026-12-20']),
                   ['2026-12-18', '2026-12-19', '2026-12-20'])
  self.assertEqual(refresh.source_dates_for(['2026-12-20', '2026-12-21']),
                   ['2026-12-20', '2026-12-21'])

 def test_sat1_free_feed_excludes_paid_hd_and_uhd(self):
  for channel in ['SAT.1', 'SAT.1 (Joyn)']:
   self.assertIn('free', refresh.groups_for([channel]))
  for channel in ['SAT.1 HD (Joyn PLUS+)', 'ProSiebenSat.1 UHD']:
   self.assertNotIn('free', refresh.groups_for([channel]))

 def test_empty_day_requires_researched_date_and_valid_live_week(self):
  valid = '<a class="active" href="/fussball-alle-termine?date=2026-12-25#carousel">25.12. - 31.12.</a><div id="matchtable"><div id="date-20261226"></div></div>'
  cases = [
   ('2026-12-25', 404, valid, True),
   ('2026-12-24', 404, valid, False),
   ('2026-12-25', 500, valid, False),
   ('2026-12-25', 404, valid.replace('date-20261226', 'date-20261225'), False),
   ('2026-12-25', 404, valid.replace('class="active"', ''), False),
   ('2026-12-25', 404, valid.replace('date-20261226', 'date-20270102'), False),
  ]
  for date, status, markup, allowed in cases:
   with self.subTest(date=date, status=status, markup=markup):
    response = refresh.requests.Response(); response.status_code = status
    error = refresh.requests.HTTPError(response=response)
    def fetch(url):
     if '/fussball-heute?' in url: raise error
     return BeautifulSoup(markup, 'html.parser')
    with patch.object(refresh, 'fetch', side_effect=fetch):
     if allowed:
      self.assertEqual(refresh.read_day(date), [])
     else:
      with self.assertRaises((refresh.requests.HTTPError, ValueError)):
       refresh.read_day(date)

 def test_supercup_final_keeps_unknown_clubs_open_and_uses_official_time(self):
  date = '2026-12-23'
  path = '/match/200364/saudi-super-cup/n-n-n-n'
  detail = BeautifulSoup('<h1>Saudi Super Cup 23.12.2026</h1><ul class="list-coverage"><a href="/sender/sportdigital">Sportdigital Fussball</a></ul>', 'html.parser')
  for home, away in [('N.N.', 'N.N.'), ('Al-Qadsiah', 'Al-Nassr FC')]:
   with self.subTest(home=home, away=away):
    day = BeautifulSoup(f'<h2 id="date-20261223"></h2><div class="item game"><div class="team-home">{home}</div><div class="team-guest">{away}</div><div class="meta-competition">Saudi Super Cup</div><div class="meta-time">16:00</div><a href="{path}">Details</a></div>', 'html.parser')
    with patch.object(refresh, 'fetch', side_effect=lambda url: detail if url.endswith(path) else day):
     game, = refresh.read_day(date)
    self.assertEqual(game['time'], '17:00')
    self.assertEqual((game['home'], game['away']), ('Sieger Halbfinale 1', 'Sieger Halbfinale 2') if home == 'N.N.' else (home, away))
    self.assertTrue(any(source['url'] == 'https://webook.com/en/page/saudi-super-cup-2026' for source in game['sources']))

 def test_unconfirmed_kickoff_preserves_broadcast_without_claiming_midnight(self):
  path='/match/200195/freundschaftsspiel/1-fc-magdeburg-msv-duisburg'
  for note, expected in [('Anstoß noch nicht fixiert', True), ('', False)]:
   day=BeautifulSoup(f'<h2 id="date-20270109"></h2><div class="item game"><div class="team-home">1. FC Magdeburg</div><div class="team-guest">MSV Duisburg</div><div class="meta-competition">Freundschaftsspiel</div><div class="meta-time">00:00</div><span>{note}</span><a href="{path}">Details</a></div>', 'html.parser')
   detail=BeautifulSoup('<h1>Freundschaftsspiel 09.01.2027</h1><ul class="list-coverage"><a href="/sender/mediengruppe-mitteldeutschland">Mediengruppe Mitteldeutschland</a></ul>', 'html.parser')
   with patch.object(refresh,'fetch',side_effect=lambda url:detail if url.endswith(path) else day):
    game,=refresh.read_day('2027-01-09')
   self.assertEqual(bool(game.get('timeUnconfirmed')),expected)
   self.assertEqual(game['channels'],['Mediengruppe Mitteldeutschland'])

 def test_heading_classifies_whole_radio_section(self):
  soup=BeautifulSoup('''<div class="box"><h3><i class="fg-icon-radio"></i>(Web-)Radio</h3><div class="coverage"><ul class="list-coverage"><li><a href="/sender/new">New club livestream</a></li></ul></div></div><div class="box"><h3>Internet (Livestream)</h3><ul class="list-coverage"><li><a href="/sender/leagues">Leagues</a></li></ul></div>''',"html.parser")
  channels=[c for section in soup.select('.list-coverage') for c in refresh.channels_from(section)]
  self.assertEqual(channels,['Leagues'])
 def test_label_fallback_without_source_markup(self):
  soup=BeautifulSoup('''<ul><li><a href="/sender/asc">ASC-Livestream (Bielefeld)</a></li><li><a href="/sender/fm">EnergieFM</a></li><li><a href="/sender/05">05er.fm</a></li><li><a href="/sender/dfb">DFB.TV</a></li><li><a href="/sender/laola">LAOLA1 (Livestream)</a></li></ul>''',"html.parser")
  self.assertEqual(refresh.channels_from(soup),['DFB.TV','LAOLA1 (Livestream)'])
 def test_regional_dazn_offers_are_not_listed_as_german_dazn(self):
  soup=BeautifulSoup('''<ul><li><a href="/sender/dazn-austria">DAZN (Austria)</a></li><li><a href="/sender/dazn-schweiz">DAZN (Schweiz)</a></li></ul>''',"html.parser")
  channels=refresh.channels_from(soup)
  self.assertEqual(channels,['DAZN (AT)','DAZN (CH)'])
  self.assertEqual(refresh.groups_for(channels),['other'])

 def test_canal_austria_keeps_region_and_video_variants(self):
  soup=BeautifulSoup('<ul><li><a href="/sender/canal-plus">CANAL+</a></li><li><a href="/sender/canal-plus-livestream">CANAL+ (Livestream)</a></li></ul>',"html.parser")
  channels=refresh.channels_from(soup)
  self.assertEqual(channels,['CANAL+ (AT)','CANAL+ (AT, Livestream)'])
  self.assertEqual(refresh.groups_for(channels),['other'])

 def test_regional_sky_qualifiers_do_not_enable_german_sky(self):
  for channel in ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky (CH, Livestream)', 'WOW (AT)']:
   with self.subTest(channel=channel):
    self.assertEqual(refresh.groups_for([channel]),['other'])
    self.assertEqual(refresh.groups_for([channel,'Sky Sport Premier League']),['other','sky'])
  self.assertEqual(refresh.groups_for(['DAZN','Sky Sport Austria 1 (AT, Konferenz)']),['dazn','other'])

 def test_nitro_free_tv_does_not_make_rtl_plus_free(self):
  self.assertEqual(refresh.groups_for(['NITRO']),['free'])
  self.assertEqual(refresh.groups_for(['NITRO (via RTL+)','RTL+']),['other'])

 def test_real_source_radio_heading(self):
  # Real source structure, including free icons that must not imply free video.
  soup=BeautifulSoup('''<div class="box white gap"><h3><i class="fg-icon fg-icon-radio fg-icon-x5"></i>(Web-)Radio</h3><div class="coverage"><ul class="list list-unstyled list-coverage"><li><a href="/sender/energiefm">EnergieFM</a><span class="fg-icon-free"></span></li></ul></div></div>''',"html.parser")
  self.assertEqual(refresh.channels_from(soup.select_one('.list-coverage')),[])


 def test_source_alias_merges_with_researched_fixture(self):
  source = dict(date='2026-12-19', time='21:00', home='Saint-Pierre de Milizac',
                away='Paris St. Germain', competition='Coupe de France', country='Frankreich',
                channels=['Sportdigital1+'], groups=['other'], sources=[])
  supplement = dict(source, away='Paris Saint-Germain', channels=['Sportdigital Fussball'],
                    channelLinks={'Sportdigital Fussball': 'https://example.com/confirmed-stream'})
  with tempfile.TemporaryDirectory() as directory:
   root = Path(directory)
   (root / 'games.json').write_text('[]')
   with patch.object(refresh, 'ROOT', root), patch.object(refresh, 'read_day', side_effect=lambda date: [dict(source)] if date == source['date'] else []), patch.object(refresh, 'VERIFIED_ADDITIONAL_FIXTURES', [supplement]), patch('sys.argv', ['refresh-games.py', '--today', '2026-12-12']):
    refresh.main()
   games = json.loads((root / 'games.json').read_text())
  self.assertEqual(len(games), 1)
  self.assertEqual(games[0]['away'], 'Paris Saint-Germain')
  self.assertEqual(set(games[0]['channels']), {'Sportdigital1+', 'Sportdigital Fussball'})
  self.assertEqual(games[0]['channelLinks'], supplement['channelLinks'])


 def test_removed_detail_requires_explicit_independent_verification(self):
  date = '2026-12-13'
  url = 'https://fussballgucken.info/match/199231/2-liga-oesterreich/fc-hertha-wels-skn-st-poelten'
  day = BeautifulSoup('<h2 id="date-20261213"></h2><div class="item game"><div class="team-home">FC Hertha Wels</div><div class="team-guest">SKN St. Pölten</div><div class="meta-competition">2. Liga (Österreich)</div><div class="meta-time">10:30</div><a href="/match/199231/2-liga-oesterreich/fc-hertha-wels-skn-st-poelten">Details</a></div>', 'html.parser')
  verified = refresh.VERIFIED_BROADCASTS[(date, url)]
  for status, allowed in [(404, True), (404, False), (500, True)]:
   with self.subTest(status=status, independently_verified=allowed):
    response = refresh.requests.Response()
    response.status_code = status
    error = refresh.requests.HTTPError(response=response)
    def fetch(source):
     if source == url:
      raise error
     return day
    with patch.object(refresh, 'fetch', side_effect=fetch), patch.object(refresh, 'VERIFIED_BROADCASTS', {(date, url): verified} if allowed else {}):
     if status == 404 and allowed:
      games = refresh.read_day(date)
      self.assertEqual(len(games), 1)
      self.assertEqual(games[0]['time'], '10:30')
      self.assertEqual(games[0]['channels'], ['LAOLA1 (Livestream)', 'OneFootball'])
      self.assertTrue(any(source['url'] == verified['url'] for source in games[0]['sources']))
     else:
      with self.assertRaises(refresh.requests.HTTPError):
       refresh.read_day(date)

if __name__=='__main__':unittest.main()
