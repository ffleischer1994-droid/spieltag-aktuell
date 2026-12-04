import importlib.util
import unittest
from pathlib import Path
from bs4 import BeautifulSoup

spec=importlib.util.spec_from_file_location("refresh",Path(__file__).with_name("refresh-games.py"))
refresh=importlib.util.module_from_spec(spec);spec.loader.exec_module(refresh)

class CoverageTests(unittest.TestCase):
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

if __name__=='__main__':unittest.main()
