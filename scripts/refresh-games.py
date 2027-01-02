#!/usr/bin/env python3
"""Refresh the rolling broadcast window; abort without writing on source failure."""
import argparse
import datetime as dt
import json
import os
import hashlib
import time
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
BASE = 'https://fussballgucken.info'
VERIFIED_EMPTY_DAYS = json.loads((ROOT/'scripts/verified-empty-days.json').read_text())
AUDIO_RX = re.compile('|'.join(json.loads((ROOT/'scripts/broadcast-audio.json').read_text())), re.I)

DAZN_REGION_LABELS = {'DAZN (Austria)': 'DAZN (AT)', 'DAZN (Schweiz)': 'DAZN (CH)'}
DAZN_REGION_LINKS = {
    'DAZN (AT)': 'https://www.dazn.com/de-AT/home',
    'DAZN (CH)': 'https://www.dazn.com/de-CH/home',
}


# Official fixture confirmation takes precedence over a conflicting listing time.
VERIFIED_KICKOFFS = {
    # Ekstraklasa round 18: the Saturday listing was a stale duplicate of Friday's match.
    'https://fussballgucken.info/match/200155/ekstraklasa-polen/legia-warschau-pogon-szczecin': (
        '2026-12-11', '20:30', 'https://ekstraklasa.org/aktualnosci/terminarz-18-kolejki-oraz-terminy-meczow-zaleglych/'),
    'https://fussballgucken.info/match/199534/ekstraklasa-polen/legia-warschau-pogon-szczecin': (
        '2026-12-11', '20:30', 'https://ekstraklasa.org/aktualnosci/terminarz-18-kolejki-oraz-terminy-meczow-zaleglych/'),
    # UPL round 16: replace base-date midnight placeholders with official Kyiv times, converted to Berlin.
    'https://fussballgucken.info/match/200015/premjer-liha-ukraine/fc-veres-rivne-metalist-charkiw': ('2026-12-13', '12:00', 'https://upl.ua/ua/report/view/16007'),
    'https://fussballgucken.info/match/200014/premjer-liha-ukraine/polissya-schytomyr-fc-chornomorets-odessa': ('2026-12-13', '12:00', 'https://upl.ua/ua/report/view/16008'),
    'https://fussballgucken.info/match/200013/premjer-liha-ukraine/fc-obolon-kiew-epitsentr-kamianets-podilskyi': ('2026-12-14', '12:00', 'https://upl.ua/ua/report/view/16009'),
    'https://fussballgucken.info/match/200012/premjer-liha-ukraine/lnz-tscherkassy-bukowina-czernowitz': ('2026-12-12', '12:00', 'https://upl.ua/ua/report/view/16004'),
    'https://fussballgucken.info/match/200011/premjer-liha-ukraine/fc-livyi-bereh-dynamo-kiew': ('2026-12-12', '12:00', 'https://upl.ua/ua/report/view/16005'),
    'https://fussballgucken.info/match/200010/premjer-liha-ukraine/kolos-kowaliwka-fk-sorja-luhansk': ('2026-12-13', '12:00', 'https://upl.ua/ua/report/view/16006'),
    'https://fussballgucken.info/match/200009/premjer-liha-ukraine/karpaty-lwiw-krywbas-krywyj-rih': ('2026-12-14', '17:00', 'https://upl.ua/ua/report/view/16003'),
    'https://fussballgucken.info/match/200152/wm-2027-frauen/niederlande-frauen-slowenien-frauen': ('2026-12-05', '18:00', 'https://www.onsoranje.nl/teams/207834/programma'),
    'https://fussballgucken.info/match/196210/frauen-regionalliga-west/borussia-dortmund-frauen-bayer-leverkusen-frauen-u23': (
        '2026-12-06', '12:30', 'https://www.bvb.de/de/de/aktuelles/news/news.html/Alle-BVB-Uebertragungen-auf-einen-Blick.html'),
    'https://fussballgucken.info/match/193673/premier-league-england/fc-chelsea-fc-liverpool': (
        '2026-12-05', '13:30', 'https://www.chelseafc.com/en/news/article/four-chelsea-december-fixtures-moved-for-tv?ssoc=1'),
    'https://fussballgucken.info/match/193678/premier-league-england/nottingham-forest-brighton-and-hove-albion': (
        '2026-12-05', '18:30', 'https://www.nottinghamforest.co.uk/news/2026/october/19/december-fixture-changes---three-games-adjusted'),
    'https://fussballgucken.info/match/193674/premier-league-england/fc-everton-fc-fulham': (
        '2026-12-06', '15:00', 'https://www.evertonfc.com/news/2026/october/19/three-everton-fixtures-/'),
    'https://fussballgucken.info/match/193677/premier-league-england/newcastle-united-afc-sunderland': (
        '2026-12-06', '15:00', 'https://help.asksafc.com/hc/en-us/articles/52875544522641-NEWCASTLE-UNITED-A-SOLD-OUT'),
    'https://fussballgucken.info/match/193679/premier-league-england/tottenham-hotspur-fc-arsenal': (
        '2026-12-06', '17:30', 'https://www.tottenhamhotspur.com/news/1179123/fixture-changes-december'),
    'https://fussballgucken.info/match/199522/u19-em-frauen/deutschland-frauen-u19-slowenien-frauen-u19': (
        '2026-11-28', '19:00', 'https://www.dfb.de/news/dfbtv-frauen-nationalmannschaften-machen-das-programm'),
    'https://fussballgucken.info/match/199539/u19-em-frauen/deutschland-frauen-u19-norwegen-frauen-u19': (
        '2026-12-01', '19:00', 'https://www.dfb.de/news/dfbtv-frauen-nationalmannschaften-machen-das-programm'),
    'https://fussballgucken.info/match/198871/laenderspiel-frauen/peru-frauen-deutschland-frauen': (
        '2026-12-04', '22:15', 'https://www.dfb.de/frauen/nationalmannschaften/nationalmannschaft/spiele-und-termine'),
    'https://fussballgucken.info/match/197287/regionalliga-nordost/rsv-eintracht-1949-bfc-preussen': (
        '2026-11-28', '13:00', 'https://www.rsv-eintracht-fussball.de/'),
    'https://fussballgucken.info/match/198445/la-liga-spanien/real-madrid-r-c-celta-de-vigo': (
        '2026-11-21', '21:00', 'https://www.laliga.com/en-ES/clubs/real-madrid/next-matches'),
    'https://fussballgucken.info/match/193780/bundesliga-oesterreich/gak-1902-sk-rapid-wien': (
        '2026-11-21', '19:30', 'https://grazerak.at/aktuelles/saison-26-27-bundesliga-spielplan-bis-dezember'),
    'https://fussballgucken.info/match/193782/bundesliga-oesterreich/wsg-tirol-sc-austria-lustenau': (
        '2026-11-21', '17:00', 'https://www.wsg-fussball.at/de/aktuelles/meldungen/3158651629.php'),
    'https://fussballgucken.info/match/194002/frauen-bundesliga/fc-bayern-muenchen-frauen-1899-hoffenheim-frauen': (
        '2026-11-23', '18:00', 'https://fcbayern.com/frauen/de/news/2026/09/zeitgenaue-ansetzung-der-spieltage-7-bis-11'),
    'https://fussballgucken.info/match/198841/major-league-soccer-mls/san-jose-earthquakes-houston-dynamo': (
        '2026-11-25', '04:00',
        'https://www.mlssoccer.com/news/mls-announces-schedule-for-audi-2026-mls-cup-playoffs-round-one-best-of-3-series'),
    'https://fussballgucken.info/match/198838/major-league-soccer-mls/st-louis-city-los-angeles-fc': (
        '2026-11-24', '02:00',
        'https://www.mlssoccer.com/news/mls-announces-schedule-for-audi-2026-mls-cup-playoffs-round-one-best-of-3-series'),
    'https://fussballgucken.info/match/198826/major-league-soccer-mls/new-england-revolution-philadelphia-union': (
        '2026-11-21', '20:00',
        'https://www.mlssoccer.com/news/mls-announces-schedule-for-audi-2026-mls-cup-playoffs-round-one-best-of-3-series'),
    'https://fussballgucken.info/match/198835/major-league-soccer-mls/fc-dallas-portland-timbers': (
        '2026-11-21', '22:00',
        'https://www.mlssoccer.com/news/mls-announces-schedule-for-audi-2026-mls-cup-playoffs-round-one-best-of-3-series'),
    'https://fussballgucken.info/match/198823/major-league-soccer-mls/inter-miami-columbus-crew-sc': (
        '2026-11-22', '00:00',
        'https://www.mlssoccer.com/news/mls-announces-schedule-for-audi-2026-mls-cup-playoffs-round-one-best-of-3-series'),
    'https://fussballgucken.info/match/194701/regionalliga-nordost/bfc-dynamo-hallescher-fc': (
        '2026-11-22', '18:00', 'https://www.hallescherfc.de/news/spielverlegung-auswaertsspiel-gegen-bfc-dynamo'),
    'https://fussballgucken.info/match/193937/champions-league-frauen/benfica-lissabon-frauen-fk-austria-wien-frauen': (
        '2026-11-12', '21:00',
        'https://www.uefa.com/news-media/news/02ab-2209e8267c40-cadb2ec0869e-1000--uefa-matches-in-portugal-postponed-due-to-storm-charles/'),
    'https://fussballgucken.info/match/198373/afrika-cup/aegypten-malawi': (
        '2026-11-13', '20:00',
        'https://www.cafonline.com/afcon2025/news/crucial-matchdays-3-and-4-to-shape-totalenergies-caf-afcon-pamoja-2027-qualification-race/'),
    'https://fussballgucken.info/match/198460/laenderspiel-herren/malta-eswatini': (
        '2026-11-12', '18:30',
        'https://www.mfa.com.mt/news/national-teams/malta-to-face-eswatini-in-international-friendly-ahead-of-final-unl-fixture/'),
    'https://fussballgucken.info/match/193634/premier-league-england/fc-fulham-newcastle-united': (
        '2026-11-07', '16:00',
        'https://www.premierleague.com/en/news/4725574'),
    'https://fussballgucken.info/match/193630/premier-league-england/fc-arsenal-hull-city-afc': (
        '2026-11-07', '16:00',
        'https://www.premierleague.com/en/news/4725574'),
    'https://fussballgucken.info/match/193925/champions-league-frauen/fc-barcelona-frauen-fc-arsenal-wfc-frauen': (
        '2026-11-12', '18:45',
        'https://www.fcbarcelona.com/en/football/womens-football/news/4592187/fc-barcelona-statement'),
    'https://fussballgucken.info/match/197457/premiere-ligue-frankreich/fc-nantes-frauen-fc-toulouse-frauen': (
        '2026-11-06', '19:00',
        'https://www.toulousefc.com/play/blog/2026/11/le-match-des-violettes-face-au-fc-nantes-est-avance-au-vendredi'),
    'https://fussballgucken.info/match/198168/fa-cup-england/plymouth-parkway-berkhamsted-fc': (
        '2026-11-09', '20:30',
        'https://www.ppfc.co.uk/fa-cup-ticket-information/'),
}


AFCON_QUALIFIER_SCHEDULE = 'https://www.cafonline.com/afcon2025/news/crucial-matchdays-3-and-4-to-shape-totalenergies-caf-afcon-pamoja-2027-qualification-race/'


# Official competition labels for listings that conflate qualifiers and finals.
VERIFIED_COMPETITIONS = {
    ('2026-12-05', 'https://fussballgucken.info/match/200152/wm-2027-frauen/niederlande-frauen-slowenien-frauen'): ('WM-Qualifikation (Frauen, Playoffs)', 'https://www.onsoranje.nl/teams/207834/programma'),
    ('2026-12-02', 'https://fussballgucken.info/match/198724/landespokal-niederrhein/vfb-oldenburg-tsv-havelse'): (
        'Landespokal Niedersachsen', 'https://www.fussball.de/mannschaft/vfb-oldenburg-vfb-oldenburg-niedersachsen/-/saison/2627/team-id/011MIB9PBS000000VTVG0001VTR8C1K7'),
    ('2026-11-28', 'https://fussballgucken.info/match/199522/u19-em-frauen/deutschland-frauen-u19-slowenien-frauen-u19'): (
        'U19-EM-Qualifikation (Frauen)', 'https://www.dfb.de/news/dfbtv-frauen-nationalmannschaften-machen-das-programm'),
    ('2026-12-01', 'https://fussballgucken.info/match/199539/u19-em-frauen/deutschland-frauen-u19-norwegen-frauen-u19'): (
        'U19-EM-Qualifikation (Frauen)', 'https://www.dfb.de/news/dfbtv-frauen-nationalmannschaften-machen-das-programm'),
    ('2026-12-04', 'https://fussballgucken.info/match/199540/u19-em-frauen/niederlande-frauen-u19-deutschland-frauen-u19'): (
        'U19-EM-Qualifikation (Frauen)', 'https://www.dfb.de/news/dfbtv-frauen-nationalmannschaften-machen-das-programm'),
    ('2026-11-17', 'https://fussballgucken.info/match/198869/u19-em/england-u19-oesterreich-u19'): (
        'U19-EM-Qualifikation', 'https://www.oefb.at/oefb/News/MU19-AUTBLR-11112026-Kader/'),
    ('2026-11-15', 'https://fussballgucken.info/match/198580/national-women-s-soccer-league-nwsl/nj-ny-gotham-fc-frauen-kansas-city-current-frauen'): (
        'NWSL (Playoffs)', 'https://www.nwslsoccer.com/news/semifinal-round-set-for-2026-nwsl-playoffs-presented-by-google-pixel'),
    ('2026-11-14', 'https://fussballgucken.info/match/198579/national-women-s-soccer-league-nwsl/washington-spirit-frauen-utah-royals-fc-frauen'): (
        'NWSL (Playoffs)', 'https://www.nwslsoccer.com/news/semifinal-round-set-for-2026-nwsl-playoffs-presented-by-google-pixel'),
    ('2026-11-14', 'https://fussballgucken.info/match/198590/u17-em/deutschland-u17-litauen-u17'): (
        'U17-EM-Qualifikation', 'https://www.dfb.de/maenner/nationalmannschaften/u-17/spiele-und-termine'),
    ('2026-11-17', 'https://fussballgucken.info/match/198591/u17-em/nordirland-u17-deutschland-u17'): (
        'U17-EM-Qualifikation', 'https://www.dfb.de/maenner/nationalmannschaften/u-17/spiele-und-termine'),
    ('2026-11-12', 'https://fussballgucken.info/match/198570/u19-em/deutschland-u19-schweden-u19'): (
        'U19-EM-Qualifikation', 'https://www.dfb.de/maenner/nationalmannschaften/u-19/spiele-und-termine'),
    ('2026-11-14', 'https://fussballgucken.info/match/198569/u19-em/portugal-u19-deutschland-u19'): (
        'U19-EM-Qualifikation', 'https://www.dfb.de/maenner/nationalmannschaften/u-19/spiele-und-termine'),
    ('2026-11-17', 'https://fussballgucken.info/match/198571/u19-em/litauen-u19-deutschland-u19'): (
        'U19-EM-Qualifikation', 'https://www.dfb.de/maenner/nationalmannschaften/u-19/spiele-und-termine'),
    ('2026-11-11', 'https://fussballgucken.info/match/198457/u17-em/deutschland-u17-aserbaidschan-u17'): (
        'U17-EM-Qualifikation',
        'https://datencenter.dfb.de/datencenter/em-qualifikation-1242/2026-27/gruppe-2/deutschland-u-17-m-aserbaidschan-u-17-2413487'),
}


# Researched video coverage missing from the listing; date-scoped and sourced.
VERIFIED_BROADCASTS = {
    ('2026-12-06', 'https://fussballgucken.info/match/199535/u19-dfb-nachwuchsliga/1-fsv-mainz-05-u19-sv-darmstadt-98-u19'): {'channels': ['Sky Sport (YouTube) (Konferenz)', 'skysport.de (Konferenz)', 'Sky Sport Bundesliga (Konferenz)', 'Sky Sport News (Konferenz)', 'Sky Sport News HD (Livestream) (Konferenz)', 'Sky Sport News HD (mobil) (Konferenz)', 'Sky Sport Top Event (Konferenz)', 'WOW (Konferenz)'], 'url': 'https://sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34090', 'name': 'Sky: bestätigte Zweierkonferenz; kostenlos auf skysport.de und YouTube', 'freeChannels': {'skysport.de (Konferenz)', 'Sky Sport (YouTube) (Konferenz)'}, 'channelLinks': {'skysport.de (Konferenz)': 'https://sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34090'}},
    ('2026-12-06', 'https://fussballgucken.info/match/199536/u19-dfb-nachwuchsliga/fortuna-duesseldorf-u19-fc-schalke-04-u19'): {'channels': ['Sky Sport (YouTube) (Konferenz)', 'skysport.de (Konferenz)', 'Sky Sport Bundesliga (Konferenz)', 'Sky Sport News (Konferenz)', 'Sky Sport News HD (Livestream) (Konferenz)', 'Sky Sport News HD (mobil) (Konferenz)', 'Sky Sport Top Event (Konferenz)', 'WOW (Konferenz)'], 'url': 'https://sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34090', 'name': 'Sky: bestätigte Zweierkonferenz; kostenlos auf skysport.de und YouTube', 'freeChannels': {'skysport.de (Konferenz)', 'Sky Sport (YouTube) (Konferenz)'}, 'channelLinks': {'skysport.de (Konferenz)': 'https://sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34090'}},
    ('2026-12-11', 'https://fussballgucken.info/match/200186/efl-championship-england/bolton-wanderers-wrexham-a-f-c'): {'channels': ['Sky Sport (YouTube)', 'skysport.de'], 'url': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-im-kostenlosen-stream/13569953/34174', 'name': 'Sky: Bolton gegen Wrexham am 11. Dezember um 21 Uhr im kostenlosen Stream', 'freeChannels': {'skysport.de', 'Sky Sport (YouTube)'}, 'channelLinks': {'skysport.de': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-im-kostenlosen-stream/13569953/34174'}},
    ('2026-12-08', 'https://fussballgucken.info/match/192223/uefa-champions-league/fc-villarreal-sabah-fk'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 4 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192222/uefa-champions-league/viking-stavanger-fk-feyenoord-rotterdam'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 3 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192224/uefa-champions-league/aek-athen-galatasaray-istanbul'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 8 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192225/uefa-champions-league/as-rom-sporting-lissabon'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 6 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192226/uefa-champions-league/aston-villa-paris-st-germain'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 4 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192227/uefa-champions-league/fc-barcelona-manchester-city'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 2 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192228/uefa-champions-league/fc-bayern-muenchen-slavia-prag'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 3 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192229/uefa-champions-league/manchester-united-rb-leipzig'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 5 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-08', 'https://fussballgucken.info/match/192230/uefa-champions-league/ssc-neapel-club-bruegge'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 7 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192231/uefa-champions-league/real-betis-balompie-como-1907'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 3 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192232/uefa-champions-league/slovan-bratislava-schachtjor-donezk'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 4 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192234/uefa-champions-league/borussia-dortmund-inter-mailand'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 2 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192233/uefa-champions-league/fc-arsenal-real-madrid'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 3 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192236/uefa-champions-league/fc-liverpool-fc-porto'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 4 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192237/uefa-champions-league/psv-eindhoven-atletico-madrid'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 7 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192238/uefa-champions-league/rc-lens-fk-bodo-glimt'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 6 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-09', 'https://fussballgucken.info/match/192239/uefa-champions-league/vfb-stuttgart-osc-lille'): {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 5 (AT)'],
 'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-mittwoch',
 'name': 'Sky Österreich: offizieller Einzelspiel-Sendeplan; Sky Sport Austria 1 zeigt die Konferenz'},
    ('2026-12-05', 'https://fussballgucken.info/match/200152/wm-2027-frauen/niederlande-frauen-slowenien-frauen'): {'channels': ['Sportdigital1+', 'Sportdigital+', 'Sportdigital.de (Livestream)'],
 'url': 'https://start.sportdigital.de/mediathek/37075/Niederlande%2BF%2B-%2BSlowenien%2BF',
 'name': 'Sportdigital: bestätigte Videoübertragung der WM-Qualifikationsplayoffs; Anstoß nach KNVB um 18 '
         'Uhr',
 'channelLinks': {'Sportdigital+': 'https://start.sportdigital.de/mediathek/37075/Niederlande%2BF%2B-%2BSlowenien%2BF'}},
    ('2026-12-05', 'https://fussballgucken.info/match/193670/premier-league-england/afc-bournemouth-hull-city-afc'): {
        'channels': ['Sky Sport Premier League (Goal Rush-Konferenz)'],
        'url': 'https://www.sky.de/sport/fussball/premier-league/sendeplan',
        'name': 'Sky: Goal-Rush-Konferenz am 5. Dezember; Manchester United gegen Coventry als Hauptspiel, Bournemouth gegen Hull separat auf Sky Sport Mix',
    },
    ('2026-12-05', 'https://fussballgucken.info/match/193671/premier-league-england/aston-villa-crystal-palace'): {
        'channels': ['Sky Sport Premier League (Goal Rush-Konferenz)'],
        'url': 'https://www.sky.de/sport/fussball/premier-league/sendeplan',
        'name': 'Sky: Goal-Rush-Konferenz am 5. Dezember; Manchester United gegen Coventry als Hauptspiel, Bournemouth gegen Hull separat auf Sky Sport Mix',
    },
    ('2026-12-05', 'https://fussballgucken.info/match/193675/premier-league-england/leeds-united-ipswich-town'): {
        'channels': ['Sky Sport Premier League (Goal Rush-Konferenz)'],
        'url': 'https://www.sky.de/sport/fussball/premier-league/sendeplan',
        'name': 'Sky: Goal-Rush-Konferenz am 5. Dezember; Manchester United gegen Coventry als Hauptspiel, Bournemouth gegen Hull separat auf Sky Sport Mix',
    },
    ('2026-12-05', 'https://fussballgucken.info/match/193676/premier-league-england/manchester-united-coventry-city'): {
        'channels': ['Sky Sport Premier League (Goal Rush, Hauptspiel)'],
        'url': 'https://www.sky.de/sport/fussball/premier-league/sendeplan',
        'name': 'Sky: Goal-Rush-Konferenz am 5. Dezember; Manchester United gegen Coventry als Hauptspiel, Bournemouth gegen Hull separat auf Sky Sport Mix',
    },
    ('2026-12-06', 'https://fussballgucken.info/match/193677/premier-league-england/newcastle-united-afc-sunderland'): {
        'channels': ['Sky Sport Premier League'],
        'url': 'https://www.sky.de/sport/fussball/premier-league/sendeplan',
        'name': 'Sky: Newcastle gegen Sunderland am 6. Dezember live auf Sky Sport Premier League',
    },
    ('2026-12-04', 'https://fussballgucken.info/match/199540/u19-em-frauen/niederlande-frauen-u19-deutschland-frauen-u19'): {
        'channels': ['DFB.TV+'],
        'url': 'https://www.dfb.de/news/dfbtv-frauen-nationalmannschaften-machen-das-programm',
        'name': 'DFB: U19-EM-Qualifikation am 4. Dezember um 17 Uhr exklusiv in der kostenpflichtigen App DFB.TV+',
        'channelLinks': {'DFB.TV+': 'https://watch.dfbtvplus.de/'},
    },
    ('2026-11-30', 'https://fussballgucken.info/match/192597/laenderspiel-u23-frauen/deutschland-frauen-u23-usa-frauen-u23'): {
        'channels': ['DF1', 'DFB.TV'],
        'freeChannels': {'DF1'},
        'url': 'https://www.dfb.de/frauen/nationalmannschaften/u-23/spiele-und-termine',
        'name': 'DFB: bestätigter Termin und Übertragung auf DF1 und DFB.TV',
        'additionalSources': [{'url': 'https://de.linkedin.com/company/df1-medien-gmbh',
                               'name': 'DF1: bestätigte kostenlose Liveübertragung der U23-Frauen'}],
    },
    ('2026-11-19', 'https://fussballgucken.info/match/193916/champions-league-frauen/fk-austria-wien-frauen-fc-bayern-muenchen-frauen'): {
        'channels': ['ORF 1 (AT)', 'ORF ON (AT)'],
        'url': 'https://tv.orf.at/orf1/uefafrauen456.html',
        'name': 'ORF 1 – offizieller Sendeplan',
    },
    ('2026-11-22', 'https://fussballgucken.info/match/198752/serie-a-femminile-italien/ac-florenz-frauen-como-1907-frauen'): {
        'channels': ['Rai 2', 'Rai 2 (RaiPlay)'],
        'url': 'https://www.figc.it/it/serie-a-women/news/dopo-inter-juventus-anche-fiorentina-como-1907-in-diretta-su-rai2-wdzsvz24',
        'name': 'FIGC – bestätigte Übertragung auf Rai 2 und RaiPlay',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192204/uefa-champions-league/fk-bodo-glimt-linzer-ask'): {
        'channels': ['Sky Sport Austria 2 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192205/uefa-champions-league/galatasaray-istanbul-aston-villa'): {
        'channels': ['Sky Sport Austria 3 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192207/uefa-champions-league/como-1907-aek-athen'): {
        'channels': ['Sky Sport Austria 7 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192206/uefa-champions-league/fc-arsenal-borussia-dortmund'): {
        'channels': ['Sky Sport Austria 3 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192209/uefa-champions-league/manchester-city-ssc-neapel'): {
        'channels': ['Sky Sport Austria 4 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192210/uefa-champions-league/rb-leipzig-rc-lens'): {
        'channels': ['Sky Sport Austria 6 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192211/uefa-champions-league/real-madrid-psv-eindhoven'): {
        'channels': ['Sky Sport Austria 5 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-24', 'https://fussballgucken.info/match/192212/uefa-champions-league/slovan-bratislava-real-betis-balompie'): {
        'channels': ['Sky Sport Austria 8 (AT)'],
        'url': 'https://www.sky.at/sport/fussball/uefa-champions-league/sendeplan-der-dienstag',
        'name': 'Sky Österreich – offizieller Sendeplan',
    },
    ('2026-11-17', 'https://fussballgucken.info/match/198869/u19-em/england-u19-oesterreich-u19'): {
        'channels': ['ORF SPORT+ (AT)', 'ÖFB TV (AT)'],
        'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/video/167181/livestream-u19-england-oesterreich'},
        'url': 'https://www.oefb.tv/de/video/167181/livestream-u19-england-oesterreich',
        'name': 'ÖFB TV – offizieller Livestream',
        'additionalSources': [{'url': 'https://tv.orf.at/orfs/livefussba1804.html',
                                'name': 'ORF SPORT+ – bestätigte Liveübertragung'}],
    },
    ('2026-11-21', 'https://fussballgucken.info/match/198864/u19-dfb-nachwuchsliga/1-fc-nuernberg-u19-spvgg-greuther-fuerth-u19'): {
        'channels': ['skysport.de', 'Sky Sport App', 'Sky Sport (YouTube)'],
        'freeChannels': {'skysport.de', 'Sky Sport App', 'Sky Sport (YouTube)'},
        'channelLinks': {'skysport.de': 'https://videos.sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34240',
                         'Sky Sport (YouTube)': 'https://www.youtube.com/watch?v=KYN-pEKe4B8'},
        'url': 'https://videos.sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34240',
        'name': 'Sky Sport – kostenloser Livestream',
    },
    ('2026-11-21', 'https://fussballgucken.info/match/198865/u19-dfb-nachwuchsliga/1-fc-koeln-u19-sv-darmstadt-98-u19'): {
        'channels': ['skysport.de', 'Sky Sport App'],
        'freeChannels': {'skysport.de', 'Sky Sport App'},
        'channelLinks': {'skysport.de': 'https://videos.sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34240'},
        'url': 'https://videos.sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34240',
        'name': 'Sky Sport – kostenloser Livestream',
    },
    ('2026-11-16', 'https://fussballgucken.info/match/198670/la-liga-2-spanien/albacete-balompie-r-c-celta-de-vigo-ii'): {
        'away': 'RC Celta Fortuna',
        'channels': ['LALIGA TV HYPERMOTION (ES)', 'DAZN (ES)'],
        'url': 'https://www.laliga.com/clubes/albacete-bp/proximos-partidos',
        'name': 'LALIGA: offizieller Spieltermin und spanischer TV-Sender',
        'additionalSources': [{'url': 'https://www.futbolenlatv.es/equipo/albacete', 'name': 'Spanisches TV-Programm: DAZN'}],
    },
    ('2026-11-20', 'https://fussballgucken.info/match/198671/ekstraklasa-polen/pogon-szczecin-slask-wroclaw'): {
        'channels': ['Sportdigital+'],
        'url': 'https://start.sportdigital.de/mediathek/36935/Pogon%2BStettin%2B-%2BSlask%2BWroclaw',
        'name': 'Sportdigital+: offizieller Livestream',
        'channelLinks': {'Sportdigital+': 'https://start.sportdigital.de/mediathek/36935/Pogon%2BStettin%2B-%2BSlask%2BWroclaw'},
    },
    ('2026-11-12', 'https://fussballgucken.info/match/198530/freundschaftsspiel/1-fc-moenchengladbach-standard-luettich'): {
        'home': 'Borussia Mönchengladbach',
        'channels': ['FohlenTV'],
        'url': 'https://www.borussia.de/de/tickets',
        'name': 'Borussia: Testspiel am 12. November um 14:00 Uhr auf FohlenTV',
        'channelLinks': {'FohlenTV': 'https://tv.borussia.de/app.php/'},
        'freeChannels': {'FohlenTV'},
        'additionalSources': [{'url': 'https://www.90min.de/borussia-monchengladbach-gegen-standard-luttich-testspiel-live-im-kostenlosen-stream-12-11-2026',
                               'name': 'FohlenTV: kostenlos nach Login'}],
    },
    ('2026-11-14', 'https://fussballgucken.info/match/197589/2-frauen-bundesliga/vfl-bochum-frauen-1899-hoffenheim-ii-frauen'): {
        'channels': ['DFB.TV'],
        'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv',
        'name': 'DFB: bestätigte Liveübertragung auf DFB.TV',
        'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/'},
    },
    ('2026-11-15', 'https://fussballgucken.info/match/196207/frauen-regionalliga-west/borussia-dortmund-frauen-fc-schalke-04-frauen'): {
        'channels': ['DFB.TV', 'Staige'],
        'url': 'https://www.bvb.de/de/de/aktuelles/news/news.html/Alle-BVB-Uebertragungen-auf-einen-Blick.html',
        'name': 'BVB: Pluto TV und Staige; DFB bestätigt zusätzlich DFB.TV',
        'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/', 'Staige': 'https://staige.tv/spiel/566137', 'Pluto TV': 'https://pluto.tv/gsa/live-tv/66337ea1307fa300082c28a0'},
        'additionalSources': [{'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv', 'name': 'DFB: bestätigte Liveübertragung auf DFB.TV'}],
    },
    ('2026-11-14', 'https://fussballgucken.info/match/197292/landespokal-sachsen/bsg-stahl-riesa-fsv-zwickau'): {
        'channels': ['LVZ+', 'Sächsische Zeitung', 'Torgauer Zeitung'],
        'url': 'https://www.lvz.de/sport/regional/regionalliga-nordost-und-sachsenpokal-live-diese-partien-uebertragen-wir-UIZKBOXN4JGLFN7JUL5Z4Y7AUY.html',
        'name': 'Offizieller Sachsenpokal-Sendeplan von LVZ und Sächsischer Zeitung',
        'channelLinks': {'LVZ+': 'https://www.lvz.de/livesport', 'Sächsische Zeitung': 'https://www.saechsische.de/livesport', 'Torgauer Zeitung': 'https://www.torgauerzeitung.de/livesport'},
    },
    ('2026-11-15', 'https://fussballgucken.info/match/197294/landespokal-sachsen/fc-eilenburg-chemnitzer-fc'): {
        'channels': ['LVZ+', 'Sächsische Zeitung', 'Torgauer Zeitung'],
        'url': 'https://www.lvz.de/sport/regional/regionalliga-nordost-und-sachsenpokal-live-diese-partien-uebertragen-wir-UIZKBOXN4JGLFN7JUL5Z4Y7AUY.html',
        'name': 'Offizieller Sachsenpokal-Sendeplan von LVZ und Sächsischer Zeitung',
        'channelLinks': {'LVZ+': 'https://www.lvz.de/livesport', 'Sächsische Zeitung': 'https://www.saechsische.de/livesport', 'Torgauer Zeitung': 'https://www.torgauerzeitung.de/livesport'},
    },
    ('2026-11-10', 'https://fussballgucken.info/match/193913/champions-league-frauen/paris-st-germain-frauen-fc-bayern-muenchen-frauen'): {
        'channels': ['ZDF-Streaming'],
        'url': 'https://www.zdf.de/video/kurzfassungen/uefa-champions-league-der-frauen-highlights-100/paris-saint-germain-fc-bayern-livestream-spieltag-4-100',
        'name': 'ZDF – kostenloser Livestream',
    },
    ('2026-11-12', 'https://fussballgucken.info/match/194697/nations-league/italien-frankreich'): {
        'channels': ['DAZN'],
        'url': 'https://couchultras.com/fussball/laenderspiele/italien-frankreich-85221',
        'name': 'Italien – Frankreich: DAZN am 12. November um 20:45 Uhr',
    },
    ('2026-11-11', 'https://fussballgucken.info/match/197213/uefa-women-s-europa-cup/eintracht-frankfurt-frauen-psv-eindhoven-frauen'): {
        'channels': ['EintrachtTV+'],
        'url': 'https://frauen.eintracht.de/uefa-women-s-europa-cup/spielplan/eintracht-frankfurt-ladies-psv-women/vorschau/',
        'name': 'Eintracht Frankfurt: Rückspiel am 11. November live auf EintrachtTV+',
    },
    ('2026-11-10', 'https://fussballgucken.info/match/197214/uefa-women-s-europa-cup/feyenoord-rotterdam-frauen-vfl-wolfsburg-frauen'): {
        'channels': ['Feyenoord ONE (NL)', 'Wölfe TV'],
        'url': 'https://one.feyenoord.nl/schedule?uid=16985837558',
        'name': 'Feyenoord ONE – bestätigter Livestream (Niederlande)',
        'additionalSources': [{'url': 'https://www.vfl-wolfsburg.de/newsdetails/news-detail/detail/news/vfl-frauen-wollen-welle-weiterreiten', 'name': 'VfL Wolfsburg: kostenloser Wölfe-TV-Livestream des Rückspiels'}],
        'channelLinks': {'Feyenoord ONE (NL)': 'https://one.feyenoord.nl/schedule?uid=16985837558',
                         'Wölfe TV': 'https://www.vfl-wolfsburg.de/newsdetails/news-detail/detail/news/vfl-frauen-wollen-welle-weiterreiten'},
        'freeChannels': {'Wölfe TV'},
    },
}


# Match-specific listings contradicted by official broadcaster information.
EXCLUDED_BROADCASTS = {
    # Both U19 fixtures are shown together in a two-match conference.
    ('2026-12-06', 'https://fussballgucken.info/match/199535/u19-dfb-nachwuchsliga/1-fsv-mainz-05-u19-sv-darmstadt-98-u19'): {'Sky Sport News HD (Livestream)', 'skysport.de', 'Sky Sport News HD (mobil)', 'Sky Sport Top Event', 'WOW', 'Sky Sport (YouTube)', 'Sky Sport Bundesliga', 'Sky Sport News'},
    ('2026-12-06', 'https://fussballgucken.info/match/199536/u19-dfb-nachwuchsliga/fortuna-duesseldorf-u19-fc-schalke-04-u19'): {'Sky Sport News HD (Livestream)', 'skysport.de', 'Sky Sport News HD (mobil)', 'Sky Sport Top Event', 'WOW', 'Sky Sport (YouTube)', 'Sky Sport Bundesliga', 'Sky Sport News'},
    ('2026-12-08', 'https://fussballgucken.info/match/192223/uefa-champions-league/fc-villarreal-sabah-fk'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192222/uefa-champions-league/viking-stavanger-fk-feyenoord-rotterdam'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192224/uefa-champions-league/aek-athen-galatasaray-istanbul'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192225/uefa-champions-league/as-rom-sporting-lissabon'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192226/uefa-champions-league/aston-villa-paris-st-germain'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192227/uefa-champions-league/fc-barcelona-manchester-city'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192228/uefa-champions-league/fc-bayern-muenchen-slavia-prag'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192229/uefa-champions-league/manchester-united-rb-leipzig'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-08', 'https://fussballgucken.info/match/192230/uefa-champions-league/ssc-neapel-club-bruegge'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192231/uefa-champions-league/real-betis-balompie-como-1907'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192232/uefa-champions-league/slovan-bratislava-schachtjor-donezk'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192234/uefa-champions-league/borussia-dortmund-inter-mailand'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192233/uefa-champions-league/fc-arsenal-real-madrid'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192236/uefa-champions-league/fc-liverpool-fc-porto'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192237/uefa-champions-league/psv-eindhoven-atletico-madrid'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192238/uefa-champions-league/rc-lens-fk-bodo-glimt'): {'Sky Sport Austria 1 (AT)'},
    ('2026-12-09', 'https://fussballgucken.info/match/192239/uefa-champions-league/vfb-stuttgart-osc-lille'): {'Sky Sport Austria 1 (AT)'},
    # These simultaneous fixtures are covered in Goal Rush, not four full live games.
    ('2026-12-05', 'https://fussballgucken.info/match/193670/premier-league-england/afc-bournemouth-hull-city-afc'): {'Sky Sport Premier League'},
    ('2026-12-05', 'https://fussballgucken.info/match/193671/premier-league-england/aston-villa-crystal-palace'): {'Sky Sport Premier League'},
    ('2026-12-05', 'https://fussballgucken.info/match/193675/premier-league-england/leeds-united-ipswich-town'): {'Sky Sport Premier League'},
    ('2026-12-05', 'https://fussballgucken.info/match/193676/premier-league-england/manchester-united-coventry-city'): {'Sky Sport Premier League'},
    # DFB explicitly limits this match to its paid app, excluding linear carriage.
    ('2026-12-04', 'https://fussballgucken.info/match/199540/u19-em-frauen/niederlande-frauen-u19-deutschland-frauen-u19'): {'DFB.TV', 'DAZN'},
    # UEFA and Sky confirm German CL rights belong to DAZN/Prime, not Sky Sport 4.
    # https://www.sky.de/sport/fussball/uefa-champions-league
    ('2026-11-24', 'https://fussballgucken.info/match/192208/uefa-champions-league/feyenoord-rotterdam-fc-porto'): {'Sky Sport 4'},
    ('2026-11-19', 'https://fussballgucken.info/match/193916/champions-league-frauen/fk-austria-wien-frauen-fc-bayern-muenchen-frauen'): ('ORF SPORT+ (AT)',),
    ('2026-11-16', 'https://fussballgucken.info/match/198670/la-liga-2-spanien/albacete-balompie-r-c-celta-de-vigo-ii'): ('DAZN',),
    ('2026-11-07', 'https://fussballgucken.info/match/193630/premier-league-england/fc-arsenal-hull-city-afc'): {'Sky Sport 8', 'Sky Sport 08'},
    # The club confirms EintrachtTV+, without a separate free broadcast.
    ('2026-11-11', 'https://fussballgucken.info/match/197213/uefa-women-s-europa-cup/eintracht-frankfurt-frauen-psv-eindhoven-frauen'): {'EintrachtTV (Frankfurt)'},
}


# Confirmed fixtures not yet present in the daily listing.
VERIFIED_ADDITIONAL_FIXTURES = [
{'date': '2026-12-05',
 'time': '14:00',
 'competition': 'Regionalliga Nordost',
 'country': 'Deutschland',
 'home': 'FC Rot-Weiß Erfurt',
 'away': 'Hallescher FC',
 'channels': ['MDR', 'MDR (Livestream)'],
 'channelLinks': {'MDR (Livestream)': 'https://www.mdr.de/video/livestreams/sachsen-anhalt'},
 'sources': [{'url': 'https://www.mdr.de/sport/livestreams',
              'name': 'MDR: bestätigte Liveübertragung im TV und Livestream am 5. Dezember um 14 Uhr'},
             {'url': 'https://www.mdr.de/presse/programmpressedienst/aenderung-fs-954.pdf',
              'name': 'MDR-Programmänderung: Fußball live am 5. Dezember 2026 um 14 Uhr'},
             {'url': 'https://m.rot-weiss-erfurt.de/Aktuelles/Aktuelle-News/Spieltagsinformationen-zum-Heimspiel-gegen-den-Halleschen-FC.html',
              'name': 'FC Rot-Weiß Erfurt: bestätigter Anstoß am 5. Dezember um 14 Uhr'}]},
{
    'date': '2026-12-05', 'time': '13:00',
    'competition': 'Verbandsliga Sachsen-Anhalt', 'country': 'Deutschland',
    'home': 'SV Blau-Weiß Zorbau', 'away': 'VfB Ottersleben',
    'channels': ['Mediengruppe Mitteldeutschland'],
    'sources': [
        {'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85821/sv-blau-weiss-zorbau-vfb-ottersleben',
         'name': 'Mediengruppe Mitteldeutschland: bestätigter Livestream am 5. Dezember um 13 Uhr'},
        {'url': 'https://www.fussball.de/mannschaft/sv-blau-weiss-zorbau-sv-blau-weiss-zorbau-sachsen-anhalt/-/saison/2627/team-id/011MIAF08K000000VTVG0001VTR8C1K7',
         'name': 'FUSSBALL.DE: bestätigter Spieltermin und Wettbewerb'},
    ],
    'channelLinks': {
        'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85821/sv-blau-weiss-zorbau-vfb-ottersleben',
    },
}, {
    'date': '2026-12-04', 'time': '19:00',
    'competition': 'Regionalliga Nordost', 'country': 'Deutschland',
    'home': '1. FC Magdeburg II', 'away': '1. FC Lok Leipzig',
    'channels': ['LVZ+', 'Mediengruppe Mitteldeutschland'],
    'sources': [
        {'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89424/1-fc-magdeburg-ii-lok-leipzig',
         'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenpflichtiger Livestream'},
        {'url': 'https://www.lvz.de/sport/regional/regionalliga-nordost-und-sachsenpokal-live-diese-partien-uebertragen-wir-UIZKBOXN4JGLFN7JUL5Z4Y7AUY.html',
         'name': 'LVZ: bestätigte Übertragung am 4. Dezember um 19 Uhr'},
    ],
    'channelLinks': {
        'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89424/1-fc-magdeburg-ii-lok-leipzig',
        'LVZ+': 'https://www.lvz.de/livesport',
    },
}, {
    'date': '2026-11-28', 'time': '13:30',
    'competition': 'Oberliga NOFV Süd', 'country': 'Deutschland',
    'home': 'FC Einheit Wernigerode', 'away': 'SSC Weißenfels',
    'channels': ['Mediengruppe Mitteldeutschland'],
    'sources': [
        {'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85820/fc-einheit-wernigerode-ssc-weissenfels',
         'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenpflichtiger Livestream'},
        {'url': 'https://www.fussball.de/mannschaft/fc-einheit-wernigerode-fc-einheit-wernigerode-sachsen-anhalt/-/saison/2627/team-id/011MICMVNG000000VTVG0001VTR8C1K7',
         'name': 'FUSSBALL.DE: bestätigter Spieltermin und Wettbewerb'},
    ],
    'channelLinks': {
        'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85820/fc-einheit-wernigerode-ssc-weissenfels',
    },
}, {
    'date': '2026-11-15', 'time': '15:00',
    'competition': 'Freundschaftsspiel', 'country': 'International',
    'home': 'Hamburger SV', 'away': 'Hajduk Split',
    'channels': ['HSV (YouTube)', 'HSVtv'],
    'sources': [
        {'url': 'https://www.hsv.de/news/hsv-gegen-hajduk-split-im-livestream', 'name': 'HSV: bestätigte kostenlose Livestreams'},
    ],
    'channelLinks': {
        'HSV (YouTube)': 'https://www.hsv.de/news/hsv-gegen-hajduk-split-im-livestream',
        'HSVtv': 'https://tv.hsv.de/',
    },
}, {
    'date': '2026-11-21', 'time': '20:45',
    'competition': 'Ligue 1 (Frankreich)', 'country': 'Frankreich',
    'home': 'OSC Lille', 'away': 'Olympique Lyon',
    'channels': ['TV5 Monde Europe', 'TV5 Monde Europe (Livestream)', 'TV5 Monde Europe (MagentaTV)'],
    'sources': [
        {'url': 'https://europe.tv5monde.com/fr/guide-tv/sport/football-ligue-1-mcdonald-s-Saison-2026-1619190?page=1%2C0', 'name': 'TV5MONDE Europe: offizielles Programm'},
        {'url': 'https://europe.tv5monde.com/de/empfangen/deutschland', 'name': 'TV5MONDE Europe: Empfang in Deutschland'},
    ],
}, {
    'date': '2026-11-15', 'time': '20:45',
    'competition': 'Nations League', 'country': 'International',
    'home': 'Spanien', 'away': 'England',
    'channels': ['PULS 4', 'PULS 4 Livestream'],
    'sources': [
        {'url': 'https://www.ots.at/presseaussendung/OTS_20261111_OTS0040', 'name': 'ProSiebenSat.1 PULS 4: bestätigte TV- und Liveübertragung'},
    ],
    'channelLinks': {'PULS 4 Livestream': 'https://www.joyn.at/live-tv/puls4'},
}, {
    'date': '2026-11-21', 'time': '14:00',
    'competition': 'Regionalliga Nordost', 'country': 'Deutschland',
    'home': 'FC Erzgebirge Aue', 'away': 'SV Babelsberg 03',
    'channels': ['MDR', 'MDR (Livestream)'],
    'sources': [
        {'url': 'https://www.mdr.de/sport/live/livestreams/sport-livestreams-mdr-100.html', 'name': 'MDR: bestätigte TV- und Liveübertragung'},
        {'url': 'https://ostsport.tv/spielplan', 'name': 'OSTSPORT.TV: Spielplan der Regionalliga Nordost'},
    ],
    'channelLinks': {'MDR (Livestream)': 'https://www.mdr.de/sport/live/livestreams/sport-livestreams-mdr-100.html'},
}, {
    'date': '2026-11-20', 'time': '19:00',
    'competition': 'Regionalliga Nordost', 'country': 'Deutschland',
    'home': '1. FC Magdeburg II', 'away': 'FSV Zwickau',
    'channels': ['MDR (Livestream)'],
    'sources': [
        {'url': 'https://www.mdr.de/sport/live/livestreams/sport-livestreams-mdr-100.html', 'name': 'MDR: bestätigter Livestream'},
    ],
    'channelLinks': {'MDR (Livestream)': 'https://www.mdr.de/sport/live/livestreams/sport-livestreams-mdr-100.html'},
}, {
    'date': '2026-11-14', 'time': '18:00',
    'competition': 'NWSL (Playoffs)', 'country': 'USA',
    'home': 'Washington Spirit ♀', 'away': 'Utah Royals FC ♀',
    'channels': ['Sportdigital1+', 'Sportdigital+'],
    'sources': [
        {'url': 'https://www.nwslsoccer.com/news/semifinal-round-set-for-2026-nwsl-playoffs-presented-by-google-pixel', 'name': 'NWSL: offizieller Halbfinalspielplan'},
        {'url': 'https://start.sportdigital.de/ankuendigung/77/chelsea-gegen-man-city', 'name': 'Sportdigital: bestätigte Liveübertragung'},
        {'url': 'https://start.sportdigital.de/mediathek/36882/Washington%2BSpirit%2B-%2BUtah%2BRoyals%2BFC', 'name': 'Sportdigital+: offizieller Livestream'},
    ],
    'channelLinks': {'Sportdigital+': 'https://start.sportdigital.de/mediathek/36882/Washington%2BSpirit%2B-%2BUtah%2BRoyals%2BFC'},
}, {
    'date': '2026-11-15', 'time': '21:00',
    'competition': 'NWSL (Playoffs)', 'country': 'USA',
    'home': 'NJ/NY Gotham FC ♀', 'away': 'Kansas City Current ♀',
    'channels': ['Sportdigital1+', 'Sportdigital+'],
    'sources': [
        {'url': 'https://www.nwslsoccer.com/news/semifinal-round-set-for-2026-nwsl-playoffs-presented-by-google-pixel', 'name': 'NWSL: offizieller Halbfinalspielplan'},
        {'url': 'https://start.sportdigital.de/ankuendigung/77/chelsea-gegen-man-city', 'name': 'Sportdigital: bestätigte Liveübertragung'},
        {'url': 'https://start.sportdigital.de/mediathek/36890/Gotham%2BFC%2B-%2BKansas%2BCity%2BCurrent', 'name': 'Sportdigital+: offizieller Livestream'},
    ],
    'channelLinks': {'Sportdigital+': 'https://start.sportdigital.de/mediathek/36890/Gotham%2BFC%2B-%2BKansas%2BCity%2BCurrent'},
}, {
    'date': '2026-11-12', 'time': '14:00',
    'competition': 'Testspiel (Vereine)', 'country': 'Deutschland',
    'home': 'FC Energie Cottbus', 'away': 'FC Erzgebirge Aue',
    'channels': ['FCEnergieTV (YouTube)'],
    'sources': [
        {'url': 'https://www.fcenergie.de/testspiele.html', 'name': 'FC Energie Cottbus: offizieller Spieltermin'},
        {'url': 'https://www.niederlausitz-aktuell.de/niederlausitz-aktuell/orte/cottbus/331923/testspiel-in-der-laenderspielpause-energie-cottbus-trifft-auf-aue.html',
         'name': 'Niederlausitz aktuell: bestätigter Vereinslivestream'},
    ],
    'channelLinks': {'FCEnergieTV (YouTube)': 'https://www.youtube.com/@fcenergietv'},
}, {
    'date': '2026-11-15', 'time': '15:00',
    'competition': 'Testspiel (Vereine)', 'country': 'Deutschland',
    'home': 'Hamburger SV', 'away': 'HNK Hajduk Split',
    'channels': ['Sky Sport News', 'Sky Sport Bundesliga', 'Sky Sport (Livestream)'],
    'sources': [
        {'url': 'https://www.hsv.de/news/44-444-tickets-fuer-die-44-vorfreude-auf-hajduk-test',
         'name': 'Hamburger SV: offizieller Spieltermin'},
        {'url': 'https://sport.sky.de/fussball/artikel/bundesliga-testspiele-live-auf-sky-sport/12129058/34089',
         'name': 'Sky Sport: TV- und Streamübertragung ab 14:55 Uhr'},
    ],
    'channelLinks': {
        'Sky Sport (Livestream)': 'https://sport.sky.de/fussball/artikel/bundesliga-testspiele-live-auf-sky-sport/12129058/34089',
    },
}, {
    'date': '2026-11-12', 'time': '14:00',
    'competition': 'Testspiel (Vereine)', 'country': 'Deutschland',
    'home': 'SpVgg Greuther Fürth', 'away': 'Würzburger Kickers',
    'channels': ['Greuther Fürth (YouTube)'],
    'sources': [
        {'url': 'https://www.sgf1903.de/news/profis/testspiel-gegen-wuerzburg',
         'name': 'Greuther Fürth: Anstoß und YouTube-Livestream ab 14 Uhr'},
    ],
    'channelLinks': {'Greuther Fürth (YouTube)': 'https://www.youtube.com/@DasKleeblattFuerth'},
}, {
    'date': '2026-11-16', 'time': '14:00',
    'competition': 'Afrika-Cup-Qualifikation', 'country': 'International',
    'home': 'Sudan', 'away': 'Senegal',
    'channels': ['DAZN 2'],
    'sources': [
        {'url': AFCON_QUALIFIER_SCHEDULE, 'name': 'CAF – offizieller Spielplan der Qualifikation'},
        {'url': 'https://www.prisma.de/tv-programm/Africa-Cup-of-Nations-Qualifikation-2027,58288200', 'name': 'DAZN 2: TV-Programm für Sudan gegen Senegal'},
    ],
}, {
    'date': '2026-11-16', 'time': '16:00',
    'competition': 'Afrika-Cup-Qualifikation', 'country': 'International',
    'home': 'Somalia', 'away': 'Ghana',
    'channels': ['DAZN 2'],
    'sources': [
        {'url': AFCON_QUALIFIER_SCHEDULE, 'name': 'CAF – offizieller Spielplan der Qualifikation'},
        {'url': 'https://www.prisma.de/tv-programm/Africa-Cup-of-Nations-Qualifikation-2027,58288202', 'name': 'DAZN 2: TV-Programm für Somalia gegen Ghana'},
    ],
}, {
    'date': '2026-11-11', 'time': '17:00',
    'competition': "UEFA Women's Europa Cup", 'country': 'International',
    'home': 'Czarni Sosnowiec ♀', 'away': 'SK Brann ♀',
    'channels': ['VG+ Sport (NO)', 'BT.no (NO)'],
    'sources': [
        {'url': 'https://www.brann.no/nyheter/her-er-troppen-som-reiser-til-polen%202026',
         'name': 'SK Brann: Anstoß und Übertragungen auf VG+ und BT.no'},
        {'url': 'https://vglive.vg.no/fotball/event/czarni-sosnowiec-brann/775334',
         'name': 'VG+ Sport: Übertragungsseite'},
    ],
    'channelLinks': {'VG+ Sport (NO)': 'https://vglive.vg.no/fotball/event/czarni-sosnowiec-brann/775334'},
}, {
    'date': '2026-11-11', 'time': '18:00',
    'competition': "UEFA Women's Europa Cup", 'country': 'International',
    'home': 'Brøndby IF ♀', 'away': 'Rosenborg BK ♀',
    'channels': ['VG+ Sport (NO)'],
    'sources': [
        {'url': 'https://www.rbk.no/lag/a-lag-kvinner/import/tournament/uefa-womens-europa-cup-2026/season/fotballsesongen-2026/match/europa-cup-brondby-rosenborg',
         'name': 'Rosenborg: offizieller Anstoß um 18:00 Uhr'},
        {'url': 'https://vglive.vg.no/fotball/event/br%C3%B8ndby-if-rosenborg/775330',
         'name': 'VG+ Sport: Übertragungsseite'},
    ],
    'channelLinks': {'VG+ Sport (NO)': 'https://vglive.vg.no/fotball/event/br%C3%B8ndby-if-rosenborg/775330'},
}, {
    'date': '2026-11-11', 'time': '18:00',
    'competition': "UEFA Women's Europa Cup", 'country': 'International',
    'home': 'Fenerbahçe Istanbul ♀', 'away': 'Real Sociedad ♀',
    'channels': ['TRT Spor (TR)'],
    'sources': [
        {'url': 'https://www.realsociedad.eus/es/noticias/detalle/dos-grandes-citas-por-delante',
         'name': 'Real Sociedad: offizieller Anstoß um 18:00 Uhr MEZ'},
        {'url': 'https://www.sporekrani.com/home/match/497066/2026/11/11/fenerbahce-arsavev-real-sociedad-uefa-kadinlar-avrupa-sampiyonasi-hangi-kanalda',
         'name': 'Spor Ekranı: Übertragung auf TRT Spor'},
        {'url': 'https://www.aspor.com.tr/',
         'name': 'A Spor: TV-Spielplan nennt TRT Spor'},
    ],
}, {
    'date': '2026-11-11', 'time': '19:00',
    'competition': "UEFA Women's Europa Cup", 'country': 'International',
    'home': 'Hammarby IF ♀', 'away': 'Spartak Myjava ♀',
    'channels': ['Sportbladet Play (SE)', 'STVR Šport (SK)'],
    'sources': [
        {'url': 'https://hammarby-if.se/nu-kokar-det-i-bajenland/',
         'name': 'Hammarby: Anstoß um 19:00 Uhr und Sportbladet-Livestream'},
        {'url': 'https://www.stvr.sk/program?date=2026-11-11',
         'name': 'STVR Šport: offizieller Sendeplan'},
    ],
    'channelLinks': {'Sportbladet Play (SE)': 'https://tv.aftonbladet.se/video/408413/europa-cup-hammarby-spartak-myjava',
                     'STVR Šport (SK)': 'https://www.stvr.sk/program?date=2026-11-11'},
}, {
    'date': '2026-11-11', 'time': '19:00',
    'competition': "UEFA Women's Europa Cup", 'country': 'International',
    'home': 'Malmö FF ♀', 'away': 'Ajax Amsterdam ♀',
    'channels': ['MFF Play (SE)'],
    'sources': [
        {'url': 'https://www.mff.se/nyheter/se-malmo-ff-ajax-fc-pa-mff-play-2026-11-09/',
         'name': 'Malmö FF: Anstoß um 19:00 Uhr und MFF-Play-Livestream'},
    ],
    'channelLinks': {'MFF Play (SE)': 'https://mffplay.se/mffplay/watch/malmoe-ff-afc-ajax'},
}, {
    'date': '2026-11-12', 'time': '18:00',
    'competition': "UEFA Women's Europa Cup", 'country': 'International',
    'home': 'SCU Torreense ♀', 'away': 'Sparta Prag ♀',
    'channels': ['ČT sport Plus (CZ)'],
    'sources': [{'url': 'https://www.uefa.com/news-media/news/02ab-2209e8267c40-cadb2ec0869e-1000--uefa-matches-in-portugal-postponed-due-to-storm-charles/',
                 'name': 'UEFA: wegen Sturm Charles auf Donnerstag um 18:00 Uhr MEZ verlegt'},
                {'url': 'https://fortunaligazen.cz/clanek/304-sparta-zabojuje-v-portugalsku-o-postup-do-ctvrtfinale-europa-cupu',
                 'name': 'Fortuna liga: ČT sport Plus überträgt den Ersatztermin live'}],
    'channelLinks': {'ČT sport Plus (CZ)': 'https://sport.ceskatelevize.cz/'},
}, {
    'date': '2026-11-11', 'time': '17:00',
    'competition': 'Première Ligue (Frankreich)', 'country': 'Frankreich',
    'home': 'FC Fleury 91 ♀', 'away': 'FC Toulouse ♀',
    'channels': ['Arkema Première Ligue (YouTube)'],
    'sources': [
        {'url': 'https://www.toulousefc.com/equipes/feminines/resultats-calendrier',
         'name': 'Offizieller Toulouse-Spielplan: Fleury am 11. November 17:00 Uhr'},
        {'url': 'https://www.foottv.fr/equipes/toulouse-feminines',
         'name': 'Bestätigte YouTube-Übertragung am 11. November'},
        {'url': 'https://www.mon-match.com/matchs/fleury-91-f-vs-toulouse-f-24-10-2026',
         'name': 'Weitere Bestätigung der YouTube-Übertragung und neuen Anstoßzeit'},
    ],
}, {
    'date': '2026-11-12', 'time': '11:00',
    'competition': 'Testspiel (Vereine)', 'country': 'Deutschland',
    'home': 'RB Leipzig', 'away': 'FK Mladá Boleslav',
    'channels': ['RB Leipzig (Vereinsstream)'],
    'sources': [
        {'url': 'https://rbleipzig.com/en/news/rb-leipzig-friendly-fk-mlada-boleslav-12-november-2026', 'name': 'RB Leipzig: Anstoß um 11 Uhr und bestätigter Vereinslivestream'},
        {'url': 'https://fkmb.cz/match/1215', 'name': 'FK Mladá Boleslav: offizieller Spieltermin'},
    ],
    'channelLinks': {'RB Leipzig (Vereinsstream)': 'https://rbleipzig.com/en/news/rb-leipzig-friendly-fk-mlada-boleslav-12-november-2026'},
}, {
    'date': '2026-11-12', 'time': '14:00',
    'competition': 'U19-EM-Qualifikation', 'country': 'International',
    'home': 'Deutschland (U19)', 'away': 'Schweden (U19)',
    'channels': ['DFB.TV'],
    'sources': [
        {'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv', 'name': 'DFB: bestätigte Liveübertragung auf DFB.TV'},
        {'url': 'https://datencenter.dfb.de/datencenter/em-qualifikation-1231/2026-2027/2-runde-gruppe-3/deutschland-u-19-m-schweden-u-19-2418434', 'name': 'DFB-Datencenter: Anstoß 14:00 Uhr'},
    ],
    'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/'},
}, {
    'date': '2026-11-13', 'time': '12:30',
    'competition': 'Testspiel (Vereine)', 'country': 'Deutschland',
    'home': 'VfL Bochum', 'away': 'SC Verl',
    'channels': ['VfL Bochum (Vereinsstream)'],
    'sources': [
        {'url': 'https://www.vfl-bochum.de/aktuelles/2026/11/test-gegen-verl-unter-ausschluss-der-oeffentlichkeit/', 'name': 'VfL Bochum: Vereinslivestream angekündigt, YouTube voraussichtlich'},
    ],
    'channelLinks': {'VfL Bochum (Vereinsstream)': 'https://www.vfl-bochum.de/aktuelles/2026/11/test-gegen-verl-unter-ausschluss-der-oeffentlichkeit/'},
}, {
    'date': '2026-11-13', 'time': '13:00',
    'competition': 'Testspiel (Vereine)', 'country': 'Deutschland',
    'home': 'Dynamo Dresden', 'away': 'FK Dukla Prag',
    'channels': ['DynamoTV (YouTube)'],
    'sources': [
        {'url': 'https://www.dynamo-dresden.de/aktuelles/news/profis/testspiel-gegen-dukla-prag-angesetzt/', 'name': 'Dynamo Dresden: bestätigter Livestream auf dem Vereinskanal'},
    ],
    'channelLinks': {'DynamoTV (YouTube)': 'https://www.youtube.com/channel/UCTRY6TKbFpRuPvAIDJVKuaA'},
}, {
    'date': '2026-11-14', 'time': '11:00',
    'competition': 'U17-EM-Qualifikation', 'country': 'International',
    'home': 'Deutschland (U17)', 'away': 'Litauen (U17)',
    'channels': ['DFB.TV', 'DAZN'],
    'sources': [
        {'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv', 'name': 'DFB: bestätigte Liveübertragung auf DFB.TV'},
        {'url': 'https://www.dfb.de/maenner/nationalmannschaften/u-17/spiele-und-termine', 'name': 'DFB: Anstoß um 11:00 Uhr'},
        {'url': 'https://www.livesoccertv.com/de/teams/germany/germany-u17/', 'name': 'TV-Programm: DAZN Deutschland, Österreich und Schweiz'},
    ],
    'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/'},
}, {
    'date': '2026-11-17', 'time': '11:00',
    'competition': 'U17-EM-Qualifikation', 'country': 'International',
    'home': 'Nordirland (U17)', 'away': 'Deutschland (U17)',
    'channels': ['DFB.TV', 'DFB.TV+', 'DAZN'],
    'sources': [
        {'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv', 'name': 'DFB: bestätigte Liveübertragung und Empfang über DFB.TV+'},
        {'url': 'https://www.dfb.de/maenner/nationalmannschaften/u-17/spiele-und-termine', 'name': 'DFB: EM-Qualifikation, Anstoß um 11:00 Uhr'},
        {'url': 'https://www.livesoccertv.com/de/teams/germany/germany-u17/', 'name': 'TV-Programm: DAZN Deutschland, Österreich und Schweiz'},
    ],
    'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/', 'DFB.TV+': 'https://watch.dfbtvplus.de/'},
}, {
    'date': '2026-11-14', 'time': '18:00',
    'competition': 'U19-EM-Qualifikation', 'country': 'International',
    'home': 'Portugal (U19)', 'away': 'Deutschland (U19)',
    'channels': ['DFB.TV'],
    'sources': [
        {'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv', 'name': 'DFB: bestätigte Liveübertragung auf DFB.TV'},
        {'url': 'https://datencenter.dfb.de/competitions/em-qualifikation-1231/seasons/2026-2027/teams/deutschland-u-19-m', 'name': 'DFB-Datencenter: Anstoß 18:00 Uhr'},
    ],
    'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/'},
}, {
    'date': '2026-11-17', 'time': '16:00',
    'competition': 'U19-EM-Qualifikation', 'country': 'International',
    'home': 'Litauen (U19)', 'away': 'Deutschland (U19)',
    'channels': ['DFB.TV', 'DFB.TV+'],
    'sources': [
        {'url': 'https://www.dfb.de/news/klopp-pk-und-u-teams-live-das-laeuft-diese-woche-auf-dfbtv', 'name': 'DFB: bestätigte Liveübertragung und Empfang über DFB.TV+'},
        {'url': 'https://www.dfb.de/maenner/nationalmannschaften/u-19/spiele-und-termine', 'name': 'DFB: EM-Qualifikation, Anstoß um 16:00 Uhr'},
    ],
    'channelLinks': {'DFB.TV': 'https://watch.dfbtvplus.de/', 'DFB.TV+': 'https://watch.dfbtvplus.de/'},
}, {
    'date': '2026-11-11', 'time': '14:00',
    'competition': 'Länderspiel (U16)', 'country': 'International',
    'home': 'Tschechien (U16)', 'away': 'Österreich (U16)',
    'channels': ['ÖFB TV (AT)'],
    'sources': [
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/MU16-CZEAUT-11112026-Kader', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-11', 'time': '18:00',
    'competition': 'U19-EM-Qualifikation', 'country': 'International',
    'home': 'Österreich (U19)', 'away': 'Belarus (U19)',
    'channels': ['ÖFB TV (AT)'],
    'sources': [
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/MU19-AUTBLR-11112026-Kader', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-13', 'time': '18:00',
    'competition': 'Frauen-Bundesliga (Österreich)', 'country': 'Österreich',
    'home': 'SK Sturm Graz ♀', 'away': 'First Vienna FC 1894 ♀',
    'channels': ['ORF SPORT+ (AT)'],
    'sources': [
        {'url': 'https://www.oefb.at/oefb/News/AFBL-26-27-Runde-13-Vorschau', 'name': 'ÖFB: offizielle Spieltagsvorschau und Liveübertragung'},
        {'url': 'https://tv.orf.at/program/orfs/livefussba1788.html', 'name': 'ORF SPORT+: bestätigte Liveübertragung'},
        {'url': 'https://sksturm.at/t/frauen/spielplan', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ORF SPORT+ (AT)': 'https://tv.orf.at/program/orfs/livefussba1788.html'},
}, {
    'date': '2026-11-14', 'time': '12:00',
    'competition': 'Länderspiel (U16)', 'country': 'International',
    'home': 'Österreich (U16)', 'away': 'Tschechien (U16)',
    'channels': ['ÖFB TV (AT)'],
    'sources': [
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/MU16-CZEAUT-11112026-Kader', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-14', 'time': '14:00',
    'competition': 'Frauen-Bundesliga (Österreich)', 'country': 'Österreich',
    'home': 'FC Blau-Weiß Linz/Kleinmünchen ♀', 'away': 'SpG Südburgenland / TSV Hartberg ♀',
    'channels': ['ÖFB TV (AT)', 'LAOLA1 (Livestream)'],
    'sources': [
        {'url': 'https://www.oefb.at/oefb/News/AFBL-26-27-Runde-13-Vorschau', 'name': 'ÖFB: offizielle Spieltagsvorschau und Liveübertragung'},
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/AFBL-Spielplan-2026-27-News', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-14', 'time': '14:00',
    'competition': 'Frauen-Bundesliga (Österreich)', 'country': 'Österreich',
    'home': 'SKN St. Pölten ♀', 'away': 'LASK ♀',
    'channels': ['ÖFB TV (AT)', 'LAOLA1 (Livestream)'],
    'sources': [
        {'url': 'https://www.oefb.at/oefb/News/AFBL-26-27-Runde-13-Vorschau', 'name': 'ÖFB: offizielle Spieltagsvorschau und Liveübertragung'},
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/AFBL-Spielplan-2026-27-News', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-14', 'time': '18:00',
    'competition': 'U19-EM-Qualifikation', 'country': 'International',
    'home': 'Österreich (U19)', 'away': 'Slowenien (U19)',
    'channels': ['ÖFB TV (AT)'],
    'sources': [
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/MU19-AUTBLR-11112026-Kader', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-15', 'time': '11:00',
    'competition': 'Frauen-Bundesliga (Österreich)', 'country': 'Österreich',
    'home': 'SCR Altach ♀', 'away': 'SK Rapid ♀',
    'channels': ['ÖFB TV (AT)', 'LAOLA1 (Livestream)'],
    'sources': [
        {'url': 'https://www.oefb.at/oefb/News/AFBL-26-27-Runde-13-Vorschau', 'name': 'ÖFB: offizielle Spieltagsvorschau und Liveübertragung'},
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/News/AFBL-Spielplan-2026-27-News', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-15', 'time': '15:00',
    'competition': '2. Frauen-Bundesliga (Österreich)', 'country': 'Österreich',
    'home': 'FC Wacker Innsbruck ♀', 'away': 'SPG SV Zaunergroup Wallern/Krenglbach ♀',
    'channels': ['ÖFB TV (AT)'],
    'sources': [
        {'url': 'https://www.oefb.tv/de/live', 'name': 'ÖFB TV: offizieller Livestream-Spielplan'},
        {'url': 'https://www.oefb.at/oefb/Bewerbe/Frauen/2-Frauen-Bundesliga', 'name': 'Offizieller Spielplan'},
    ],
    'channelLinks': {'ÖFB TV (AT)': 'https://www.oefb.tv/de/live'},
}, {
    'date': '2026-11-09', 'time': '18:15',
    'competition': 'Baller League UK', 'country': 'England',
    'home': 'Toma FC', 'away': 'N5 FC',
    'channels': ['Baller League UK (YouTube)'],
    'sources': [
        {'url': 'https://ballerleague.uk/en/game/238', 'name': 'Baller League UK: offizielle Ansetzung (in Berliner Zeit umgerechnet)'},
        {'url': 'https://ballerleague.uk/en', 'name': 'Baller League UK: YouTube-Livestream des 5. Spieltags'},
    ],
    'channelLinks': {'Baller League UK (YouTube)': 'https://www.youtube.com/watch?v=ksD12WtlRv0'},
}, {
    'date': '2026-11-09', 'time': '19:05',
    'competition': 'Baller League UK', 'country': 'England',
    'home': 'Prime FC', 'away': 'P17 FC',
    'channels': ['Baller League UK (YouTube)'],
    'sources': [
        {'url': 'https://ballerleague.uk/en/game/239', 'name': 'Baller League UK: offizielle Ansetzung (in Berliner Zeit umgerechnet)'},
        {'url': 'https://ballerleague.uk/en', 'name': 'Baller League UK: YouTube-Livestream des 5. Spieltags'},
    ],
    'channelLinks': {'Baller League UK (YouTube)': 'https://www.youtube.com/watch?v=ksD12WtlRv0'},
}, {
    'date': '2026-11-09', 'time': '20:00',
    'competition': 'Baller League UK', 'country': 'England',
    'home': 'Clutch FC', 'away': 'Gold Devils',
    'channels': ['Baller League UK (YouTube)'],
    'sources': [
        {'url': 'https://ballerleague.uk/en/game/240', 'name': 'Baller League UK: offizielle Ansetzung (in Berliner Zeit umgerechnet)'},
        {'url': 'https://ballerleague.uk/en', 'name': 'Baller League UK: YouTube-Livestream des 5. Spieltags'},
    ],
    'channelLinks': {'Baller League UK (YouTube)': 'https://www.youtube.com/watch?v=ksD12WtlRv0'},
}, {
    'date': '2026-11-09', 'time': '21:05',
    'competition': 'Baller League UK', 'country': 'England',
    'home': 'Deportrio', 'away': 'VZN FC',
    'channels': ['Baller League UK (YouTube)'],
    'sources': [
        {'url': 'https://ballerleague.uk/en/game/241', 'name': 'Baller League UK: offizielle Ansetzung (in Berliner Zeit umgerechnet)'},
        {'url': 'https://ballerleague.uk/en', 'name': 'Baller League UK: YouTube-Livestream des 5. Spieltags'},
    ],
    'channelLinks': {'Baller League UK (YouTube)': 'https://www.youtube.com/watch?v=ksD12WtlRv0'},
}, {
    'date': '2026-11-09', 'time': '22:00',
    'competition': 'Baller League UK', 'country': 'England',
    'home': 'NDL FC', 'away': 'RTG FC',
    'channels': ['Baller League UK (YouTube)'],
    'sources': [
        {'url': 'https://ballerleague.uk/en/game/242', 'name': 'Baller League UK: offizielle Ansetzung (in Berliner Zeit umgerechnet)'},
        {'url': 'https://ballerleague.uk/en', 'name': 'Baller League UK: YouTube-Livestream des 5. Spieltags'},
    ],
    'channelLinks': {'Baller League UK (YouTube)': 'https://www.youtube.com/watch?v=ksD12WtlRv0'},
}, {
    'date': '2026-11-09', 'time': '22:50',
    'competition': 'Baller League UK', 'country': 'England',
    'home': 'SDS FC', 'away': 'Wembley Rangers',
    'channels': ['Baller League UK (YouTube)'],
    'sources': [
        {'url': 'https://ballerleague.uk/en/game/243', 'name': 'Baller League UK: offizielle Ansetzung (in Berliner Zeit umgerechnet)'},
        {'url': 'https://ballerleague.uk/en', 'name': 'Baller League UK: YouTube-Livestream des 5. Spieltags'},
    ],
    'channelLinks': {'Baller League UK (YouTube)': 'https://www.youtube.com/watch?v=ksD12WtlRv0'},
}]


AUSTRIAN_WOMEN_COMPETITION = 'Frauen-Bundesliga (Österreich)'
AUSTRIAN_WOMEN_TEAM_NAMES = {
    'FC Blau Weiß Linz/Union Kleinmünchen ♀': 'FC Blau-Weiß Linz/Kleinmünchen ♀',
    'SpG Südburgenland/TSV Hartberg ♀': 'SpG Südburgenland / TSV Hartberg ♀',
    'Linzer ASK ♀': 'LASK ♀',
    'SK Rapid Wien ♀': 'SK Rapid ♀',
}
POSTPONED_FIXTURES = {
    # https://www.firstviennafc.at/news/2026-12-03/vienna-auswaertsspiel-in-kapfenberg-abgesagt.html
    # https://sport.orf.at/stories/3165781/
    # Unplayable pitch; no replacement date confirmed. Ignore stale TV listings.
    ('2026-12-04', 'https://fussballgucken.info/match/199225/2-liga-oesterreich/ksv-1919-first-vienna-fc-1894'),
    # https://www.vfb-oldenburg.de/artikel/117101/pokalspiel-faellt-aus
    # Date-scoped exclusion: the replacement date has not been announced.
    ('2026-12-02', 'https://fussballgucken.info/match/198724/landespokal-niederrhein/vfb-oldenburg-tsv-havelse'),
    ('2026-12-02', 'https://fussballgucken.info/match/198724/landespokal-niedersachsen/vfb-oldenburg-tsv-havelse'),
    # https://www.fussball.de/spiel/eimsbuetteler-tv-fc-eintracht-norderstedt/-/spiel/031D409KTO000000VS5489BTVUS470OH
    ('2026-11-28', 'https://fussballgucken.info/match/198738/regionalliga-nord/eimsbuetteler-tv-eintracht-norderstedt'),
    # https://weiche-liga.de/
    ('2026-11-28', 'https://fussballgucken.info/match/198740/regionalliga-nord/sc-weiche-flensburg-hsc-hannover'),
    # https://www.fussball.de/spiel/sv-atlas-delmenhorst-ssv-jeddeloh/-/spiel/031D409KJ0000000VS5489BTVUS470OH
    ('2026-11-28', 'https://fussballgucken.info/match/198734/regionalliga-nord/sv-atlas-delmenhorst-ssv-jeddeloh-ii'),
    # https://vfb-luebeck.de/spiel-beim-bremer-sv-witterungsbedingt-abgesagt/
    ('2026-11-29', 'https://fussballgucken.info/match/198737/regionalliga-nord/bremer-sv-vfb-luebeck'),
    # https://www.fussball.de/spiel/fc-st-pauli-ii-hannover-96-ii-u23/-/spiel/031D409L0C000000VS5489BTVUS470OH
    ('2026-11-29', 'https://fussballgucken.info/match/198739/regionalliga-nord/fc-st-pauli-ii-hannover-96-ii'),
    # https://www.fussball.de/spiel/sv-drochtersen-assel-hamburger-sv-ii/-/spiel/031D409L64000000VS5489BTVUS470OH
    ('2026-11-29', 'https://fussballgucken.info/match/198741/regionalliga-nord/sv-drochtersen-assel-hamburger-sv-ii'),

    # https://www.fussball.de/spiel/rsv-eintracht-1949-bfc-preussen/-/spiel/031DEIC870000000VS5489BUVUR5FS5A
    ('2026-11-28', 'https://fussballgucken.info/match/197287/regionalliga-nordost/rsv-eintracht-1949-bfc-preussen'),
    # https://hfv-online.de/regionalliga-suedwest-steinbach-spiel-abgesagt/
    ('2026-11-28', 'https://fussballgucken.info/match/198233/regionalliga-suedwest/tsv-steinbach-haiger-sv-sandhausen'),
    # https://wdfv.de/der-wdfv/aktuelles/1210/herren-regionalliga-west-spielabsage
    ('2026-11-28', 'https://fussballgucken.info/match/199073/regionalliga-west/sg-wattenscheid-09-bergisch-gladbach-09'),
    # https://wdfv.de/der-wdfv/aktuelles/1207/herren-regionalliga-west-spielabsage
    ('2026-11-28', 'https://fussballgucken.info/match/199074/regionalliga-west/sc-wiedenbrueck-2000-1-fc-koeln-ii'),
    # https://wdfv.de/der-wdfv/aktuelles/1208/herren-regionalliga-west-spielabsage
    ('2026-11-28', 'https://fussballgucken.info/match/199076/regionalliga-west/fc-guetersloh-sportfreunde-lotte'),
    # https://www.fsv-schoeningen.com/vorbericht/116873/spielabsage
    ('2026-11-28', 'https://fussballgucken.info/match/198735/regionalliga-nord/fsv-schoeningen-sv-werder-bremen-ii'),
    # https://www.vfb-oldenburg.de/artikel/116933/heimspiel-faellt-aus
    ('2026-11-28', 'https://fussballgucken.info/match/198742/regionalliga-nord/vfb-oldenburg-sv-todesfelde'),
    # https://wdfv.de/der-wdfv/aktuelles/1203/herren-regionalliga-west-spielabsage
    ('2026-11-28', 'https://fussballgucken.info/match/199077/regionalliga-west/sv-roedinghausen-borussia-moenchengladbach-ii'),
    # Official cancellations override stale broadcaster/day-plan listings.
    # https://www.fc-erzgebirge.de/neues/2026/spiel-bei-altglienicke-abgesagt
    ('2026-11-28', 'https://fussballgucken.info/match/197285/regionalliga-nordost/vsg-altglienicke-erzgebirge-aue'),
    # https://www.fc-carlzeiss-jena.de/news/club-profis/details/spiel-in-zwickau-wird-abgesagt.html.html
    ('2026-11-29', 'https://fussballgucken.info/match/197284/regionalliga-nordost/fsv-zwickau-carl-zeiss-jena'),
    # ÖFB round 13 preview: https://www.oefb.at/oefb/News/AFBL-26-27-Runde-13-Vorschau
    ('2026-11-14', 'https://fussballgucken.info/match/198554/oefb-frauen-bundesliga/'
     'red-bull-salzburg-frauen-fk-austria-wien-frauen'),
}


# FIFA schedule v8, 12 November. Qatar is two hours ahead of Europe/Berlin.
U17_BROADCAST_SOURCES = [{'url': 'https://files.figc.it/version/c%3ANWU5M2Q1NzUtZGFlYS00%3AMjFjODc3ZGQtYjVhMi00/fu17wc2026%20match%20schedule_v8_12112026.pdf',
  'name': 'FIFA – offizieller U17-WM-Spielplan, Zeiten nach Europe/Berlin umgerechnet'},
 {'url': 'https://www.dazn.com/de-DE/help/articles/36029102113053-fifa-auf-dazn-alles-was-du-wissen-musst',
  'name': 'DAZN Deutschland – FIFA+ und U17-Weltmeisterschaft'},
 {'url': 'https://tickets.fifa.com/organisation/media-releases/fifa-plus-dazn-global-home-of-football',
  'name': 'FIFA – bestätigte FIFA+ Übertragung der U17-WM 2026 auf DAZN'}]

VERIFIED_ADDITIONAL_FIXTURES += [
    dict(date=date, time=time, competition="U17-WM", country="International",
         home=home, away=away, channels=["DAZN", "FIFA+"], sources=U17_BROADCAST_SOURCES)
    for date, time, home, away in [
        ('2026-11-23', '14:00', 'Usbekistan (U17)', 'Jamaika (U17)'),
        ('2026-11-23', '16:00', 'Marokko (U17)', 'China (U17)'),
        ('2026-11-23', '15:30', 'Italien (U17)', 'Elfenbeinküste (U17)'),
        ('2026-11-23', '13:30', 'Spanien (U17)', 'Fidschi (U17)'),
        ('2026-11-23', '14:30', 'Senegal (U17)', 'Kuba (U17)'),
        ('2026-11-23', '16:30', 'Mali (U17)', 'Belgien (U17)'),
        ('2026-11-23', '16:30', 'Vietnam (U17)', 'Neuseeland (U17)'),
        ('2026-11-23', '13:30', 'Tadschikistan (U17)', 'Kroatien (U17)'),
        ('2026-11-24', '14:00', 'Japan (U17)', 'Serbien (U17)'),
        ('2026-11-24', '16:00', 'Brasilien (U17)', 'Tansania (U17)'),
        ('2026-11-24', '15:30', 'Dominikanische Republik (U17)', 'Chile (U17)'),
        ('2026-11-24', '13:30', 'Costa Rica (U17)', 'Irland (U17)'),
        ('2026-11-24', '14:30', 'Mexiko (U17)', 'Kamerun (U17)'),
        ('2026-11-24', '16:30', 'Algerien (U17)', 'Montenegro (U17)'),
        ('2026-11-24', '16:30', 'Honduras (U17)', 'Kolumbien (U17)'),
        ('2026-11-24', '13:30', 'Venezuela (U17)', 'Rumänien (U17)'),
        ('2026-11-25', '14:30', 'Haiti (U17)', 'Saudi Arabien (U17)'),
        ('2026-11-25', '15:30', 'Griechenland (U17)', 'Katar (U17)'),
        ('2026-11-25', '15:30', 'Panama (U17)', 'Ägypten (U17)'),
        ('2026-11-25', '13:30', 'Ecuador (U17)', 'Südkorea (U17)'),
        ('2026-11-25', '14:30', 'Uruguay (U17)', 'Frankreich (U17)'),
        ('2026-11-25', '16:30', 'Dänemark (U17)', 'Argentinien (U17)'),
        ('2026-11-25', '16:30', 'Australien (U17)', 'Mosambik (U17)'),
        ('2026-11-25', '13:30', 'Uganda (U17)', 'Neukaledonien (U17)'),
        ('2026-11-26', '15:00', 'Jamaika (U17)', 'Elfenbeinküste (U17)'),
        ('2026-11-26', '16:00', 'Marokko (U17)', 'Spanien (U17)'),
        ('2026-11-26', '16:00', 'China (U17)', 'Fidschi (U17)'),
        ('2026-11-26', '14:00', 'Neuseeland (U17)', 'Belgien (U17)'),
        ('2026-11-26', '15:00', 'Usbekistan (U17)', 'Italien (U17)'),
        ('2026-11-26', '17:00', 'Tadschikistan (U17)', 'Senegal (U17)'),
        ('2026-11-26', '17:00', 'Kroatien (U17)', 'Kuba (U17)'),
        ('2026-11-26', '14:00', 'Vietnam (U17)', 'Mali (U17)'),
    ]
]


TEAM_NAME_ALIASES = {
    "Wrexham A.F.C.": "AFC Wrexham",
    "Paris St. Germain": "Paris Saint-Germain",
    "Reddis": "Reus FC Reddis",
}


def fixture_key(fixture):
    def team_key(name):
        name = TEAM_NAME_ALIASES.get(name, name)
        normalized = ''.join(c for c in unicodedata.normalize('NFKD', name.casefold())
                             if not unicodedata.combining(c))
        if normalized == 'fc erzgebirge aue':
            return 'erzgebirge aue'
        return normalized.removeprefix('fk ').removeprefix('hnk ')
    return fixture['date'], team_key(fixture['home']), team_key(fixture['away'])


def fetch(url):
    cache = Path(os.environ['SPIELTAG_SOURCE_CACHE']) / (hashlib.sha256(url.encode()).hexdigest()+'.html') if os.environ.get('SPIELTAG_SOURCE_CACHE') else None
    if cache and cache.exists(): return BeautifulSoup(cache.read_text(), 'html.parser')
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=30, headers={'User-Agent': 'SpieltagAktuell/1.0 (+https://spieltagaktuell.de/datenquellen/)'})
            response.raise_for_status()
            break
        except requests.RequestException:
            if attempt == 2: raise
            time.sleep(2 ** attempt)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(response.text)
    return BeautifulSoup(response.text, 'html.parser')


def channels_from(element):
    result = []
    for a in element.select('a[href^="/sender/"]'):
        label = a.get_text(' ', strip=True)
        # The radio icon belongs to the coverage box heading, not its list items.
        box = a.find_parent(class_='box')
        heading = box.find(['h2', 'h3', 'h4']) if box else None
        if heading and (heading.select_one('.fg-icon-radio') or re.search(r'Radio|Hörfunk|Audio', heading.get_text(' ', strip=True), re.I)):
            continue
        if AUDIO_RX.search(label):
            continue
        label = re.sub(r' HD$', '', label)
        if label.startswith('Sky Go') or label == 'Sky Stream': continue
        if label.startswith('WOW'):
            label = 'WOW (AT)' if 'Austria' in label else 'WOW'
        if label.startswith('Sky (Schweiz)'): label = 'Sky (CH)'
        if label.startswith('Swisscom'): label = 'blue Sport (CH)'
        if label == 'Canal+ (via Blue Sport)': label = 'Canal+ (via blue Sport, CH)'
        if label.startswith('DFB.TV') and not label.startswith('DFB.TV+'): label = 'DFB.TV'
        if label.casefold().replace("’", "'").startswith("l'équipe live foot"):
            label = "L'Équipe Live Foot (FR)"
        elif label.casefold().replace("’", "'").startswith("l'équipe"):
            label = "L'Équipe (FR)"
        if label in {'20', '20 (Mediaset)', '20 (Livestream)'}:
            label = 'Mediaset Infinity (IT)' if label.endswith('(Livestream)') else 'Canale 20 (IT)'
        elif label in {'TV8', 'Cielo'}:
            label += ' (IT)'
        elif label in {'TV8 (Livestream)', 'Cielo (Livestream)'}:
            label = label.replace(' (Livestream)', ' (IT, Livestream)')
        if a.get('href') == '/sender/canal-plus': label = 'CANAL+ (AT)'
        elif a.get('href') == '/sender/canal-plus-livestream': label = 'CANAL+ (AT, Livestream)'
        if label.startswith('DAZN'): label = DAZN_REGION_LABELS.get(label, 'DAZN')
        elif label.startswith('MagentaSport'): label = 'MagentaSport'
        elif label.startswith('OneFootball'): label = 'OneFootball'
        elif label.startswith('Disney+'): label = 'Disney+'
        elif label.startswith('Apple TV'): label = 'Apple TV'
        elif label.startswith('FIFA+'): label = 'FIFA+'
        elif label.startswith('Sportdigital+'): label = 'Sportdigital+'
        elif label.startswith('blue Sport'): label = 'blue Sport (CH)'
        elif label.startswith('blue Zoom'): label = 'blue Zoom (CH)'
        elif label in {'ÖFB TV', 'ÖFB TV (via ÖFB App)'}: label = 'ÖFB TV (AT)'
        elif label in {'TRT 1', 'TRT Spor'}: label += ' (TR)'
        elif label in {'TRT 1 (Livestream)', 'TRT Spor (Livestream)'}:
            label = label.replace(' (Livestream)', ' (TR, Livestream)')
        elif label.lower() == 'orf sport+': label = 'ORF SPORT+ (AT)'
        elif label.startswith(('ORF', 'Sky Sport Austria')) or '(Austria)' in label:
            label = re.sub(r' \(.*$', '', label) + ' (AT)'
        elif label.startswith(('SRF', 'RTS', 'RSI')):
            label = re.sub(r' \(.*$', '', label) + ' (CH)'
        elif label.startswith('Sky Go'): continue
        elif re.search(r'\((?:App|Amazon|Android|Apple|Chromecast|Huawei|Smart|Sat|Set-Top|PlayStation|Xbox)', label): continue
        if label and label not in result: result.append(label)
    return result


def groups_for(channels):
    groups = []
    for c in channels:
        if c in {'skysport.de', 'Sky Sport (YouTube)'}:
            group = 'sky'
            if 'free' not in groups: groups.append('free')
        elif 'DAZN' in c and c not in DAZN_REGION_LINKS: group = 'dazn'
        elif re.search(r'Sky|WOW', c, re.I) and not re.search(r'\((?:AT|CH)(?:,|\))', c): group = 'sky'
        elif 'Prime' in c: group = 'prime'
        elif c in {'SAT.1', 'SAT.1 (Joyn)', 'NITRO', 'Pluto TV', 'DynamoTV (YouTube)', 'Greuther Fürth (YouTube)', 'HSV (YouTube)', 'FCEnergieTV (YouTube)', 'Baller League UK (YouTube)'}: group = 'free'
        # Only explicit German public/free services, never infer from OneFootball.
        elif re.match(r'^(?:ARD|Das Erste|ZDF|BR24|BR \(|WDR|NDR|MDR|SWR|RBB|rbb|hr |[Ss][Pp][Oo][Rr][Tt]1$|RTL$|FIFA\+)', c): group = 'free'
        else: group = 'other'
        if group not in groups: groups.append(group)
    return groups


def read_day(date):
    url = f'{BASE}/fussball-heute?date={date}'
    try:
        soup = fetch(url)
    except requests.HTTPError as exc:
        # Never interpret a source failure as an empty day. Only a researched
        # date may use its live weekly schedule, with an exact range check.
        evidence = VERIFIED_EMPTY_DAYS.get(date)
        if exc.response is None or exc.response.status_code != 404 or not evidence:
            raise
        week = fetch(evidence['url'])
        start = dt.date.fromisoformat(evidence['weekStart'])
        expected = {(start + dt.timedelta(days=i)).strftime('date-%Y%m%d') for i in range(7)}
        active = week.select_one(f'a.active[href="/fussball-alle-termine?date={start.isoformat()}#carousel"]')
        headings = {node.get('id') for node in week.select('#matchtable [id^="date-"]')}
        if not active or not headings or not headings.issubset(expected) or 'date-' + date.replace('-', '') in headings:
            raise ValueError(f'{date}: weekly schedule does not confirm the researched empty day')
        print(f'{date}: confirmed empty by live weekly schedule: {evidence["url"]}', flush=True)
        return []
    heading = soup.select_one('#date-' + date.replace('-', ''))
    if not heading:
        raise ValueError(f'{date}: source returned no matching date section')
    def parse_item(item):
        home, away = item.select_one('.team-home'), item.select_one('.team-guest')
        if not home or not away: return None
        # Cancellation badges override stale detail-page broadcast providers.
        if item.select_one('.item-coverage a[href="/abgesagte-verschobene-spiele"]'):
            return None
        competition = item.select_one('.meta-competition').get_text(' ', strip=True)
        if re.search(r'Icon League', competition, re.I): return None
        time = item.select_one('.meta-time').get_text(strip=True)
        if not re.fullmatch(r'\d{2}:\d{2}', time): raise ValueError(f'{date}: invalid time')
        link = item.select_one('a[href^="/match/"]')
        match_url = urljoin(BASE, link['href'])
        if (date, match_url) in POSTPONED_FIXTURES:
            return None
        home_name = home.get_text(' ', strip=True)
        away_name = away.get_text(' ', strip=True)
        # Official bracket roles describe the final without guessing either club.
        if match_url == 'https://fussballgucken.info/match/200364/saudi-super-cup/n-n-n-n':
            if home_name == 'N.N.': home_name = 'Sieger Halbfinale 1'
            if away_name == 'N.N.': away_name = 'Sieger Halbfinale 2'
        if competition == 'ÖFB Frauen Bundesliga':
            competition = AUSTRIAN_WOMEN_COMPETITION
            home_name = AUSTRIAN_WOMEN_TEAM_NAMES.get(home_name, home_name)
            away_name = AUSTRIAN_WOMEN_TEAM_NAMES.get(away_name, away_name)
        competition_override = VERIFIED_COMPETITIONS.get((date, match_url))
        if any((date, home_name, away_name) == (d, h, a)
               for d, _time, h, a in WOMENS_PLAYOFF_FIXTURES):
            competition_override = ('WM-Qualifikation (Frauen, Playoffs)', WOMENS_PLAYOFF_SOURCES[0]['url'])
        if competition_override:
            competition = competition_override[0]
        afcon_qualifier = competition == 'Afrika-Cup' and '2026-11-12' <= date <= '2026-11-17'
        if afcon_qualifier:
            competition = 'Afrika-Cup-Qualifikation'
        researched = VERIFIED_BROADCASTS.get((date, match_url))
        try:
            detail = fetch(match_url)
        except requests.HTTPError as exc:
            # Only explicitly researched fixtures may survive a removed detail page.
            if exc.response is None or exc.response.status_code != 404 or not (researched and researched.get('allowMissingDetail')):
                raise
            print(f'{date}: using independently verified video coverage for removed detail: {match_url}', flush=True)
            detail = None
        expected_date = dt.date.fromisoformat(date).strftime('%d.%m.%Y')
        if detail is not None and (not detail.h1 or expected_date not in detail.h1.get_text(' ', strip=True)):
            raise ValueError(f'{date}: wrong date on match detail: {match_url}')
        coverage = detail.select('.list-coverage') if detail is not None else []
        channels = list(dict.fromkeys(c for section in coverage for c in channels_from(section)))
        excluded = EXCLUDED_BROADCASTS.get((date, match_url), ())
        channels = [c for c in channels if c not in excluded]
        researched = VERIFIED_BROADCASTS.get((date, match_url))
        if researched:
            home_name = researched.get('home', home_name)
            away_name = researched.get('away', away_name)
            channels = list(dict.fromkeys(
                [c for c in channels if 'unbekannt' not in c.lower()]
                + researched['channels']))
        if not channels:
            print(f'{date}: skipping entry without confirmed video broadcast: {match_url}', flush=True)
            return None
        kickoff = VERIFIED_KICKOFFS.get(match_url)
        fixture_date = kickoff[0] if kickoff else date
        if kickoff:
            time = kickoff[1]
        # Sachsenpokal: BSC Freiberg, not the Southwest club SGV Freiberg.
        if (date, match_url) == ('2026-11-14', 'https://fussballgucken.info/match/197298/landespokal-sachsen/sgv-freiberg-sg-taucha-99'):
            home_name = 'BSC Freiberg'
        flag = item.select_one('.meta-flag a')
        country = flag.get('title', '').removeprefix('Länderseite ').strip() if flag else 'International'
        channel_links = {c: DAZN_REGION_LINKS[c] for c in channels if c in DAZN_REGION_LINKS}
        if researched:
            channel_links.update(researched.get('channelLinks', {}))
        groups = groups_for(channels)
        if researched and researched.get('freeChannels', set()).intersection(channels) and 'free' not in groups:
            groups.append('free')
        return dict(date=fixture_date, time=time, competition=competition, country=country or 'International',
                         home=home_name, away=away_name,
                         channels=channels, groups=groups,
                         sources=[{'url':url,'name':f'fußballgucken.info – Tagesplan {date}'},
                                  {'url':match_url,'name':'Übertragungsdetails'}]
                                 + ([{'url':kickoff[2], 'name':'Offizielle Anstoßzeit (Europe/Berlin)'}]
                                    if kickoff else [])
                                 + ([{'url':AFCON_QUALIFIER_SCHEDULE, 'name':'CAF – offizieller Spielplan der Qualifikation'}]
                                    if afcon_qualifier and (not kickoff or kickoff[2] != AFCON_QUALIFIER_SCHEDULE) else [])
                                 + ([{'url':competition_override[1], 'name':'Offizielle Wettbewerbszuordnung'}]
                                    if competition_override else [])
                                 + ([{'url':researched['url'], 'name':researched['name']}]
                                    + researched.get('additionalSources', []) if researched else []),
                         verifiedAt=dt.datetime.now(dt.timezone.utc).isoformat(),
                         **({'timeUnconfirmed': True} if not kickoff and re.search(r'Anstoß.*(?:nicht fixiert|offen|unbekannt)', item.get_text(' ', strip=True), re.I) else {}),
                         **({'channelLinks': channel_links} if channel_links else {}))
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = [g for g in pool.map(parse_item, soup.select('.item.game')) if g]
    if not rows: raise ValueError(f'{date}: empty source; retaining existing dataset')
    print(f'{date}: {len(rows)} games', flush=True)
    return rows



# FIFA confirms every match of the nine-game preliminary phase on FIFA+/DAZN.
# Current UTC fixture/TV listings take precedence over the PDF local-time label.
WOMENS_PLAYOFF_FIXTURES = [('2026-11-28', '15:00', 'Taiwan ♀', 'Südafrika ♀'), ('2026-11-28', '17:30', 'Usbekistan ♀', 'Papua-Neuguinea ♀'), ('2026-11-28', '20:00', 'Ghana ♀', 'Ecuador ♀'), ('2026-12-01', '15:00', 'Papua-Neuguinea ♀', 'Taiwan ♀'), ('2026-12-01', '17:30', 'Usbekistan ♀', 'Ghana ♀'), ('2026-12-01', '20:00', 'Südafrika ♀', 'Ecuador ♀'), ('2026-12-05', '18:00', 'Südafrika ♀', 'Usbekistan ♀'), ('2026-12-05', '18:00', 'Taiwan ♀', 'Ecuador ♀'), ('2026-12-05', '18:00', 'Papua-Neuguinea ♀', 'Ghana ♀')]
WOMENS_PLAYOFF_SOURCES = [{'url': 'https://www.fifa.com/en/tournaments/womens/womensworldcup/brazil-2027/qualifiers/play-off-tournament/articles/play-off-tournament-matchday-one-preview', 'name': 'FIFA: alle Spiele der Playoff-Vorrunde live auf FIFA+/DAZN'}, {'url': 'https://www.dazn.com/de-DE/help/articles/36029102113053-fifa-auf-dazn-alles-was-du-wissen-musst', 'name': 'DAZN Deutschland: FIFA+ kostenlos nach Registrierung'}, {'url': 'https://digitalhub.fifa.com/asset/f43e2903-5610-4a24-93b2-62d2d209c6e1/FIFA-Women-s-World-Cup-2027-Play-Off-Tournament-preliminary-phase-Match-Schedule.pdf', 'name': 'FIFA: Paarungen und Spieltage der Playoff-Vorrunde'}, {'url': 'https://football.goobnet.net/', 'name': 'Aktueller Spielplan: Anstoßzeiten in UTC, nach Europe/Berlin umgerechnet'}, {'url': 'https://www.forescore.io/tv-guide/', 'name': 'TV-Spielplan: FIFA-Playoffs am 5. Dezember um 17 Uhr UTC'}]
VERIFIED_ADDITIONAL_FIXTURES += [
    dict(date=date, time=time, competition='WM-Qualifikation (Frauen, Playoffs)', country="International",
         home=home, away=away, channels=["DAZN", "FIFA+"],
         sources=WOMENS_PLAYOFF_SOURCES, channelLinks={"FIFA+": "https://www.dazn.com/fifaplus"})
    for date, time, home, away in WOMENS_PLAYOFF_FIXTURES
]


# Official streaming portal confirms both December 6 women's fixtures.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-06',
  'time': '12:00',
  'competition': 'Frauen-Regionalliga Nordost',
  'country': 'Deutschland',
  'home': 'FC Hansa Rostock ♀',
  'away': 'RB Leipzig ♀ (U23)',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89626/fc-hansa-rostock-rb-leipzig',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter Livestream am 6. Dezember ab '
                       '12 Uhr'},
              {'url': 'https://www.fussball.de/mannschaft/rasenballsport-leipzig-2-rasenballsport-leipzig-sachsen/-/saison/2627/team-id/023KDVP5K0000000VS548984VTFV1I8K',
               'name': 'FUSSBALL.DE: Frauen-Regionalliga, RB Leipzig II, Anstoß 12 Uhr'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89626/fc-hansa-rostock-rb-leipzig'}},
 {'date': '2026-12-06',
  'time': '14:00',
  'competition': 'Frauen-Regionalliga Nordost',
  'country': 'Deutschland',
  'home': 'SV Eintracht Leipzig-Süd ♀',
  'away': '1. FC Magdeburg ♀',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85822/sv-eintracht-leipzig-sud-1-fc-magdeburg',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenpflichtiger Livestream '
                       'am 6. Dezember ab 14 Uhr'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85822/sv-eintracht-leipzig-sud-1-fc-magdeburg'}}]


# RTL+ event pages confirm these December 10 streams before the schedule source.
# Provider event times include pre-match coverage; DFL confirms the kickoff times.
VERIFIED_ADDITIONAL_FIXTURES += [
    dict(date='2026-12-10', time='18:45', competition='UEFA Conference League',
         country='International', home='SC Freiburg', away='Panathinaikos Athen',
         channels=['RTL+'],
         channelLinks={'RTL+': 'https://plus.rtl.de/rtlplus-root/sc-freiburg-panathinaikos-athen-rtl-f_248'},
         sources=[
             {'url': 'https://plus.rtl.de/rtlplus-root/sc-freiburg-panathinaikos-athen-rtl-f_248',
              'name': 'RTL+ – bestätigter Livestream am 10. Dezember'},
             {'url': 'https://media.bundesliga-gruppe.de/sites/3/2026/11/6dGjDeP9_BL_Spieltage-12-18_barrierefrei.pdf',
              'name': 'DFL – offizielle Anstoßzeit 18:45 Uhr'},
         ]),
    dict(date='2026-12-10', time='21:00', competition='UEFA Europa League',
         country='International', home='Bayer Leverkusen', away='Besiktas Istanbul',
         channels=['RTL+'],
         channelLinks={'RTL+': 'https://plus.rtl.de/rtlplus-root/bayer-leverkusen-besiktas-istanbul-rtl-f_253'},
         sources=[
             {'url': 'https://plus.rtl.de/rtlplus-root/bayer-leverkusen-besiktas-istanbul-rtl-f_253',
              'name': 'RTL+ – bestätigter Livestream am 10. Dezember'},
             {'url': 'https://media.bundesliga-gruppe.de/sites/3/2026/11/6dGjDeP9_BL_Spieltage-12-18_barrierefrei.pdf',
              'name': 'DFL – offizielle Anstoßzeit 21 Uhr'},
         ]),
]


VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-05', 'time': '13:00', 'competition': 'U19-DFB-Nachwuchsliga', 'country': 'Deutschland', 'home': '1899 Hoffenheim (U19)', 'away': 'SC Freiburg (U19)', 'channels': ['skysport.de'], 'sources': [{'url': 'https://sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34090', 'name': 'Sky: bestätigter kostenloser Livestream; Sendebeginn 12:55 Uhr'}, {'url': 'https://www.fussball.de/verein/tsg-hoffenheim-baden/-/id/00ES8GN9B8000055VV0AG08LVUPGND5I', 'name': 'Offizieller Spielplan: 5. Dezember 2026 um 13 Uhr'}], 'channelLinks': {'skysport.de': 'https://sport.sky.de/fussball/artikel/dfb-nachwuchsligen-live-alle-infos-zur-uebertragung-im-kostenlosen-stream/13183722/34090'}}]


# Direct provider listings supplement amateur games absent from the daily guide.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-05', 'time': '13:00', 'competition': 'Verbandsliga Sachsen-Anhalt', 'country': 'Deutschland', 'home': 'SV Dessau 05', 'away': '1. FC Bitterfeld-Wolfen', 'channels': ['Mediengruppe Mitteldeutschland'], 'freeChannels': ['Mediengruppe Mitteldeutschland'], 'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89630/sv-dessau-05-1-fc-bitterfeld-wolfen', 'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream, ohne Login oder Bezahlschranke'}, {'url': 'https://www.fussball.de/mannschaft/sv-dessau-05-sv-dessau-05-ev-sachsen-anhalt/-/saison/2627/team-id/011MIDJ2M8000000VTVG0001VTR8C1K7', 'name': 'Offizieller Spielplan: 5. Dezember 2026, 13 Uhr'}], 'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89630/sv-dessau-05-1-fc-bitterfeld-wolfen'}}, {'date': '2026-12-05', 'time': '13:00', 'competition': 'Landesliga Sachsen-Anhalt Nord', 'country': 'Deutschland', 'home': 'Burger BC 08', 'away': 'SV Stahl Thale', 'channels': ['Mediengruppe Mitteldeutschland'], 'freeChannels': ['Mediengruppe Mitteldeutschland'], 'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89637/burger-bc-sv-stahl-thale', 'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream, ohne Login oder Bezahlschranke'}, {'url': 'https://www.fussball.de/mannschaft/burger-bc-08-i-burger-ballspiel-club-08-ev-sachsen-anhalt/-/saison/2627/team-id/011MIANI40000000VTVG0001VTR8C1K7', 'name': 'Offizieller Spielplan: 5. Dezember 2026, 13 Uhr'}], 'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89637/burger-bc-sv-stahl-thale'}}, {'date': '2026-12-05', 'time': '13:00', 'competition': 'Kreisoberliga Saalekreis', 'country': 'Deutschland', 'home': 'SV Merseburg 99', 'away': 'SG Eisdorf', 'channels': ['Mediengruppe Mitteldeutschland'], 'freeChannels': ['Mediengruppe Mitteldeutschland'], 'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89648/sv-merseburg-99-sg-eisdorf', 'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream, ohne Login oder Bezahlschranke'}, {'url': 'https://www.fussball.de/mannschaft/sv-merseburg-99-sv-merseburg-99-sachsen-anhalt/-/saison/2627/team-id/02BJO1H3KC000000VS5489B2VSTV5UGM', 'name': 'Offizieller Spielplan: 5. Dezember 2026, 13 Uhr'}], 'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89648/sv-merseburg-99-sg-eisdorf'}}, {'date': '2026-12-05', 'time': '13:00', 'competition': 'NOFV-Oberliga Süd', 'country': 'Deutschland', 'home': 'SSC Weißenfels', 'away': 'VfB Empor Glauchau', 'channels': ['Mediengruppe Mitteldeutschland'], 'freeChannels': ['Mediengruppe Mitteldeutschland'], 'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89654/ssc-weissenfels-vfb-empor-glauchau', 'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream, ohne Login oder Bezahlschranke'}, {'url': 'https://www.fussball.de/mannschaft/ssc-weissenfels-ssc-weissenfels-ev-sachsen-anhalt/-/saison/2627/team-id/02400SHVSK000000VS548984VS0FQV4H', 'name': 'Offizieller Spielplan: 5. Dezember 2026, 13 Uhr'}], 'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89654/ssc-weissenfels-vfb-empor-glauchau'}}]

# Confirmed upcoming camera productions are video even before videoAvailable becomes true.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-05',
  'time': '17:00',
  'competition': 'NOFV-Oberliga Nord',
  'country': 'Deutschland',
  'home': 'FC Mecklenburg Schwerin',
  'away': '1. FC Lok Stendal',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89633/fc-mecklenburg-schwerin-1-fc-lok-stendal',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/fc-mecklenburg-schwerin-fc-mecklenburg-schwerin-mecklenburg-vorpommern/-/saison/2627/team-id/01HEF5JJVO000000VV0AG80NVTE4NR7G',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89633/fc-mecklenburg-schwerin-1-fc-lok-stendal'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-06',
  'time': '12:00',
  'competition': 'Frauen-Regionalliga Nordost',
  'country': 'Deutschland',
  'home': 'FC Hansa Rostock ♀',
  'away': 'RB Leipzig ♀ (U23)',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89626/fc-hansa-rostock-rb-leipzig',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/rasenballsport-leipzig-2-rasenballsport-leipzig-sachsen/-/saison/2627/team-id/023KDVP5K0000000VS548984VTFV1I8K',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89626/fc-hansa-rostock-rb-leipzig'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-06',
  'time': '13:00',
  'competition': 'Regionalliga Nordost',
  'country': 'Deutschland',
  'home': 'BFC Preussen',
  'away': 'Chemnitzer FC',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/90155/bfc-preussen-chemnitzer-fc',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenpflichtiger Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://fussballgucken.info/match/200138/regionalliga-nordost/bfc-preussen-chemnitzer-fc',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/90155/bfc-preussen-chemnitzer-fc'}},
 {'date': '2026-12-11',
  'time': '18:00',
  'competition': 'Regionalliga Nordost',
  'country': 'Deutschland',
  'home': 'BFC Dynamo',
  'away': 'Erzgebirge Aue',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/90156/bfc-dynamo-fc-erzgebirge-aue',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenpflichtiger Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fc-erzgebirge.de/neues/2026/zu-gast-beim-bfc-dynamo',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/90156/bfc-dynamo-fc-erzgebirge-aue'}},
 {'date': '2026-12-11',
  'time': '19:00',
  'competition': 'Landesliga Sachsen-Anhalt Nord',
  'country': 'Deutschland',
  'home': 'SV 09 Staßfurt',
  'away': 'Burger BC 08',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89638/sv-09-stassfurt-burger-bc',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/sv-09-stassfurt-sv-09-stassfurt-ev-sachsen-anhalt/-/saison/2627/team-id/011MIAF0GG000000VTVG0001VTR8C1K7',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89638/sv-09-stassfurt-burger-bc'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-11',
  'time': '19:30',
  'competition': 'Regionalliga Nordost',
  'country': 'Deutschland',
  'home': 'FSV Zwickau',
  'away': 'Chemnitzer FC',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/90157/fsv-zwickau-chemnitzer-fc',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenpflichtiger Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.chemnitzerfc.de/cfc/aktuell/neuigkeiten/detailansicht/spielverlegung-bezirksderby-beim-fsv-zwickau-findet-am-freitagabend-statt',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/90157/fsv-zwickau-chemnitzer-fc'}},
 {'date': '2026-12-12',
  'time': '13:00',
  'competition': 'Verbandsliga Sachsen-Anhalt',
  'country': 'Deutschland',
  'home': 'VfB Ottersleben',
  'away': 'VfB Merseburg',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85823/vfb-ottersleben-vfb-merseburg',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/vfb-ottersleben-vfb-ottersleben-ev-sachsen-anhalt/-/saison/2627/team-id/011MIEVQT0000000VTVG0001VTR8C1K7',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/85823/vfb-ottersleben-vfb-merseburg'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-12',
  'time': '13:00',
  'competition': 'Verbandsliga Sachsen-Anhalt',
  'country': 'Deutschland',
  'home': 'SV Blau-Weiß Dölau',
  'away': 'SV Dessau 05',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89631/sv-blau-weiss-dolau-sv-dessau-05',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/sv-blau-weiss-doelau-sv-blau-weiss-doelau-ev-sachsen-anhalt/-/saison/2627/team-id/011MIF6U4G000000VTVG0001VTR8C1K7',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89631/sv-blau-weiss-dolau-sv-dessau-05'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-12',
  'time': '13:00',
  'competition': 'Kreisoberliga Saalekreis',
  'country': 'Deutschland',
  'home': 'SG Dölbau 90',
  'away': 'SV Merseburg 99',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89644/sg-dolbau-sv-merseburg-99',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/sg-doelbau-90-ev-sg-doelbau-90-ev-sachsen-anhalt/-/saison/2627/team-id/011MIBU0NG000000VTVG0001VTR8C1K7',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89644/sg-dolbau-sv-merseburg-99'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-12',
  'time': '13:00',
  'competition': 'NOFV-Oberliga Süd',
  'country': 'Deutschland',
  'home': 'VfB Auerbach 1906',
  'away': 'VfB Germania Halberstadt',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89662/vfb-auerbach-1906-vfb-germania-halberstadt',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream; '
                       'Kameraproduktion und Anstoßzeit bestätigt'},
              {'url': 'https://www.fussball.de/mannschaft/vfb-auerbach-vfb-auerbach-1906-sachsen/-/saison/2627/team-id/011MIAVH1O000000VTVG0001VTR8C1K7',
               'name': 'Offizieller Spielplan: bestätigte Partie und Anstoßzeit'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89662/vfb-auerbach-1906-vfb-germania-halberstadt'},
  'freeChannels': ['Mediengruppe Mitteldeutschland']}]

# Match the guide's abbreviated women's names to the verified reserve-team fixture.
VERIFIED_BROADCASTS[('2026-12-06', 'https://fussballgucken.info/match/200196/frauen-regionalliga-nordost/hansa-rostock-frauen-rb-leipzig-frauen')] = {'home': 'FC Hansa Rostock ♀', 'away': 'RB Leipzig ♀ (U23)', 'channels': ['Mediengruppe Mitteldeutschland'], 'freeChannels': {'Mediengruppe Mitteldeutschland'}, 'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89626/fc-hansa-rostock-rb-leipzig', 'name': 'Mediengruppe Mitteldeutschland: Frauen-Regionalliga, RB Leipzig U23, kostenloser Kamerastream', 'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89626/fc-hansa-rostock-rb-leipzig'}}

VERIFIED_COMPETITIONS[('2026-12-05', 'https://fussballgucken.info/match/200194/wm-2027-frauen/italien-frauen-finnland-frauen')] = ('WM-Qualifikation (Frauen, Playoffs)', 'https://www.figc.it/it/nazionali/news/le-azzurre-salutano-coverciano-e-volano-in-finlandia-martedi-a-helsinki-scatta-la-volata-verso-il-mondiale-ox9bxki2')

# Verified free Oberliga camera streams for the newly added day.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-13',
  'time': '13:00',
  'competition': 'NOFV-Oberliga Süd',
  'country': 'Deutschland',
  'home': 'VfB 1921 Krieschow',
  'away': 'SSC Weißenfels',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'freeChannels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89655/vfb-1921-krieschow-ssc-weissenfels',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream, 13. '
                       'Dezember 13 Uhr'},
              {'url': 'https://www.fussball.de/mannschaft/vfb-1921-krieschow-vfb-1921-krieschow-brandenburg/-/saison/2627/team-id/011MIE1T80000000VTVG0001VTR8C1K7',
               'name': 'FUSSBALL.DE: offizieller Spielplan, 13. Dezember 2026 um 13 Uhr'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89655/vfb-1921-krieschow-ssc-weissenfels'}},
 {'date': '2026-12-13',
  'time': '13:00',
  'competition': 'NOFV-Oberliga Nord',
  'country': 'Deutschland',
  'home': '1. FC Lok Stendal',
  'away': 'TuS Makkabi Berlin',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'freeChannels': ['Mediengruppe Mitteldeutschland'],
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89634/1-fc-lok-stendal-tus-makkabi-berlin',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter kostenloser Video-Livestream, 13. '
                       'Dezember 13 Uhr'},
              {'url': 'https://www.fussball.de/mannschaft/1-fc-lok-stendal-1fc-lok-stendal-ev-sachsen-anhalt/-/saison/2627/team-id/011MICMSCK000000VTVG0001VTR8C1K7',
               'name': 'FUSSBALL.DE: offizieller Spielplan, 13. Dezember 2026 um 13 Uhr'}],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89634/1-fc-lok-stendal-tus-makkabi-berlin'}}]

# Official club schedule confirms these additional video broadcasts.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-06',
  'time': '11:00',
  'competition': 'Primavera 1 (Italien)',
  'country': 'Italien',
  'home': 'AC Mailand (Primavera)',
  'away': 'CFC Genua (Primavera)',
  'channels': ['Sportitalia (IT)'],
  'sources': [{'url': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026',
               'name': 'AC Milan: offizieller Dezember-Spielplan mit Anstoßzeit und Videoanbieter'}],
  'channelLinks': {'Sportitalia (IT)': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026'}},
 {'date': '2026-12-09',
  'time': '14:30',
  'competition': 'Serie D (Italien)',
  'country': 'Italien',
  'home': 'AC Leon',
  'away': 'Milan Futuro',
  'channels': ['YouTube (IT)'],
  'sources': [{'url': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026',
               'name': 'AC Milan: offizieller Dezember-Spielplan mit Anstoßzeit und Videoanbieter'}],
  'channelLinks': {'YouTube (IT)': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026'}},
 {'date': '2026-12-12',
  'time': '11:00',
  'competition': 'Primavera 1 (Italien)',
  'country': 'Italien',
  'home': 'US Sassuolo (Primavera)',
  'away': 'AC Mailand (Primavera)',
  'channels': ['Sportitalia (IT)'],
  'sources': [{'url': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026',
               'name': 'AC Milan: offizieller Dezember-Spielplan mit Anstoßzeit und Videoanbieter'}],
  'channelLinks': {'Sportitalia (IT)': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026'}},
 {'date': '2026-12-13',
  'time': '14:30',
  'competition': 'Serie D (Italien)',
  'country': 'Italien',
  'home': 'Milan Futuro',
  'away': 'Scanzorosciate',
  'channels': ['AC Milan Official App (IT)'],
  'sources': [{'url': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026',
               'name': 'AC Milan: offizieller Dezember-Spielplan mit Anstoßzeit und Videoanbieter'}],
  'channelLinks': {'AC Milan Official App (IT)': 'https://www.acmilan.com/it/news/articoli/agenda/2026-12-01/a-dicembre-gli-ultimi-appuntamenti-del-2026'}}]


# Verified December 10 European broadcasts: conference channels are not full individual matches.
for _match_url, _broadcast in [('https://fussballgucken.info/match/192726/uefa-europa-league/hapoel-beer-sheva-fc-juventus-turin',
  {'channels': ['Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 7 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW (Konferenz)',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192727/uefa-europa-league/jagiellonia-bialystok-crystal-palace',
  {'channels': ['Sky Sport 4',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 6 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192728/uefa-europa-league/olympique-marseille-r-c-celta-de-vigo',
  {'channels': ['Sky Sport 3',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 4 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192729/uefa-europa-league/omonia-nikosia-celtic-glasgow',
  {'channels': ['Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 8 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW (Konferenz)',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192730/uefa-europa-league/rsc-anderlecht-1899-hoffenheim',
  {'channels': ['Sky Sport 1',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 3 (AT)',
                'Sky Sport Mix (Konferenz)',
                'Sky Sport Top Event',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/198679/uefa-conference-league/sc-freiburg-panathinaikos-athen',
  {'channels': ['Sky Sport 2',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 5 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192732/uefa-europa-league/ac-mailand-afc-sunderland',
  {'channels': ['Sky Sport 3',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 4 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192733/uefa-europa-league/afc-bournemouth-viktoria-pilsen',
  {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 7 (AT)', 'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': []}),
 ('https://fussballgucken.info/match/192734/uefa-europa-league/bayer-leverkusen-besiktas-istanbul',
  {'channels': ['Sky Sport 1',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 3 (AT)',
                'Sky Sport Mix (Konferenz)',
                'Sky Sport Top Event',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192741/uefa-europa-league/benfica-lissabon-ofi-crete',
  {'channels': ['Sky Sport Austria 1 (AT, Konferenz)', 'Sky Sport Austria 8 (AT)', 'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': []}),
 ('https://fussballgucken.info/match/192738/uefa-europa-league/olympique-lyon-royale-union-saint-gilloise',
  {'channels': ['Sky Sport 4',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 6 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/192735/uefa-europa-league/rb-salzburg-sparta-prag',
  {'channels': ['Sky Sport 5',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 2 (AT)',
                'Sky Sport Mix (Konferenz)',
                'WOW',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]}),
 ('https://fussballgucken.info/match/198683/uefa-conference-league/brighton-and-hove-albion-as-monaco',
  {'channels': ['Sky Sport 2',
                'WOW',
                'Sky Sport Mix (Konferenz)',
                'Sky Sport Austria 1 (AT, Konferenz)',
                'Sky Sport Austria 5 (AT)',
                'WOW (AT)'],
   'url': 'https://www.tvinfo.de/tv-programm/sky-sport-austria/10.12.2026',
   'name': 'Sky Sport Austria 1: Konferenz I und II; Einzelkanäle laut FuGu-Partiedetails',
   'additionalSources': [{'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan',
                          'name': 'Sky Deutschland: bestätigte Einzelkanäle und Konferenz-Sendezeiten, keine '
                                  'Änderung der Anstoßzeiten'},
                         {'url': 'https://sport.sky.de/fussball/artikel/sky-sport-baut-sein-live-angebot-aus-der-uefa-europa-league-und-uefa-conference-league-massiv-aus/13585773/34130',
                          'name': 'Sky Deutschland: bestätigte Verfügbarkeit der Sky-Sport-Übertragungen bei '
                                  'WOW'}]})]:
    _key = ('2026-12-10', _match_url)
    _previous = VERIFIED_BROADCASTS.get(_key, {})
    VERIFIED_BROADCASTS[_key] = {**_previous, **_broadcast,
        'channels': list(dict.fromkeys(_previous.get('channels', []) + _broadcast['channels'])),
        'additionalSources': _previous.get('additionalSources', []) + _broadcast.get('additionalSources', [])}
    EXCLUDED_BROADCASTS.setdefault(_key, set()).update({'Sky Sport Austria 1 (AT)', 'Sky Sport Mix'})
    if 'WOW (Konferenz)' in _broadcast['channels']:
        EXCLUDED_BROADCASTS[_key].add('WOW')
    # Generic WOW device listings do not establish a German full-match stream.
    if '/192733/' in _match_url or '/192741/' in _match_url:
        EXCLUDED_BROADCASTS[_key].add('WOW')

# Verified December 14 fixture absent from the source day plan.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-14',
  'time': '21:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'Hull City AFC',
  'away': 'Tottenham Hotspur',
  'channels': ['Sky Sport Premier League', 'Sky Sport Top Event', 'WOW'],
  'groups': ['sky'],
  'sources': [{'url': 'https://sport.sky.de/premier-league-spielplan-ergebnisse',
               'name': 'Sky Sport: bestätigte Paarung und Anstoßzeit 14. Dezember, 21 Uhr Europe/Berlin'},
              {'url': 'https://www.fussball-im-tv.com/',
               'name': 'Deutsches Live-TV-Programm: Hull gegen Tottenham am 14. Dezember auf Sky Sport '
                       'Premier League und Sky Sport Top Event'},
              {'url': 'https://sport.sky.de/fussball/artikel/premier-league-live-auf-sky-fussball-uebertragung-im-tv-stream/12543485/34946',
               'name': 'Sky: bestätigte Übertragung der Premier League auch im Livestream bei WOW'}]}]

# Confirmed broadcasts missing from the source day plan; keep them across refreshes.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-15',
  'time': '20:45',
  'competition': 'National League (England)',
  'country': 'England',
  'home': 'Barrow AFC',
  'away': 'Forest Green Rovers',
  'channels': ['DAZN (National League TV)'],
  'sources': [{'url': 'https://www.barrowafc.com/news?article=1135',
               'name': 'Barrow AFC – verlegte Partie am 15. Dezember, 19:45 Uhr GMT (20:45 Berlin)'},
              {'url': 'https://www.dazn.com/en-PM/help/articles/22284126500509-national-league-tv-on-dazn',
               'name': 'DAZN – National League TV weltweit verfügbar, separates kostenpflichtiges Kanalabo'},
              {'url': 'https://www.fussball-im-tv.com/',
               'name': 'Deutscher TV-Plan – Barrow gegen Forest Green am 15. Dezember auf DAZN'}]},
 {'date': '2026-12-15',
  'time': '21:00',
  'competition': 'League Cup (England)',
  'country': 'England',
  'home': 'Manchester City',
  'away': 'Bradford City',
  'channels': ['Sky Sport Premier League', 'Sky Sport Top Event', 'WOW', 'Sky (CH)'],
  'sources': [{'url': 'https://www.bradfordcityafc.com/news/2026/november/04/man-city-v-bantams--date-confirmed/',
               'name': 'Bradford City – Carabao-Cup-Viertelfinale am 15. Dezember, 20 Uhr GMT (21 Uhr '
                       'Berlin)'},
              {'url': 'https://sport.sky.de/fussball/man-city-vs-bradford/daten/9010647727141019232',
               'name': 'Sky Sport Deutschland – bestätigte Partie und Anstoßzeit'},
              {'url': 'https://www.tvspielfilm.de/tv-programm/sendung/fussball-league-cup,6aff1648328b063a1f60ff75.html',
               'name': 'TV Spielfilm – Sky-Senderinfo, live auf Sky Sport Top Event'},
              {'url': 'https://www.fussball-im-tv.com/',
               'name': 'Deutscher TV-Plan – Sky Sport Top Event und Sky Sport Premier League'},
              {'url': 'https://sport.sky.de/fussball/artikel/premier-league-live-auf-sky-fussball-uebertragung-im-tv-stream/12543485/34946',
               'name': 'Sky Sport – englischer Fußball live im TV und Stream'},
              {'url': 'https://sport.sky.ch/it/sp/discover/event',
               'name': 'Sky Schweiz – bestätigte Carabao-Cup-Übertragung im Programmkatalog'}]}]


# Confirmed December 16 coverage and fixtures missing from the source day plan.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-16',
  'time': '21:00',
  'competition': 'Coppa Italia',
  'country': 'Italien',
  'home': 'SSC Neapel',
  'away': 'AC Florenz',
  'channels': ['DAZN'],
  'sources': [{'url': 'https://sscnapoli.it/news/coppa-italia-napoli-fiorentina-si-giochera-mercoledi-16-dicembre-alle-ore-21',
               'name': 'SSC Napoli: Achtelfinale am 16. Dezember, Anstoß 21:00 Uhr'},
              {'url': 'https://dazngroup.com/press-room/dazn-verlaengert-serie-a-rechte-dach-bis-2029/',
               'name': 'DAZN: Coppa Italia in Deutschland, Österreich und der Schweiz bis 2028/29'},
              {'url': 'https://www.tvinfo.de/tv-programm/dazn/16.12.2026',
               'name': 'Deutsches DAZN-Programm: Neapel gegen Florenz am 16. Dezember'}]},
 {'date': '2026-12-16',
  'time': '21:00',
  'competition': 'Champions League (Frauen)',
  'country': 'International',
  'home': 'FC Bayern München ♀',
  'away': 'FC Barcelona ♀',
  'channels': ['ZDF-Streaming'],
  'freeChannels': ['ZDF-Streaming'],
  'channelLinks': {'ZDF-Streaming': 'https://www.zdf.de/video/kurzfassungen/uefa-champions-league-der-frauen-highlights-100/fc-bayern-muenchen-fc-barcelona-livestream-spieltag-6-100'},
  'sources': [{'url': 'https://www.zdf.de/video/kurzfassungen/uefa-champions-league-der-frauen-highlights-100/fc-bayern-muenchen-fc-barcelona-livestream-spieltag-6-100',
               'name': 'ZDF: kostenloser Livestream Bayern gegen Barcelona, 16. Dezember; keine '
                       'lineare TV-Übertragung behauptet'},
              {'url': 'https://www.uefa.com/womenschampionsleague/news/02a9-21848dfb62c3-1313bc23426c-1000--2026-27-women-s-champions-league-all-the-league-phase-fixt/',
               'name': 'UEFA: alle Partien des sechsten Spieltags am 16. Dezember um 21:00 Uhr '
                       'CET'}]},
 {'date': '2026-12-16',
  'time': '20:30',
  'competition': 'League Cup (England)',
  'country': 'England',
  'home': 'Crystal Palace',
  'away': 'AFC Sunderland',
  'channels': ['Sky Sport Mix', 'WOW', 'Sky (CH)'],
  'channelLinks': {'Sky (CH)': 'https://sport.sky.ch/fr/sp/event/335516'},
  'sources': [{'url': 'https://www.cpfc.co.uk/match/2699433/men/league-cup/2026-27/crystal-palace-vs-sunderland-2026-12-16/',
               'name': 'Crystal Palace: Viertelfinale am 16. Dezember, 19:30 UTC entspricht 20:30 '
                       'Europe/Berlin'},
              {'url': 'https://www.fussball-im-tv.com/',
               'name': 'Deutsches Live-TV-Programm: Crystal Palace gegen Sunderland auf Sky Sport '
                       'Mix'},
              {'url': 'https://sport.sky.de/fussball/artikel/premier-league-live-auf-sky-fussball-uebertragung-im-tv-stream/12543485/34946',
               'name': 'Sky Deutschland: Carabao Cup live im TV und Stream, verfügbar mit WOW'},
              {'url': 'https://sport.sky.ch/fr/sp/event/335516',
               'name': 'Sky Schweiz: bestätigter Live-Event Crystal Palace gegen Sunderland'}]},
 {'date': '2026-12-16',
  'time': '21:00',
  'competition': 'League Cup (England)',
  'country': 'England',
  'home': 'FC Liverpool',
  'away': 'AFC Bournemouth',
  'channels': ['Sky Sport Premier League', 'Sky Sport Top Event', 'WOW', 'Sky (CH)'],
  'channelLinks': {'Sky (CH)': 'https://sport.sky.ch/de/sp/event/335520'},
  'sources': [{'url': 'https://www.liverpoolfc.com/tickets/ticket-info/2026-27/league-cup-home/bournemouth-home-carabao-cup-2627',
               'name': 'Liverpool FC: Viertelfinale am 16. Dezember, 20:00 GMT entspricht 21:00 '
                       'Europe/Berlin'},
              {'url': 'https://www.tvspielfilm.de/tv-programm/sendung/fussball-league-cup,6aff38fa328b063a1f619380.html',
               'name': 'Sky Sport Top Event: Liveübertragung Liverpool gegen Bournemouth ab 20:55 '
                       'Uhr'},
              {'url': 'https://www.fussball-im-tv.com/',
               'name': 'Deutsches Live-TV-Programm: Sky Sport Premier League und Sky Sport Top '
                       'Event'},
              {'url': 'https://sport.sky.de/fussball/artikel/premier-league-live-auf-sky-fussball-uebertragung-im-tv-stream/12543485/34946',
               'name': 'Sky Deutschland: Carabao Cup live im TV und Stream, verfügbar mit WOW'},
              {'url': 'https://sport.sky.ch/de/sp/event/335520',
               'name': 'Sky Schweiz: bestätigter Live-Event Liverpool gegen Bournemouth'}]}]

# Official club streams and camera coverage missing from the source schedules.
# Wernigerode–Halberstadt: provider withdrew event 85824 (404, 16 December).
# The fixture remains scheduled; no alternative video broadcast is confirmed.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-19',
  'time': '13:00',
  'competition': 'NOFV-Oberliga Nord',
  'country': 'Deutschland',
  'home': '1. FC Lok Stendal',
  'away': 'Tennis Borussia Berlin',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89635/1-fc-lok-stendal-tennis-borussia-berlin'},
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89635/1-fc-lok-stendal-tennis-borussia-berlin',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter Kamera-Livestream; Anstoß nach '
                       'angekündigtem Vorlauf'},
              {'url': 'https://www.tebe.de/teams/maenner/2026-27/spieltag-16/',
               'name': 'Offizieller Spielplan: 19. Dezember 2026, 13 Uhr'}],
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-19',
  'time': '13:00',
  'competition': 'NOFV-Oberliga Süd',
  'country': 'Deutschland',
  'home': 'SSC Weißenfels',
  'away': '1. FC Frankfurt (Oder)',
  'channels': ['Mediengruppe Mitteldeutschland'],
  'channelLinks': {'Mediengruppe Mitteldeutschland': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89656/ssc-weissenfels-1-fc-frankfurt-oder'},
  'sources': [{'url': 'https://mediathek.mediengruppe-mitteldeutschland.de/event/89656/ssc-weissenfels-1-fc-frankfurt-oder',
               'name': 'Mediengruppe Mitteldeutschland: bestätigter Kamera-Livestream; Anstoß nach '
                       'angekündigtem Vorlauf'},
              {'url': 'https://www.fussball.de/mannschaft/ssc-weissenfels-ssc-weissenfels-ev-sachsen-anhalt/-/saison/2627/team-id/02400SHVSK000000VS548984VS0FQV4H',
               'name': 'Offizieller Spielplan: 19. Dezember 2026, 13 Uhr'}],
  'freeChannels': ['Mediengruppe Mitteldeutschland']},
 {'date': '2026-12-15',
  'time': '20:00',
  'competition': 'Premier League International Cup',
  'country': 'International',
  'home': 'Aston Villa (U21)',
  'away': 'Borussia Dortmund (U21)',
  'channels': ['BVB-TV'],
  'channelLinks': {'BVB-TV': 'https://tv.bvb.de/'},
  'sources': [{'url': 'https://www.bvb.de/de/de/aktuelles/news/news.html/Alle-BVB-Uebertragungen-auf-einen-Blick.html',
               'name': 'BVB: bestätigter Livestream und Anstoß um 20 Uhr Europe/Berlin'},
              {'url': 'https://www.bvb.de/de/de/aktuelles/news/news.html/2026/12/3/U23-mit-Rueckenwind-in-den-Jahresendspurt-U17-steht-als-Gruppensieger-fest.html',
               'name': 'BVB: Gegner und Termine im Premier League International Cup'}]},
 {'date': '2026-12-18',
  'time': '20:00',
  'competition': 'Premier League International Cup',
  'country': 'International',
  'home': 'Leicester City (U21)',
  'away': 'Borussia Dortmund (U21)',
  'channels': ['BVB-TV'],
  'channelLinks': {'BVB-TV': 'https://tv.bvb.de/'},
  'sources': [{'url': 'https://www.bvb.de/de/de/aktuelles/news/news.html/Alle-BVB-Uebertragungen-auf-einen-Blick.html',
               'name': 'BVB: bestätigter Livestream und Anstoß um 20 Uhr Europe/Berlin'},
              {'url': 'https://www.bvb.de/de/de/aktuelles/news/news.html/2026/12/3/U23-mit-Rueckenwind-in-den-Jahresendspurt-U17-steht-als-Gruppensieger-fest.html',
               'name': 'BVB: Gegner und Termine im Premier League International Cup'}]}]

# Official federation match status supersedes a stale broadcast listing.
CANCELLED_FIXTURES = {
    ('2026-12-12', 'VfB Auerbach 1906', 'VfB Germania Halberstadt'):
        'https://www.fussball.de/spiel/vfb-auerbach-vfb-germania-halberstadt/-/spiel/031A7AMPIG000000VS5489BTVSK8S3O6',
    ('2026-12-12', '1. FC Phönix Lübeck', 'VfB Oldenburg'):
        'https://www.fussball.de/spiel/1fc-phoenix-luebeck-vfb-oldenburg/-/spiel/031D409FCK000000VS5489BTVUS470OH',
    ('2026-12-12', 'FC Gütersloh', '1. FC Köln II'):
        'https://wdfv.de/der-wdfv/aktuelles/1234/herren-regionalliga-west-spielabsagen',
    ('2026-12-12', 'SC Wiedenbrück 2000', 'Westfalia Rhynern'):
        'https://wdfv.de/der-wdfv/aktuelles/1234/herren-regionalliga-west-spielabsagen',
    ('2026-12-13', '1. FC Lok Stendal', 'TuS Makkabi Berlin'):
        'https://www.fussball.de/spiel/1-fc-lok-stendal-tus-makkabi/-/spiel/031AFMQJD4000000VS5489BUVV628VP4',
    ('2026-12-13', 'FC St. Pauli II', 'SV Atlas Delmenhorst'):
        'https://www.fussball.de/spiel/fc-st-pauli-ii-sv-atlas-delmenhorst/-/spiel/031D409JOK000000VS5489BTVUS470OH',
    ('2026-12-13', 'VfR Warbeyen ♀', 'Borussia Dortmund ♀'):
        'https://www.bvb.de/de/de/aktuelles/news/news.html/2026/12/8/Vorzeitige-Winterpause-Spiel-der-BVB-Frauen-in-Warbeyen-faellt-aus.html',
    ("2026-12-13", "Tasmania Berlin", "FC Rot-Weiß Erfurt"):
        "https://www.sv-tasmania-berlin.de/sportyresults/sv-tasmania-fc-rot-weiss-erfurt/",
    ("2026-12-13", "SV Tasmania Berlin", "FC Rot-Weiß Erfurt"):
        "https://www.rot-weiss-erfurt.de/Profis/Spielplan.html",
    ("2026-12-13", "VfB 1921 Krieschow", "SSC Weißenfels"):
        "https://www.fussball.de/spiel/vfb-1921-krieschow-ssc-weissenfels/-/spiel/031A7AMPFC000000VS5489BTVSK8S3O6",
}

# Confirmed December 18/19 Coupe de France broadcasts absent from earlier day plans.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-18',
  'time': '20:45',
  'competition': 'Coupe de France',
  'country': 'Frankreich',
  'home': 'US Oberlauterbach-Eberbach',
  'away': 'Racing Straßburg',
  'channels': ['Sportdigital Fussball',
               'Sportdigital.de (Livestream)',
               'Sportdigital+',
               'Sportdigital Fussball (MagentaSport)',
               'Sportdigital Fussball (MagentaTV)',
               'Sportdigital Fussball (via DAZN)',
               'Sportdigital Fussball HD (Sky)'],
  'sources': [{'url': 'https://fussballgucken.info/fussball-heute?date=2026-12-18',
               'name': 'fußballgucken.info – Tagesplan 2026-12-18'},
              {'url': 'https://fussballgucken.info/match/200482/coupe-de-france/us-oberlauterbach-eberbach-racing-strassburg',
               'name': 'Übertragungsdetails'},
              {'url': 'https://start.sportdigital.de/tvprogramm/sdf/51890/US+Oberlauterbach+-+Racing+Strassburg',
               'name': 'Sportdigital: bestätigte Liveübertragung am 18. Dezember, Sendebeginn '
                       '20:30 Uhr'},
              {'url': 'https://www.strasbourg.eu/evenement/-/entity/id/618152450/oberlauterbach-vs-strasbourg',
               'name': 'Stadt Straßburg: Coupe de France am 18. Dezember 2026, Anstoß 20:45 Uhr'}],
  'channelLinks': {'Sportdigital Fussball': 'https://start.sportdigital.de/tvprogramm/sdf/51890/US+Oberlauterbach+-+Racing+Strassburg',
                   'Sportdigital.de (Livestream)': 'https://start.sportdigital.de/tvprogramm/sdf/51890/US+Oberlauterbach+-+Racing+Strassburg',
                   'Sportdigital+': 'https://start.sportdigital.de/tvprogramm/sdf/51890/US+Oberlauterbach+-+Racing+Strassburg'}},
 {'date': '2026-12-19',
  'time': '21:00',
  'competition': 'Coupe de France',
  'country': 'Frankreich',
  'home': 'Saint-Pierre de Milizac',
  'away': 'Paris Saint-Germain',
  'channels': ['Sportdigital Fussball',
               'Sportdigital.de (Livestream)',
               'Sportdigital+',
               'Sportdigital Fussball (MagentaSport)',
               'Sportdigital Fussball (MagentaTV)',
               'Sportdigital Fussball (via DAZN)',
               'Sportdigital Fussball HD (Sky)'],
  'channelLinks': {'Sportdigital Fussball': 'https://start.sportdigital.de/tvprogramm/sdf/51892/Saint-Pierre+de+Milizac+-+Paris+Saint-Germain',
                   'Sportdigital.de (Livestream)': 'https://start.sportdigital.de/tvprogramm/sdf/51892/Saint-Pierre+de+Milizac+-+Paris+Saint-Germain',
                   'Sportdigital+': 'https://start.sportdigital.de/tvprogramm/sdf/51892/Saint-Pierre+de+Milizac+-+Paris+Saint-Germain'},
  'sources': [{'url': 'https://start.sportdigital.de/tvprogramm/sdf/51892/Saint-Pierre+de+Milizac+-+Paris+Saint-Germain',
               'name': 'Sportdigital: bestätigter Live-Videostream, Sendebeginn 20:45 Uhr'},
              {'url': 'https://www.psg.fr/content/milizac-paris-le-1912-a-21h-psg-coupe-de-france-2026-2027',
               'name': 'PSG: Coupe de France am 19. Dezember 2026, Anstoß 21:00 Uhr'}]}]

# Club and official ticketing specify Kuwait local time (UTC+3), two hours ahead of Berlin.
VERIFIED_KICKOFFS["https://fussballgucken.info/match/199818/saudi-super-cup/al-qadisiya-fc-al-ahli-sfc"] = ("2026-12-19", "17:00", 'https://alqadsiah.com/en/matches/al-qadsiah-vs-al-ahli-2026-12-19-6')

# Official December fixture amendments and German live offers supersede stale listings.
VERIFIED_KICKOFFS.update({'https://fussballgucken.info/match/193699/premier-league-england/afc-sunderland-crystal-palace': ('2026-12-20',
                                                                                                   '15:00',
                                                                                                   'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december'),
 'https://fussballgucken.info/match/193692/premier-league-england/brentford-fc-newcastle-united': ('2026-12-19',
                                                                                                   '13:30',
                                                                                                   'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december'),
 'https://fussballgucken.info/match/193693/premier-league-england/brighton-and-hove-albion-ipswich-town': ('2026-12-20',
                                                                                                           '15:00',
                                                                                                           'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december'),
 'https://fussballgucken.info/match/193691/premier-league-england/fc-arsenal-manchester-united': ('2026-12-20',
                                                                                                  '17:30',
                                                                                                  'https://help.arsenal.com/support/solutions/articles/101000594163-fixture-and-event-timings-for-local-residents'),
 'https://fussballgucken.info/match/193694/premier-league-england/fc-chelsea-aston-villa': ('2026-12-21',
                                                                                            '21:00',
                                                                                            'https://www.premierleague.com/en/news/4764735/chelsea-ticket-details'),
 'https://fussballgucken.info/match/193696/premier-league-england/fc-liverpool-tottenham-hotspur': ('2026-12-19',
                                                                                                    '18:30',
                                                                                                    'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december'),
 'https://fussballgucken.info/match/193698/premier-league-england/nottingham-forest-fc-everton': ('2026-12-20',
                                                                                                  '15:00',
                                                                                                  'https://www.premierleague.com/en/news/4756414/nottingham-forest-v-everton-rescheduled-due-to-efl-cup-tie'),
 'https://fussballgucken.info/match/199819/saudi-super-cup/al-nassr-fc-al-kholood': ('2026-12-20',
                                                                                     '17:00',
                                                                                     'https://webook.com/en/page/saudi-super-cup-2026')})
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-19',
  'time': '16:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'AFC Bournemouth',
  'away': 'Coventry City',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-20',
  'time': '15:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'AFC Sunderland',
  'away': 'Crystal Palace',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-19',
  'time': '13:30',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'Brentford FC',
  'away': 'Newcastle United',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-20',
  'time': '15:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'Brighton and Hove Albion',
  'away': 'Ipswich Town',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-20',
  'time': '17:30',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'FC Arsenal',
  'away': 'Manchester United',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://help.arsenal.com/support/solutions/articles/101000594163-fixture-and-event-timings-for-local-residents',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-21',
  'time': '21:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'FC Chelsea',
  'away': 'Aston Villa',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4764735/chelsea-ticket-details',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-19',
  'time': '18:30',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'FC Liverpool',
  'away': 'Tottenham Hotspur',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-19',
  'time': '16:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'Leeds United',
  'away': 'FC Fulham',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-19',
  'time': '16:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'Manchester City',
  'away': 'Hull City AFC',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4743152/fixture-amendments-for-premier-league-matches-in-december',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]},
 {'date': '2026-12-20',
  'time': '15:00',
  'competition': 'Premier League (England)',
  'country': 'England',
  'home': 'Nottingham Forest',
  'away': 'FC Everton',
  'channels': ['Sky Sport Premier League', 'WOW'],
  'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
  'sources': [{'url': 'https://www.wowtv.de/live-sport/premier-league',
               'name': 'WOW/Sky: konkrete Live-Übertragung und Sky Sport Premier League im Sendungsplan'},
              {'url': 'https://www.premierleague.com/en/news/4756414/nottingham-forest-v-everton-rescheduled-due-to-efl-cup-tie',
               'name': 'Premier League/Verein: bestätigter Termin und Anstoß (nach Europe/Berlin umgerechnet)'}]}]

# The source detail was removed; the current club preview and league confirm this video fixture.
VERIFIED_BROADCASTS[('2026-12-13', 'https://fussballgucken.info/match/199231/2-liga-oesterreich/fc-hertha-wels-skn-st-poelten')] = {
    'allowMissingDetail': True,
    'channels': ['LAOLA1 (Livestream)', 'OneFootball'],
    'url': 'https://www.fc-hertha.at/noch-einmal-alles-reinwerfen-fch-vor-skn/',
    'name': 'FC Hertha Wels: 13. Dezember 2026, 10:30 Uhr, Livestream LAOLA1',
    'additionalSources': [
        {'url': 'https://www.bundesliga.at/de/spielbericht/saison-2026-2027/56917/vorbericht',
         'name': 'Österreichische Bundesliga: bestätigte Partie, Uhrzeit und LAOLA1'},
        {'url': 'https://fussballgucken.info/sender/laola1-livestream',
         'name': 'Aktueller Senderplan: LAOLA1 und OneFootball für diese Partie'},
    ],
}

# MLS and Apple TV Germany confirm these cross-midnight playoff broadcasts.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-13',
  'time': '00:30',
  'competition': 'Major League Soccer (MLS)',
  'country': 'USA',
  'home': 'New England Revolution',
  'away': 'Charlotte FC',
  'channels': ['Apple TV'],
  'sources': [{'url': 'https://www.mlssoccer.com/news/audi-2026-mls-cup-playoffs-conference-final-matchups-schedule',
               'name': 'MLS: bestätigte Playoff-Partie, Anstoßzeit (nach Europe/Berlin umgerechnet) und '
                       'Apple TV'},
              {'url': 'https://tv.apple.com/de/sporting-event/new-england-revolution---charlotte-fc/umc.cse.5daszus9ryen7mff54c6zpqy3?ctx_brand=tvs.sbd.7000',
               'name': 'Apple TV Deutschland: bestätigte Videoübertragung dieser Partie im kostenpflichtigen '
                       'Abonnement'}],
  'channelLinks': {'Apple TV': 'https://tv.apple.com/de/sporting-event/new-england-revolution---charlotte-fc/umc.cse.5daszus9ryen7mff54c6zpqy3?ctx_brand=tvs.sbd.7000'}},
 {'date': '2026-12-13',
  'time': '03:00',
  'competition': 'Major League Soccer (MLS)',
  'country': 'USA',
  'home': 'Vancouver Whitecaps',
  'away': 'St. Louis City',
  'channels': ['Apple TV'],
  'sources': [{'url': 'https://www.mlssoccer.com/news/audi-2026-mls-cup-playoffs-conference-final-matchups-schedule',
               'name': 'MLS: bestätigte Playoff-Partie, Anstoßzeit (nach Europe/Berlin umgerechnet) und '
                       'Apple TV'},
              {'url': 'https://tv.apple.com/de/sporting-event/vancouver-whitecaps-fc---st-louis-city-fc/umc.cse.2jz6b7jfrel4hexpkrud3djp6?ctx_brand=tvs.sbd.7000',
               'name': 'Apple TV Deutschland: bestätigte Videoübertragung dieser Partie im kostenpflichtigen '
                       'Abonnement'}],
  'channelLinks': {'Apple TV': 'https://tv.apple.com/de/sporting-event/vancouver-whitecaps-fc---st-louis-city-fc/umc.cse.2jz6b7jfrel4hexpkrud3djp6?ctx_brand=tvs.sbd.7000'}},
 {'date': '2026-12-19',
  'time': '03:00',
  'competition': 'Major League Soccer (MLS)',
  'country': 'USA',
  'home': 'Vancouver Whitecaps',
  'away': 'New England Revolution',
  'channels': ['Apple TV'],
  'sources': [{'url': 'https://www.mlssoccer.com/news/vancouver-whitecaps-fc-to-host-the-new-england-revolution-in-2026-mls-cup-presented-by-audi',
               'name': 'MLS: bestätigte Playoff-Partie, Anstoßzeit (nach Europe/Berlin umgerechnet) und '
                       'Apple TV'},
              {'url': 'https://tv.apple.com/de/sporting-event/vancouver-whitecaps-fc---new-england-revolution/umc.cse.64ubhyjt6dk5ffqapfhfetvn9?ctx_brand=tvs.sbd.7000',
               'name': 'Apple TV Deutschland: bestätigte Videoübertragung dieser Partie im kostenpflichtigen '
                       'Abonnement'}],
  'channelLinks': {'Apple TV': 'https://tv.apple.com/de/sporting-event/vancouver-whitecaps-fc---new-england-revolution/umc.cse.64ubhyjt6dk5ffqapfhfetvn9?ctx_brand=tvs.sbd.7000'}}]

# Exact EFL Friday selection confirmed by Sky, including German free video streams.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2026-12-18',
  'time': '21:00',
  'competition': 'EFL Championship (England)',
  'country': 'England',
  'home': 'West Bromwich Albion',
  'away': 'Sheffield United',
  'channels': ['Sky Sport Premier League', 'WOW', 'skysport.de', 'Sky Sport (YouTube)', 'Sky Sport App'],
  'freeChannels': ['skysport.de', 'Sky Sport (YouTube)', 'Sky Sport App'],
  'sources': [{'url': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-championship-league-one-league-two-kostenlos-im-stream/13569953/34174',
               'name': 'Sky: bestätigter kostenloser Stream am 18. Dezember, Anstoß 21:00 Uhr, Sendestart '
                       '20:55 Uhr'},
              {'url': 'https://hospitality.wba.co.uk/selection/event/date?gtmStepTracking=true&lang=en&productId=10229260902524',
               'name': 'West Bromwich Albion: offizieller Termin am 18. Dezember 2026, 20:00 Uhr britischer '
                       'Zeit (21:00 Uhr Europe/Berlin)'}],
  'channelLinks': {'skysport.de': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-championship-league-one-league-two-kostenlos-im-stream/13569953/34174',
                   'Sky Sport App': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-championship-league-one-league-two-kostenlos-im-stream/13569953/34174',
                   'Sky Sport (YouTube)': 'https://www.youtube.com/@SkySportDE/streams'}}]

# The organiser confirms 19:00 in Kuwait (17:00 Europe/Berlin), not FuGu's 16:00.
VERIFIED_KICKOFFS['https://fussballgucken.info/match/200364/saudi-super-cup/n-n-n-n'] = (
    '2026-12-23', '17:00', 'https://webook.com/en/page/saudi-super-cup-2026')


# CAF's match centre gives UTC fixtures; three new FuGu listings still use
# provisional Friday/17:00 slots. Keep the confirmed Berlin dates on refresh.
VERIFIED_KICKOFFS.update({
    'https://fussballgucken.info/match/200680/caf-champions-league/club-africain-mc-alger': (
        '2026-12-19', '17:00', 'https://www.cafonline.com/en/caf-champions-league/'),
    'https://fussballgucken.info/match/200686/caf-champions-league/esperance-tunis-petro-atletico-de-luanda': (
        '2026-12-18', '20:00', 'https://www.cafonline.com/en/caf-champions-league/'),
    'https://fussballgucken.info/match/200687/caf-champions-league/mas-fes-horoya-ac': (
        '2026-12-19', '20:00', 'https://www.cafonline.com/en/caf-champions-league/'),
})

# Import the original guide day while an officially moved fixture is still current.
RESCHEDULED_SOURCE_DATES = {
    'https://fussballgucken.info/match/200680/caf-champions-league/club-africain-mc-alger': '2026-12-18',
    'https://fussballgucken.info/match/200687/caf-champions-league/mas-fes-horoya-ac': '2026-12-18',
}

def source_dates_for(dates):
    return sorted(set(dates) | {source_date for url, source_date in RESCHEDULED_SOURCE_DATES.items()
                              if VERIFIED_KICKOFFS[url][0] in dates})

# Sky's dated Boxing Day guide confirms individual German live feeds.
for _slug, _channel in {
    'aston-villa-leeds-united': 'Sky Sport Premier League',
    'fc-everton-afc-sunderland': 'Sky Sport 2',
    'fc-fulham-brighton-and-hove-albion': 'Sky Sport Mix',
    'ipswich-town-brentford-fc': 'Sky Sport 3',
    'tottenham-hotspur-afc-bournemouth': 'Sky Sport 1',
    'hull-city-afc-fc-liverpool': 'Sky Sport Premier League',
    'newcastle-united-manchester-city': 'Sky Sport Premier League',
}.items():
    _ids = {'aston-villa-leeds-united': 193595, 'fc-everton-afc-sunderland': 193598,
            'fc-fulham-brighton-and-hove-albion': 193599, 'ipswich-town-brentford-fc': 193601,
            'tottenham-hotspur-afc-bournemouth': 193604, 'hull-city-afc-fc-liverpool': 193600,
            'newcastle-united-manchester-city': 193603}
    VERIFIED_BROADCASTS[('2026-12-26', f'https://fussballgucken.info/match/{_ids[_slug]}/premier-league-england/{_slug}')] = {
        'channels': [_channel, 'WOW'],
        'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
        'url': 'https://sport.sky.de/fussball/artikel/premier-league-boxing-day-live-uebertragung-im-tv-stream/12500687/34356',
        'name': 'Sky: bestätigte individuelle Livekanäle am Boxing Day; Stream bei WOW',
    }

# Sunday live feeds confirmed by Sky's dated Boxing Day schedule.
for _id, _slug in [(193596, 'coventry-city-fc-chelsea'),
                   (193602, 'manchester-united-nottingham-forest'),
                   (193597, 'crystal-palace-fc-arsenal')]:
    VERIFIED_BROADCASTS[('2026-12-27', f'https://fussballgucken.info/match/{_id}/premier-league-england/{_slug}')] = {
        'channels': ['Sky Sport Premier League', 'WOW'],
        'channelLinks': {'WOW': 'https://www.wowtv.de/live-sport/premier-league'},
        'url': 'https://sport.sky.de/fussball/artikel/premier-league-boxing-day-live-uebertragung-im-tv-stream/12500687/34356',
        'name': 'Sky: bestätigte Liveübertragung am 27. Dezember, auch bei WOW',
    }


# Preserve the confirmed linear DAZN feed when the source's daily cache lags
# behind its live detail page (checked on 21 December).
VERIFIED_BROADCASTS[('2026-12-21', 'https://fussballgucken.info/match/196089/saudi-professional-league/al-riyadh-sc-al-hilal-riad')] = {
    'channels': ['DAZN', 'DAZN 1'],
    'url': 'https://fussballgucken.info/match/196089/saudi-professional-league/al-riyadh-sc-al-hilal-riad',
    'name': 'FuGu-Übertragungsdetails: DAZN 1 und DAZN, am 21. Dezember bestätigt',
}
# The final now has named teams and a new source slug; its confirmed kickoff
# remains 19:00 Kuwait / 17:00 Europe/Berlin.
VERIFIED_KICKOFFS['https://fussballgucken.info/match/200364/saudi-super-cup/al-ahli-sfc-al-nassr-fc'] = (
    '2026-12-23', '17:00', 'https://webook.com/en/page/saudi-super-cup-2026')


# Sky's dated Boxing Day schedule assigns these simultaneous individual games
# to Mix/1/2/3. Do not copy the guide's generic Premier League feed to each game.
for _id, _slug in [(193598, 'fc-everton-afc-sunderland'),
                   (193599, 'fc-fulham-brighton-and-hove-albion'),
                   (193601, 'ipswich-town-brentford-fc'),
                   (193604, 'tottenham-hotspur-afc-bournemouth')]:
    EXCLUDED_BROADCASTS[('2026-12-26', f'https://fussballgucken.info/match/{_id}/premier-league-england/{_slug}')] = {'Sky Sport Premier League'}

# FuGu detail checked on 24 December: linear DAZN 1 video feed in addition to streaming.
VERIFIED_BROADCASTS[('2026-12-31', 'https://fussballgucken.info/match/200828/saudi-professional-league/al-ittihad-al-taawoun-fc')] = {
    'channels': ['DAZN', 'DAZN 1'],
    'url': 'https://fussballgucken.info/match/200828/saudi-professional-league/al-ittihad-al-taawoun-fc',
    'name': 'FuGu: DAZN und DAZN 1 für Al-Ittihad – Al-Taawoun am 31. Dezember bestätigt',
}

# Sky confirms all seven January 2 games live; FuGu has only CH feeds so far.
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193618/premier-league-england/brighton-and-hove-albion-manchester-united')] = {'channels': ['WOW', 'Sky Sport UHD'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193624/premier-league-england/afc-sunderland-hull-city-afc')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193617/premier-league-england/brentford-fc-crystal-palace')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193616/premier-league-england/fc-arsenal-ipswich-town')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193621/premier-league-england/fc-liverpool-coventry-city')] = {'channels': ['WOW', 'Sky Sport UHD'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193623/premier-league-england/nottingham-forest-fc-fulham')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}
VERIFIED_BROADCASTS[('2027-01-02', 'https://fussballgucken.info/match/193615/premier-league-england/afc-bournemouth-aston-villa')] = {'channels': ['WOW', 'Sky Sport UHD'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am 2. Januar'}

VERIFIED_ADDITIONAL_FIXTURES.extend([{'date': '2027-01-01', 'time': '13:30', 'home': 'FC Millwall', 'away': 'Wolverhampton Wanderers', 'competition': 'EFL Championship (England)', 'country': 'England', 'channels': ['WOW'], 'sources': [{'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am Neujahrstag'}, {'url': 'https://sport.sky.de/fussball/millwall-vs-wolverhampton/560791', 'name': 'Sky: Anstoßzeit und Partie bestätigt'}]}, {'date': '2027-01-01', 'time': '16:00', 'home': 'AFC Wrexham', 'away': 'Bolton Wanderers', 'competition': 'EFL Championship (England)', 'country': 'England', 'channels': ['WOW'], 'sources': [{'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am Neujahrstag'}, {'url': 'https://sport.sky.de/fussball/wrexham-vs-bolton/tabelle/560797', 'name': 'Sky: Anstoßzeit und Partie bestätigt'}]}, {'date': '2027-01-01', 'time': '18:30', 'home': 'FC Burnley', 'away': 'Sheffield United', 'competition': 'EFL Championship (England)', 'country': 'England', 'channels': ['WOW'], 'sources': [{'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung am Neujahrstag'}, {'url': 'https://sport.sky.de/fussball/burnley-vs-sheff-utd/560788', 'name': 'Sky: Anstoßzeit und Partie bestätigt'}]}])

VERIFIED_BROADCASTS[('2027-01-03', 'https://fussballgucken.info/match/193619/premier-league-england/fc-chelsea-newcastle-united')] = {'channels': ['WOW', 'Sky Sport UHD'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung in UHD am 3. Januar'}
VERIFIED_BROADCASTS[('2027-01-03', 'https://fussballgucken.info/match/193622/premier-league-england/manchester-city-tottenham-hotspur')] = {'channels': ['WOW', 'Sky Sport UHD'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: bestätigte Liveübertragung in UHD am 3. Januar'}

VERIFIED_BROADCASTS[('2027-01-05', 'https://fussballgucken.info/match/200900/freundschaftsspiel/fc-bayern-muenchen-ajax-amsterdam')] = {'channels': ['ProSieben', 'ProSieben (Joyn)'], 'freeChannels': {'ProSieben', 'ProSieben (Joyn)'}, 'url': 'https://ran.joyn.de/sports/fussball/freundschaft/fc-bayern-muenchen-vs-ajax-amsterdam-live-freundschaftsspiel-in-nairobi-im-free-tv-auf-prosieben-und-im-kostenlosen-joyn-stream-235037', 'name': 'ran/Joyn: 5. Januar, Anstoß 18:15 Uhr, ProSieben und Joyn kostenlos'}
VERIFIED_BROADCASTS[('2027-01-05', 'https://fussballgucken.info/match/193626/premier-league-england/brighton-and-hove-albion-afc-bournemouth')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: alle Spiele am 5. Januar live; Arsenal–Brentford zusätzlich in UHD'}
VERIFIED_BROADCASTS[('2027-01-05', 'https://fussballgucken.info/match/193625/premier-league-england/fc-arsenal-brentford-fc')] = {'channels': ['WOW', 'Sky Sport UHD'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: alle Spiele am 5. Januar live; Arsenal–Brentford zusätzlich in UHD'}
VERIFIED_BROADCASTS[('2027-01-05', 'https://fussballgucken.info/match/193627/premier-league-england/fc-everton-aston-villa')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: alle Spiele am 5. Januar live; Arsenal–Brentford zusätzlich in UHD'}
VERIFIED_BROADCASTS[('2027-01-05', 'https://fussballgucken.info/match/193628/premier-league-england/nottingham-forest-hull-city-afc')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: alle Spiele am 5. Januar live; Arsenal–Brentford zusätzlich in UHD'}
VERIFIED_BROADCASTS[('2027-01-05', 'https://fussballgucken.info/match/193629/premier-league-england/afc-sunderland-fc-liverpool')] = {'channels': ['WOW'], 'url': 'https://sport.sky.de/fussball/artikel/premier-league-am-boxing-day-2026-sky-sport-zeigt-bis-anfang-2027-40-spiele-live-alle-termine-konferenzen-und-highlights/13626428/34174', 'name': 'Sky: alle Spiele am 5. Januar live; Arsenal–Brentford zusätzlich in UHD'}

VERIFIED_KICKOFFS['https://fussballgucken.info/match/200724/a-league-australien/melbourne-victory-wellington-phoenix'] = ('2026-12-29', '09:45', 'https://melbournevictory.com.au/news/victory-womens-fixture-with-phoenix-postponed/')


# Sky confirms the New Year's Day EFL match as a free video stream.
for fixture in VERIFIED_ADDITIONAL_FIXTURES:
    if (fixture['date'], fixture['home'], fixture['away']) == ('2027-01-01', 'FC Millwall', 'Wolverhampton Wanderers'):
        fixture['channels'] = ['WOW', 'skysport.de', 'Sky Sport (YouTube)', 'Sky Sport App']
        fixture['freeChannels'] = ['skysport.de', 'Sky Sport (YouTube)', 'Sky Sport App']
        fixture['sources'].append({'url': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-championship-league-one-league-two-kostenlos-im-stream/13569953/34174', 'name': 'Sky: 1. Januar 2027, 13:30 Uhr; kostenlos auf YouTube, skysport.de und Sky Sport App'})
        fixture['channelLinks'] = {'skysport.de': 'https://sport.sky.de/fussball/artikel/efl-live-auf-sky-sport-championship-league-one-league-two-kostenlos-im-stream/13569953/34174', 'Sky Sport (YouTube)': 'https://www.youtube.com/@skysportde/streams'}

# Club-confirmed video broadcasts missing from the daily control schedule.
VERIFIED_ADDITIONAL_FIXTURES += [{'date': '2027-01-09', 'time': '09:30', 'competition': 'Freundschaftsspiel', 'country': 'International', 'home': 'Hannover 96', 'away': 'SV Waldhof Mannheim', 'channels': ['96TV'], 'channelLinks': {'96TV': 'https://www.youtube.com/user/hannover96tv'}, 'sources': [{'url': 'https://www.hannover96.de/newscenter/news/details/37867-bei-doppeltest-in-belek-hannover-96-trifft-im-trainingslager-unter-anderem-auf-oesterreichischen-champions-league-teilnehmer.html', 'name': 'Hannover 96: Doppeltest am 9. Januar; Anstoßzeiten MEZ und geplante 96TV-Livestreams'}, {'url': 'https://www.hannover96.de/96-medien/social-media-96tv', 'name': 'Hannover 96: offizieller 96TV-Videokanal'}]}, {'date': '2027-01-09', 'time': '13:30', 'competition': 'Freundschaftsspiel', 'country': 'International', 'home': 'Hannover 96', 'away': 'LASK', 'channels': ['96TV'], 'channelLinks': {'96TV': 'https://www.youtube.com/user/hannover96tv'}, 'sources': [{'url': 'https://www.hannover96.de/newscenter/news/details/37867-bei-doppeltest-in-belek-hannover-96-trifft-im-trainingslager-unter-anderem-auf-oesterreichischen-champions-league-teilnehmer.html', 'name': 'Hannover 96: Doppeltest am 9. Januar; Anstoßzeiten MEZ und geplante 96TV-Livestreams'}, {'url': 'https://www.hannover96.de/96-medien/social-media-96tv', 'name': 'Hannover 96: offizieller 96TV-Videokanal'}, {'url': 'https://www.lask.at/de/a/matches/pros/fixtures/2026-2027', 'name': 'LASK: offizieller Testspieltermin am 9. Januar um 13:30 Uhr'}]}]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--today')
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.today) if args.today else dt.datetime.now(ZoneInfo('Europe/Berlin')).date()
    dates = [(today + dt.timedelta(days=i)).isoformat() for i in range(8)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = [g for day in pool.map(read_day, source_dates_for(dates)) for g in day]
    # Official rescheduling may move a listing beyond the rolling window.
    rows = [g for g in rows if g['date'] in dates]
    # A source can list the same fixture separately for different broadcasters.
    source_fixtures = {}
    for row in rows:
        for side in ('home', 'away'):
            row[side] = TEAM_NAME_ALIASES.get(row[side], row[side])
        key = (row['date'], row['time'], row['home'], row['away'])
        current = source_fixtures.setdefault(key, row)
        if current is row:
            continue
        if (current['competition'], current['country']) != (row['competition'], row['country']):
            raise ValueError(f'Conflicting source fixtures: {key}')
        current['channels'] = list(dict.fromkeys(current['channels'] + row['channels']))
        if any('unbekannt' not in channel.lower() for channel in current['channels']):
            current['channels'] = [channel for channel in current['channels'] if 'unbekannt' not in channel.lower()]
        groups = groups_for(current['channels'])
        if 'free' in current['groups'] or 'free' in row['groups']:
            groups = list(dict.fromkeys(groups + ['free']))
        current['groups'] = groups
        current['sources'] += [source for source in row['sources'] if source not in current['sources']]
        if row.get('channelLinks'):
            current['channelLinks'] = {**current.get('channelLinks', {}), **row['channelLinks']}
    rows = list(source_fixtures.values())
    known = {fixture_key(g): g for g in rows}
    for fixture in VERIFIED_ADDITIONAL_FIXTURES:
        if fixture['date'] not in dates:
            continue
        key = fixture_key(fixture)
        current = known.get(key)
        if current is None:
            current = dict(fixture, groups=groups_for(fixture['channels']),
                           verifiedAt=dt.datetime.now(dt.timezone.utc).isoformat())
            rows.append(current)
            known[key] = current
        else:
            current['channels'] = list(dict.fromkeys(
                [c for c in current['channels'] if 'unbekannt' not in c.lower()] + fixture['channels']))
            current['groups'] = groups_for(current['channels'])
            current['sources'] += [s for s in fixture['sources'] if s not in current['sources']]
            if fixture.get('channelLinks'):
                current['channelLinks'] = {**current.get('channelLinks', {}), **fixture['channelLinks']}
        # Free access is specific to the confirmed event, never to the whole provider.
        current.pop('freeChannels', None)
        if set(fixture.get('freeChannels', [])).intersection(current['channels']) and 'free' not in current['groups']:
            current['groups'].append('free')
    rows = [g for g in rows if (g['date'], g['home'], g['away']) not in CANCELLED_FIXTURES]
    rows.sort(key=lambda g:(g['date'],g['time'],g['home'],g['away']))
    keys = [(g['date'],g['time'],g['home'],g['away']) for g in rows]
    if len(keys) != len(set(keys)): raise ValueError('Duplicate source fixtures')
    # Exact live channels from Sky's round-16 guide; PL also carries delayed replays.
    linear_channels = {
        ('2026-12-19', 'Leeds United'): 'Sky Sport Mix',
        ('2026-12-20', 'Nottingham Forest'): 'Sky Sport 6',
        ('2026-12-20', 'AFC Sunderland'): 'Sky Sport 7',
        ('2026-12-19', 'AFC Bournemouth'): None,
        ('2026-12-20', 'Brighton and Hove Albion'): None,
    }
    for g in rows:
        key = (g['date'], g['home'])
        if g['competition'] == 'Premier League (England)' and key in linear_channels:
            g['channels'] = [c for c in g['channels'] if c != 'Sky Sport Premier League']
            channel = linear_channels[key]
            if channel and channel not in g['channels']: g['channels'].append(channel)
            g['groups'] = groups_for(g['channels'])
            g['sources'].append({'url': 'https://sport.sky.de/fussball/artikel/premier-league-heute-live-9-spieltag-auf-sky-sport/12543485/34174',
                                 'name': 'Sky: exakter Livekanal; Bournemouth und Brighton auf Premier League nur zeitversetzt'})
    # Provider programmes distinguish DE individual feeds from the AT conference.
    conference_de = {'FK Kauno Zalgiris': 1, 'Ajax Amsterdam': 2,
                     'Atalanta Bergamo': 3, 'AS Monaco': 4, 'Roter Stern Belgrad': 5}
    conference_at = {'FK Kauno Zalgiris': 2, 'Ajax Amsterdam': 3,
                     'Atalanta Bergamo': 4, 'AS Monaco': 5, 'Roter Stern Belgrad': 6,
                     'FC Lugano': 7, 'Sporting Braga': 8}
    rtl_streams = {'KAA Gent', 'Panathinaikos Athen', 'FC Lugano',
                   'FC Twente Enschede', 'CS Universitatea Craiova'}
    for g in rows:
        if g['date'] != '2026-12-17' or g['competition'] != 'UEFA Conference League':
            continue
        home = g['home']
        if home not in conference_at and home not in rtl_streams:
            continue
        g['channels'] = [c for c in g['channels'] if not c.startswith('Sky Sport') and c not in ('WOW', 'WOW (AT)')]
        if home in conference_de:
            g['channels'] += [f'Sky Sport {conference_de[home]}', 'Sky Sport Mix', 'WOW']
        if home in conference_at:
            g['channels'] += ['Sky Sport Austria 1 (AT)', f'Sky Sport Austria {conference_at[home]} (AT)', 'WOW (AT)']
        if home in rtl_streams and 'RTL+' not in g['channels']:
            g['channels'].append('RTL+')
        g['groups'] = groups_for(g['channels'])
        g['sources'] += [
            {'url': 'https://www.sky.de/sport/fussball/uefa-europa-league-uefa-conference-league/sendeplan', 'name': 'Sky DE: Einzelspiele und Konferenz am 17. Dezember'},
            {'url': 'https://sport.sky.de/fussball/artikel/conference-league-4-spieltag-uebertragung-heute-live-auf-sky-sport/13574708/36990', 'name': 'Sky: bestätigte Einzelspiele bei Sky/WOW und RTL+'},
            {'url': 'https://www.wowtv.de/at/sport/fussball/uefa-conference-league', 'name': 'WOW Österreich: sieben Einzelspiele und Austria-1-Konferenz'}]
    target = ROOT / 'games.json'
    # Keep researched supplemental evidence for otherwise identical fixtures.
    old = {(g['date'],g['home'],g['away']):g for g in json.loads(target.read_text())}
    for g in rows:
        previous = old.get((g['date'],g['home'],g['away']), {})
        if previous.get('time') == g['time']:
            g['sources'] += [s for s in previous.get('sources',[]) if s not in g['sources']]
            links = {**previous.get('channelLinks', {}), **g.get('channelLinks', {})}
            if links:
                g['channelLinks'] = {c: link for c, link in links.items() if c in g['channels']}
    temporary = target.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
    temporary.replace(target)

if __name__ == '__main__': main()
