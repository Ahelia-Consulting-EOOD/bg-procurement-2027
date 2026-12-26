#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Builds the structured 2027 Public Procurement database (JSON + CSV + summary + compact
dashboard/data.js) from the raw CAIS EOP API downloads.

Performs:
- Official CPV division + code decoding
- Semantic business categorization (with deep IT sub-taxonomy, Architectural & Infrastructure
  Design taxonomy, Green/Sustainable Construction tagging, and Classified Info / ZZKI section)
- Extraction of structured tags from procurement titles & descriptions
- Duration normalization to months/days
- Integration of Art. 23 ZOP Preliminary Notices (2026-2027)
"""

import csv
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(BASE_DIR, "raw")
DATA_DIR = os.path.join(BASE_DIR, "data")
DASH_DIR = os.path.join(BASE_DIR, "dashboard")
MANIFEST_PATH = os.path.join(RAW_DIR, "fetch_manifest.json")

# Official CAIS EOP enum mappings (extracted from app.eop.bg Angular bundle)
TYPE_OF_CONTRACT_BG = {
    0: "Непосочен",
    1: "Услуги",
    2: "Доставки",
    3: "Строителство",
}

FUNDING_SOURCE_BG = {
    0: "Непосочен",
    1: "Средства от ЕС (изцяло или частично)",
    2: "Национален / собствен бюджет",
    3: "Друго финансиране",
}

DURATION_UNIT_BG = {
    0: "",
    1: "дни",
    2: "месеца",
    3: "години",
}

PIN_FORM_TYPE_BG = {
    1: "F01 – Обявление за предварителна информация (ОПИ)",
    4: "F04 – Периодично индикативно обявление (секторен)",
    7: "F07 – Квалификационна система (секторен)",
    8: "F08 – Обявление в профил на купувача",
    16: "F16 – ОПИ в областта на отбраната и сигурността",
    26: "T1 – ОПИ за договор за обществени услуги",
    43: "EF4 – eForm ОПИ (информационно, публичен)",
    44: "EF5 – eForm Периодично индикативно (секторен)",
    45: "EF6 – eForm ОПИ Отбрана и сигурност",
    46: "EF7 – eForm ОПИ за съкращаване на срокове (публичен)",
    47: "EF8 – eForm Периодично индикативно за съкр. срокове",
    48: "EF9 – eForm ОПИ за съкр. срокове (Отбрана и сигурност)",
    49: "EF10 – eForm ОПИ за обявяване на състезание (публичен)",
    50: "EF11 – eForm Периодично индикативно за състезание",
    51: "EF12 – eForm ОПИ за социални/спец. услуги",
    52: "EF13 – eForm Периодично индикативно соц. услуги",
    53: "EF15 – eForm Квалификационна система (секторен)",
    80: "E1 – eForm Предварителна пазарна консултация",
}

PROCEDURE_TYPE_BG = {
    0: "Непосочен",
    1: "Частна / специфична",
    2: "Открита процедура",
    3: "Ограничена процедура",
    4: "Състезателна процедура с договаряне",
    5: "Договаряне с предварителна покана за участие",
    6: "Състезателен диалог",
    7: "Партньорство за иновации",
    8: "Ускорена ограничена процедура",
    9: "Договаряне без предварително обявление",
    10: "Ускорена процедура на договаряне",
    11: "Конкурс за проект",
    12: "Публично състезание",
    13: "Пряко договаряне",
    14: "Събиране на оферти с обява",
    15: "Покана до определени лица",
    16: "Вътрешен конкурентен избор (по РС)",
    17: "Квалификационна система",
    18: "Динамична система за покупки (ДСП)",
    25: "Извън обхвата на ЗОП / специфичен ред",
    26: "Директно възлагане (чл. 20, ал. 4, 6 и 8)",
}

# Procedure buckets for fast filtering
PROCEDURE_GROUP = {
    2: "Големи процедури по ЗОП",
    3: "Големи процедури по ЗОП",
    4: "Големи процедури по ЗОП",
    5: "Големи процедури по ЗОП",
    6: "Големи процедури по ЗОП",
    7: "Големи процедури по ЗОП",
    8: "Големи процедури по ЗОП",
    9: "Договаряне без обявление / пряко",
    10: "Големи процедури по ЗОП",
    11: "Конкурс за проект",
    12: "Публично състезание",
    13: "Договаряне без обявление / пряко",
    14: "Събиране на оферти / Покана (чл. 20, ал. 3)",
    15: "Събиране на оферти / Покана (чл. 20, ал. 3)",
    16: "Рамково споразумение / ДСП / КС",
    17: "Рамково споразумение / ДСП / КС",
    18: "Рамково споразумение / ДСП / КС",
    25: "Извън обхвата на ЗОП / спец. ред",
    26: "Директно възлагане (чл. 20, ал. 4/6/8)",
}

# Official CPV 2-digit Divisions in Bulgarian
CPV_DIVISIONS = {
    "03": "Селскостопански, горски и рибни продукти",
    "09": "Петролни продукти, горива, електроенергия и др.",
    "14": "Продукти на минното дело и кариерите",
    "15": "Хранителни продукти, напитки и тютюн",
    "16": "Селскостопански машини",
    "18": "Облекло, обувки и аксесоари",
    "19": "Кожа, текстил, пластмаса и каучук",
    "22": "Печатни изделия и свързани продукти",
    "24": "Химически продукти",
    "30": "Офис и компютърно оборудване и консумативи",
    "31": "Електрически машини, апаратура и консумативи",
    "32": "Радио-, ТВ, комуникационно и телекомуникационно оборудване",
    "33": "Медицинско оборудване, лекарства и лични грижи",
    "34": "Транспортно оборудване и помощни изделия",
    "35": "Оборудване за сигурност, противопожарно, полицейско и отбранително",
    "37": "Музикални, спортни, игрови и художествени изделия",
    "38": "Лабораторни, оптични и прецизни уреди",
    "39": "Мебели, обзавеждане, битови уреди и почистващи препарати",
    "41": "Събрана и пречистена вода",
    "42": "Промишлени машини",
    "43": "Машини за минно дело, кариери и строителство",
    "44": "Строителни конструкции и материали",
    "45": "Строителни и монтажни работи (СМР)",
    "48": "Софтуерни пакети и информационни системи",
    "50": "Услуги по ремонт и техническо поддържане",
    "51": "Услуги по инсталиране (без софтуер)",
    "55": "Хотелски, ресторантски и кетъринг услуги",
    "60": "Транспортни услуги (без отпадъци)",
    "63": "Спомагателни транспортни услуги и туристически агенции",
    "64": "Пощенски и далекосъобщителни услуги",
    "65": "Комунални услуги (вода, газ, електроенергия)",
    "66": "Финансови и застрахователни услуги",
    "70": "Услуги, свързани с недвижими имоти",
    "71": "Архитектурни, строителни, инженерни и инспекционни услуги",
    "72": "Информационни технологии: консултации, разработка, софтуер и поддръжка",
    "73": "Научноизследователски и развойни услуги",
    "75": "Услуги на публичната администрация, отбраната и социалното осигуряване",
    "76": "Услуги, свързани с нефтената и газовата промишленост",
    "77": "Селскостопански, горски, градинарски и аквакултурни услуги",
    "79": "Бизнес услуги: правни, маркетинг, консултации, печат, охрана",
    "80": "Услуги в областта на образованието и обучението",
    "85": "Здравни и социални услуги",
    "90": "Канализация, отпадъци, почистване и екологични услуги",
    "92": "Услуги в областта на отдиха, културата и спорта",
    "98": "Други обществени, социални и персонални услуги",
}

# --- REGEX PATTERNS FOR SEMANTIC CLASSIFICATION ---

def rx(pattern):
    return re.compile(pattern, re.IGNORECASE | re.UNICODE)

# 1. ZZKI / Classified Information & Defense Security
ZZKI_DIRECT_PATTERNS = [
    ("ЗЗКИ / Класифицирана информация", rx(r"\bззки\b|класифициран[аоия\w]*\s+информац|допуск\s+до\s+класифициран|регистратура\s+за\s+класифициран|защита\s+на\s+класифициран|ниво\s+на\s+класификац")),
    ("Гриф / Секретност / ЗСП", rx(r"строго\s+секрет|поверителн[аои]\s+(?:информац|данн|документ|режим)|за\s+служебно\s+ползване|\bзсп\b|гриф\s+за\s+сигурност|секретн[аои]\s+(?:деловод|информац|поръчк|комуникац|обект|помещен)")),
    ("Отбрана и сигурност (чл. 148–175 ЗОП / НАТО)", rx(r"чл\.\s*1(?:4[89]|5\d|6\d|7[0-5])\b[^.,;]{0,30}\bзоп\b|областите\s+на\s+отбраната\s+и\s+сигурността|отбрана\s+и\s+сигурност|\bнато\b|\bnato\b|военн[аоия]\s+(?:техник|оборудван|имущест|комуникац|обект|летищ|авиац|кораб|формирован)|бойна\s+техника|боеприпас|въоръжен\w*\s+(?:сил|формирован)|превъоръжаван|въоръжение|бронежилет|специалн[аои]\s+разузнавателн|\bсрс\b")),
    ("Криптография / TEMPEST / Защитени АИС", rx(r"криптограф|tempest|темпест|електромагнитн[аои]\s+излъчван|акредитац\w*\s+на\s+(?:аис|мреж|систем)|защитен[аои]\s+(?:аис|комуникац|мреж|зон)|комуникационна\s+сигурност|комсек|\bcomsec\b|\binfosec\b")),
]

# 2. Deep IT & Digitalization Subcategories
IT_CYBER_RX = rx(r"киберсигурност|информационн[аои]\s+сигурност|мрежов[аои]\s+сигурност|защитн[аои]\s+стен|firewall|антивирус|antivirus|\bsoc\b|\bsiem\b|\bedr\b|\bxdr\b|\bdlp\b|\bmdr\b|\biam\b|\bpam\b|\bwaf\b|\bddos\b|\bnis2\b|\bзкс\b|тест\w*\s+за\s+проникван|пентест|pentest|penetration|уязвимост\w*\s+(?:на\s+)?(?:информац|мреж|систем|софтуер)|криптограф|\bкеп\b|\bpki\b|квалифициран[аои]\s+електрон\w*\s+подпис|удостоверителн[аои]\s+услуг|електронен\s+печат|резервно\s+копир|backup|аварийно\s+възстановяване|disaster\s+recovery|защита\s+от\s+кибератак|сигурност\s+на\s+(?:мреж|информационн)")
IT_DEV_RX = rx(r"(?:разработ\w*|изграждан\w*|създаван\w*|проектиран\w*|надграждан\w*|доразвит\w*|модернизац\w*|внедряван\w*|разширяван\w*|програмиран\w*|развитие)\s+(?:на\s+)?(?:нов[аои]?\s+)?(?:софтуер|информационн\w*\s+систем|електрон\w*\s+(?:регистър|портал|услуг|платформ|систем|досие)|уеб\s*(?:сайт|портал|приложен)|мобилн\w*\s+приложен|модул|интерфейс|\bapi\b|регистър|баз[аи]\s+данни|\berp\b|\bcrm\b|\bbis\b|\bгис\b|\bgis\b|софтуерн\w*\s+(?:продукт|решени|систем|платформ|приложен))|софтуер\w*\s+разработ|персонализиран\w*\s+софтуер|изработване\s+на\s+(?:уеб|сайт|портал|софтуер|информационна\s+система)")
IT_LIC_RX = rx(r"(?:доставк\w*|закупуван\w*|предоставян\w*|подновяван\w*|абонамент\w*|осигуряван\w*)\s+(?:на\s+)?(?:софтуер|лиценз|софтуерн\w*\s+(?:продукт|лиценз|пакет|осигуряван)|право\s+на\s+ползване)|лиценз\w*\s+(?:за|на)\s+(?:софтуер|microsoft|oracle|sap|adobe|vmware|autocad|esri|arcgis|ibm|cisco|fortinet|palo\s*alto|veeam|citrix|red\s*hat|linux|windows|office|365|sql|zoom|bentley|revit|jira|atlassian|antivirus|eset|kaspersky|crowdstrike|sophos|trellix|check\s*point)|\bmicrosoft\b|\boracle\b|\bsap\b|\bvmware\b|\badobe\b|\besri\b|\barcgis\b|\bautocad\b|\bveeam\b|софтуерн[иа]\s+лиценз|\bsaas\b|абонамент\s+за\s+софтуер")
IT_MAINT_RX = rx(r"(?:поддръжк\w*|поддържан\w*|обслужван\w*|администриран\w*|съпорт|абонаментн\w*\s+поддръжк|извънгаранцион\w*|гаранцион\w*|техническ\w*\s+(?:поддръжк|помощ|обслужван))\s+[^.,;]{0,60}(?:софтуер|информационн\w*\s+систем|прилож\w*\s+систем|регистър|портал|уеб\s*сайт|модул|е-заседание|акстър|деловод\w*\s+систем|docuware|счетовод\w*\s+софтуер|болниц\w*\s+информационн|бис|мис|лис|his|pacs|erp|sap|oracle|база\s+данни|електрон\w*\s+систем)|поддръжка\s+на\s+лиценз|софтуерна\s+поддръжка")
IT_TELECOM_RX = rx(r"телекомуникац|далекосъобщителн|мобилн[аои]\s+(?:услуг|връзк|телефон|данн)|фиксиран[аои]\s+телефон|гласов[аои]\s+услуг|интернет\s+(?:достъп|свързаност|услуг)|пренос\s+на\s+данни|оптичн[аои]\s+(?:свързаност|мреж|трасе|кабел|влакн)|комуникационн[аои]\s+(?:мреж|свързаност|оборудван|услуг|систем)|мрежов[оаи]\s+оборудван|комутатор|маршрутизатор|суич|рутер|switch|router|wi-?fi|безжичн\w*\s+мреж|\blan\b|\bwan\b|\bvpn\b|\bmpls\b|\bvoip\b|телефонн[аои]\s+централ|радиокомуникац|радиостанц|tetra|тетра|видеоконферен")
IT_CLOUD_DATA_RX = rx(r"облачн\w*\s+(?:услуг|инфраструктур|решени|платформ|ресурс)|\bcloud\b|хостинг|колокац|colocation|дейта\s*център|дата\s*център|data\s*center|център\s+за\s+данни|изкуствен\s+интелект|\bai\b|машинно\s+обучение|анализ\s+на\s+данни|business\s+intelligence|\bbi\b|големи\s+данни|big\s+data|географск\w*\s+информационн|\bгис\b|\bgis\b|дигитализац\w*|цифровизац\w*|системн\w*\s+интеграц|ит\s+консултац|ит\s+одит|одит\s+на\s+(?:информационн|ит|мрежов)|интероперабилност|оперативна\s+съвместимост|електронно\s+управление")
IT_HW_RX = rx(r"компютърн\w*\s+(?:техник|оборудван|конфигурац|перифери|компонент|систем)|преносим\w*\s+компют|настолн\w*\s+компют|персонал\w*\s+компют|лаптоп|работн\w*\s+станц|сървър\w*|сторидж|storage|дисков\w*\s+масив|мрежов\w*\s+съхранен|\bмонитор(?:и|а|ът)?\b|таблет\w*|принтер\w*|скенер\w*\s+(?:за\s+документ|офис|а4|а3|баркод)|мултифункционалн\w*\s+устройств|копирн\w*\s+машин|тонер|консуматив\w*\s+за\s+(?:принтер|копир|печат|офис\s+техник)|хард\s*уер|хардуер|\bups\b|непрекъсваем\w*\s+захранван|интерактив\w*\s+диспле|проектор\w*|инфокиоск|киоск|пос\s*терминал|платеж\w*\s+терминал|баркод|rfid|ит\s+(?:оборудван|техник|инфраструктур|актив)|периферн\w*\s+устройств|интелигентн\w*\s+(?:транспортн|трафик)\w*\s+(?:систем|портал)")

# 3. Design & Architecture (Само проектиране и надзор) vs Design-Build Engineering (Инженеринг П+С)
DESIGN_BLDG_RX = rx(r"архитектурн\w*\s+проект|инвестицион\w*\s+проект\w*[^.;]{0,80}(?:сград|болниц|училищ|детск|административ|жилищ|обществен|спортн|зала|театър|музей|читалищ|дом|помещен|покрив|фасад|саниран|енергийн\w*\s+ефективност)|проектиран\w*[^.;]{0,70}(?:сград|болниц|клиник|училищ|детск|административ|обществен|спортн|зала|покрив|фасад|саниран|интериор|обновяван\w*\s+на\s+сград|реконструкц\w*\s+на\s+сград|ремонт\s+на\s+сград)|обследван\w*\s+за\s+енергийн\w*\s+ефективност|енергийн\w*\s+обследван|техническ\w*\s+паспорт\w*\s+(?:на\s+)?сград|архитектурн\w*\s+заснеман|конкурс\s+за\s+проект|авторски\s+надзор[^.;]{0,50}сград")
DESIGN_INFRA_RX = rx(r"(?:инвестицион\w*\s+проект|идеен\s+проект|техническ\w*\s+проект|работ\w*\s+проект|проектиран\w*|прединвестицион\w*\s+проучван|предпроект\w*\s+проучван)[^.;]{0,95}(?:път|магистрал|автомагистрал|улиц|булевард|кръстовищ|мост|виадукт|тунел|железопът|жп|метро|трамва|тролейбус|водопровод|канализац|вик|пречиствател|псов|язовир|диг|речн|пристанищ|летищ|газопровод|топлопровод|електропровод|подстанц|инфраструктур|парк|велоале|депо|осветлен|фотоволтаич|свлачищ|укрепван|линейн\w*\s+обект|съоръжени)|подробен\s+устройствен\s+план|\bпуп\b|парцелар\w*\s+план|общ\s+устройствен\s+план|\боуп\b|геодезическ\w*\s+(?:заснеман|проучван|услуг)|инженерно-?геоложк|хидрогеоложк|трасиране|кадастралн\w*\s+карт")
DESIGN_SUPERVISION_RX = rx(r"строител\w*\s+надзор|оценка\s+на\s+съответствието|инвеститорски\s+контрол|консултант\w*\s+по\s+(?:чл\.\s*166|зут)|независим\s+строителен\s+надзор|\bfidic\b|инженер\s+по\s+фидик")
DESIGN_GENERAL_RX = rx(r"инвестицион\w*\s+проект|техническ\w*\s+проект|работен\s+проект|идеен\s+проект|изготвяне\s+на\s+проект\w*|изработване\s+на\s+проект\w*|проектно-?проучвателн|проектантск\w*\s+услуг|проектиране\s+и\s+авторски\s+надзор|авторски\s+надзор")
ENGINEERING_DB_RX = rx(
    r"\bинженеринг\b|"
    r"проектиран\w*[^.;]{0,75}(?:строителств|смр|строително-?монтажн|изпълнение\s+на\s+смр|изграждан\w*\s+на\s+обект)|"
    r"(?:изготвян\w*|изработван\w*)\s+на\s+(?:инвестицион\w*\s+|техническ\w*\s+|работ\w*\s+)?проект[^.;]{0,75}(?:строителств|смр|строително-?монтажн|изпълнение\s+на\s+смр)|"
    r"(?:строителств|смр|изграждан\w*|реконструкц\w*)[^.;]{0,40}и\s+проектиран\w*"
)
ENGINEERING_SUP_EXCLUDE_RX = rx(
    r"строител\w*\s+надзор|оценка\s+на\s+съответствието|инвеститорски\s+контрол|независим\s+строителен|"
    r"консултант\w*\s+по\s+чл\.\s*166|инженер\s+по\s+фидик|\bfidic\b|тръжн\w*\s+документац|техническ\w*\s+спецификац\w*\s+за\s+възлагане"
)

# 4. Green / Sustainable Construction
GREEN_PATTERNS = [
    ("Енергийна ефективност / Саниране", rx(r"енергийн\w*\s+ефективност|саниран\w*|топлоизолац|енергоспестяващ|енергийн\w*\s+обследван|енергийн\w*\s+спестяван|близко\s+до\s+нулево|nzeb|пасивн\w*\s+сград|подмяна\s+на\s+дограма|мерки\s+за\s+енергийн")),
    ("ВЕИ / Фотоволтаици / Термопомпи", rx(r"фотоволтаич|\bфец\b|соларн\w*|слънчев\w*\s+(?:панел|колектор|инсталац|енерги|централ)|термопомп|геотермал|биомаса|\bвеи\b|възобновяем\w*\s+(?:енерги|източниц)|съхранение\s+на\s+(?:електрическ\w*\s+)?енергия|батерийн\w*\s+систем|енергиен\s+мениджмънт|зелен\s+водород|водородн")),
    ("Зелена мобилност / Електромобили / Зарядни", rx(r"зарядн\w*\s+(?:станц|инфраструктур|точк)|електробус|електрическ\w*\s+(?:автобус|превозн|автомобил|транспорт|тролейбус|мотрис)|електромобил|велоале|велосипедн\w*\s+(?:але|мреж|инфраструктур)|нулеви\s+емиси|нискоемисион|устойчив\w*\s+градск\w*\s+мобилност|зелен\w*\s+мобилност")),
    ("Устойчиво / Еко строителство, LED, ВиК и Зелена инфр.", rx(r"зелен\w*\s+(?:строителств|инфраструктур|коридор|покрив|площ|преход|енерги|сград)|устойчив\w*\s+(?:строителств|развити|градск|инфраструктур|управлени)|декарбонизац|климатичн\w*\s+(?:неутрал|устойчив|адаптац)|кръгов\w*\s+икономик|пречиствателн\w*\s+станц|\bпсов\b|рекултивац|компостиращ|сепариращ|анаеробн\w*\s+инсталац|\bled\b\s*осветлен|светодиодн\w*\s+осветлен|енергоефективн\w*\s+осветлен|озеленяван|паркоустройств|биологично\s+разнообразие|екологичн\w*\s+(?:строителств|решени|материал|инфраструктур)")),
]

# 5. Other Domain Regexes
CONSTR_ROAD_RX = rx(r"път(?:я|ят|ища|на|ни|но)|автомагистрал|магистрал|улиц|булевард|тротоар|мост(?:ове|а)?|виадукт|тунел|кръстовищ|кръгово|асфалт|пътна\s+маркировк|мантинел|зимно\s+поддържан|железопът|жп\s+|релсов\s+път|метро|метрополитен|метростанц|трамвай|пристанищ|кейов|писта")
CONSTR_WATER_RX = rx(r"водопровод|канализац|\bвик\b|пречиствателн|псов|язовир|язовирн|дига|корекция\s+на\s+рек|речн\w*\s+корит|отводняван|помпен\w*\s+станц|резервоар\s+за\s+вод|депо\s+за\s+отпадъц|рекултивац|хидротехнич|напоителн")
CONSTR_ENERGY_RX = rx(r"подстанц|електропровод|\bвл\s*\d+\s*kv|въздушн\w*\s+(?:електропровод|лини\w*\s*\d)|кабелн\w*\s+лини|трафопост|топлопровод|топлофикацион\w*\s+мреж|газопровод|компресорн\w*\s+станц|улично\s+осветлен|фотоволтаич\w*\s+(?:централ|инсталац|парк)|енергийн\w*\s+мреж|електроинсталац|отоплителн\w*\s+инсталац|котелн")
CONSTR_BLDG_RX = rx(r"\bсмр\b|строителн\w*-?монтажн|строителств|реконструкц|основен\s+ремонт|текущ\s+ремонт|ремонт\w*\s+(?:на|и)\s+(?:сград|помещен|покрив|фасад|отделен|клиник|училищ|детск|зала|офис|обект)|саниран|благоустрояван|изграждан\w*\s+на\s+(?:сград|корпус|детск|училищ|площад|парк|зала|обект)|обновяван\w*\s+на\s+(?:сград|обект)|преустройств")

HEALTH_RX = rx(r"лекарств|медикамент|медицинск\w*\s+(?:издели|консуматив|апаратур|оборудван|газ|кислород|техник|услуг)|реактив|ин\s*витро|лаборатор\w*\s+(?:реактив|консуматив)|имплант|стент|ендопротез|хирургич|рентген|томограф|ядрено-?магнитен|\bямр\b|скенер\s+(?:компютър|медицин)|ехограф|анестези|хемодиализ|кръвн\w*\s+продукт|ваксин|болниц|клинич|пациент|дезинфектант|стерилизац|трудова\s+медицина|профилактичн\w*\s+преглед")
ENERGY_FUEL_RX = rx(r"електрическ\w*\s+енерги|електроенерги|природен\s+газ|топлинн\w*\s+енерги|топлоенерги|горив\w*|бензин|дизел|автомобил\w*\s+горив|смазочн\w*\s+материал|масла\s+и\s+грес|въглищ|пелет|мазут|дърва\s+за\s+огрев|водоснабдяван\w*\s+и\s+канализац\w*\s+услуг|питейн\w*\s+вод")
TRANSPORT_RX = rx(r"автомобил|превозн\w*\s+средств|автобус|тролейбус|трамва|локомотив|вагон|мотрис|влак|подвижен\s+състав|резервн\w*\s+част\w*\s+за\s+(?:автомобил|мпс|автобус|техник|локомотив|вагон)|сервизн\w*\s+обслужван\w*\s+на\s+(?:автомобил|мпс)|гуми\s+за\s+(?:автомобил|мпс)|самолетн\w*\s+билет|пътническ\w*\s+превоз|транспортн\w*\s+услуг|куриерск|пощенск\w*\s+услуг|превоз\s+на\s+(?:пътниц|учениц|служител|товар)|\bмпс\b|специализиран\w*\s+техник|камион|багер|снегорин")
SECURITY_FACILITY_RX = rx(r"физическ\w*\s+охран|въоръжен\w*\s+охран|\bсот\b|сигнално-?охранителн|видеонаблюден|контрол\s+на\s+достъп|пожароизвестителн|пожарогасител|почистван\w*\s+(?:на\s+)?(?:сград|помещен|офис|улиц|обект)|хигиенизиран|дезинсекц|дератизац|\bддд\b|асансьор|климатичн\w*\s+(?:систем|инсталац|техник)|\bовк\b|поддръжк\w*\s+на\s+(?:сград|инсталац|помещен|асансьор|климатиц)|фасилити|управление\s+на\s+имот|наем\s+на\s+(?:помещен|сград|офис)")
CONSULT_FIN_RX = rx(r"застрахов|застрахователн|гражданска\s+отговорност|каско|правно\s+обслужван|правн\w*\s+(?:услуг|консултац|помощ)|адвокатск|процесуалн\w*\s+представителств|финансов\w*\s+одит|независим\w*\s+финансов\w*\s+одит|счетоводн|банков\w*\s+услуг|кредит|лизинг|оценителск|независим\w*\s+оценк|консултантск\w*\s+услуг|управление\s+на\s+проект|техническ\w*\s+помощ|анализ\s+и\s+оценк|проучван\w*\s+и\s+анализ|нотариалн|ваучер\w*\s+за\s+храна")
OFFICE_FOOD_RX = rx(r"канцеларск|копирн\w*\s+харти|офис\s+консуматив|хранителн\w*\s+продукт|храна\s+за|кетъринг|готова\s+храна|минерална\s+вода|трапезна\s+вода|хигиенн\w*\s+(?:материал|препарат)|почистващ\w*\s+препарат|работн\w*\s+облекл|униформен\w*\s+облекл|лични\s+предпазни\s+средства|печатн\w*\s+(?:издани|материал|услуг)|книг|брошур|бланки|формуляри|мебел|обзавеждан")
EDU_EVENT_RX = rx(r"обучени|квалификац|семинар|конференц|събити|организиран\w*\s+на\s+(?:събити|конференц|семинар|форум|кръгл)|хотелск\w*\s+настаняван|реклам|медийн|информационн\w*\s+кампани|публичност\s+и\s+визуализац|комуникационн\w*\s+кампани|преводаческ|писмен\w*\s+и\s+устн\w*\s+превод|културн|фестивал|изложб|спортн\w*\s+(?:събити|лагер|екипировк)|туристическ|маркетинг")
ECO_AGRI_RX = rx(r"дърводобив|лесокултур|сеч\s+и\s+извоз|горск\w*\s+(?:стопанств|територи|пътищ|разсадник|насаждени)|залесяван|отпадъц|сметосъбиран|сметоизвозван|обезвреждан\w*\s+на\s+отпадъц|опасн\w*\s+отпадъц|болничн\w*\s+отпадъц|екологич\w*\s+мониторинг|оценка\s+на\s+въздействието|\bовос\b|ветеринар|растителн\w*\s+защит|семен\w*|тор(?:ове|а)|фураж|рибарств|аквакултур|озеленяван|косене")

# Extra tag extractors
TAG_PATTERNS = [
    ("ПВУ", rx(r"\bпву\b|план\w*\s+за\s+възстановяване\s+и\s+устойчивост|механизм\w*\s+за\s+възстановяване")),
    ("Рамково споразумение", rx(r"рамков\w*\s+споразумени")),
    ("Поддръжка / Сервиз", rx(r"поддръжк|поддържан|сервизн|извънгаранцион|абонаментн\w*\s+обслужван")),
    ("Аварийни / Неотложни", rx(r"аварийн|неотложн|спешн\w*\s+ремонт|свлачищ")),
    ("AI / Автоматизация", rx(r"изкуствен\s+интелект|\bai\b|машинно\s+обучени|роботизир|автоматизац")),
    ("Облак / Cloud", rx(r"облачн|\bcloud\b|хостинг|колокац")),
    ("ГИС / Картография", rx(r"\bгис\b|\bgis\b|географск\w*\s+информационн|картограф|ортофото|кадастър")),
    ("Киберсигурност", rx(r"киберсигурност|информационн\w*\s+сигурност|\bsoc\b|\bsiem\b|firewall|антивирус|\bnis2\b")),
    ("Фотоволтаици / ВЕИ", rx(r"фотоволтаич|\bфец\b|соларн|термопомп|\bвеи\b")),
    ("Енергийна ефективност", rx(r"енергийн\w*\s+ефективност|саниран|топлоизолац")),
]


def classify_item(name: str, extra: str, cpv_code: str, cpv_kw: str, contract_type: int, is_security_org: bool):
    """Returns (category, subcategory, is_it, is_green_construction, green_tags, is_zzki, zzki_level, zzki_reasons, tags, is_engineering_db)."""
    full_text = f"{name or ''} {extra or ''}".strip()
    cpv = str(cpv_code or "").strip()
    cpv2 = cpv[:2] if len(cpv) >= 2 else ""
    cpv3 = cpv[:3] if len(cpv) >= 3 else ""
    cpv4 = cpv[:4] if len(cpv) >= 4 else ""

    # --- 1. ZZKI / Classified Info & Defense Security detection ---
    zzki_reasons = []
    for label, pat in ZZKI_DIRECT_PATTERNS:
        if pat.search(full_text):
            zzki_reasons.append(label)
    if cpv2 == "35" and any(k in full_text.lower() for k in ["отбран", "военен", "военн", "полиц", "оръж", "боеприп", "сигурност", "разузнаван", "специалн", "гранич", "крипто", "ззки"]):
        zzki_reasons.append("CPV 35 (Отбранително/сигурност)")
    if cpv4 == "7522":
        zzki_reasons.append("CPV 7522 (Услуги в областта на отбраната)")

    if zzki_reasons:
        is_zzki = True
        zzki_level = "direct"  # Explicit ZZKI / classified / defense-security indicators
    elif is_security_org:
        is_zzki = True
        zzki_level = "security_org"  # Procurement by security/defense institution (ДАНС/ДАР/ДАТО/МО/МВР/ДКИС/ВМА/Резерв)
        zzki_reasons = ["Възложител от сектор Сигурност и отбрана"]
    else:
        is_zzki = False
        zzki_level = "none"

    # --- 2. Green / Sustainable Construction detection ---
    green_tags = []
    for glabel, gpat in GREEN_PATTERNS:
        if gpat.search(full_text):
            green_tags.append(glabel)

    # Consider item "Green / Sustainable Construction" if it matches green patterns AND is in construction/infra/design/energy/transport/eco
    # Exclude fossil fuels (CPV 0913*) and industrial/nuclear main-equipment thermal insulation
    is_fossil_or_reactor = (cpv4 == "0913") or ("основно оборудване" in full_text.lower() and "касетъчна топлоизолация" in full_text.lower())
    is_construction_or_infra_context = (
        contract_type == 3
        or cpv2 in ("45", "71", "44", "31", "09", "34", "90")
        or bool(CONSTR_BLDG_RX.search(full_text) or CONSTR_ROAD_RX.search(full_text) or CONSTR_WATER_RX.search(full_text) or CONSTR_ENERGY_RX.search(full_text) or DESIGN_BLDG_RX.search(full_text) or DESIGN_INFRA_RX.search(full_text))
    )
    is_green_construction = (not is_fossil_or_reactor) and bool(green_tags) and (is_construction_or_infra_context or "Енергийна ефективност / Саниране" in green_tags or "ВЕИ / Фотоволтаици / Термопомпи" in green_tags or "Зелена мобилност / Електромобили / Зарядни" in green_tags)
    if not is_green_construction:
        green_tags = []

    # --- 3. Primary Semantic Category & Subcategory ---
    category = None
    subcategory = None
    is_it = False

    # A. Check IT & Digitalization FIRST (high precision, user's top interest)
    it_cpv = (cpv2 in ("48", "72") or cpv3 in ("302", "324", "325", "642") or cpv4 in ("5031", "5032", "5161"))
    cyber_hit = bool(IT_CYBER_RX.search(full_text))
    dev_hit = bool(IT_DEV_RX.search(full_text))
    lic_hit = bool(IT_LIC_RX.search(full_text))
    maint_hit = bool(IT_MAINT_RX.search(full_text))
    telecom_hit = bool(IT_TELECOM_RX.search(full_text))
    cloud_hit = bool(IT_CLOUD_DATA_RX.search(full_text))
    hw_hit = bool(IT_HW_RX.search(full_text))

    # Avoid false IT classification for medical devices, civil/railway construction works (CPV 45*), physical security guards (7971), or waste (90*)
    is_civil_works = (contract_type == 3 or cpv2 == "45") and (bool(CONSTR_ROAD_RX.search(full_text)) or bool(CONSTR_WATER_RX.search(full_text)) or bool(CONSTR_BLDG_RX.search(full_text)) or cpv4 == "4523")
    non_it_override = (
        (cpv2 == "33" and not (dev_hit or lic_hit or maint_hit or cyber_hit))
        or is_civil_works
        or (cpv2 in ("90", "79") and not (dev_hit or lic_hit or maint_hit or cyber_hit or cloud_hit or telecom_hit))
    )

    if not non_it_override and (it_cpv or cyber_hit or dev_hit or lic_hit or maint_hit or telecom_hit or cloud_hit or hw_hit):
        is_it = True
        category = "ИТ и дигитализация"
        if cyber_hit:
            subcategory = "Киберсигурност и инф. сигурност"
        elif dev_hit:
            subcategory = "Разработка на софтуер и ИС"
        elif lic_hit or cpv2 == "48":
            if maint_hit and not lic_hit:
                subcategory = "Поддръжка и обслужване на софтуер и ИС"
            else:
                subcategory = "Доставка на софтуер и лицензи"
        elif maint_hit or cpv4 in ("7225", "7226"):
            subcategory = "Поддръжка и обслужване на софтуер и ИС"
        elif cloud_hit or cpv4 in ("7231", "7232", "7241", "7251", "7222"):
            subcategory = "ИТ консултиране, облак, данни и интеграция"
        elif telecom_hit or cpv3 in ("324", "325", "642") or cpv2 == "32":
            subcategory = "Комуникации, мрежи и телекомуникации"
        elif hw_hit or cpv3 == "302" or cpv4 in ("5031", "5032"):
            subcategory = "Хардуер, сървъри и оборудване"
        elif cpv2 == "72":
            # Disambiguate remaining CPV 72*
            if cpv4 in ("7221", "7223", "7224", "7242"):
                subcategory = "Разработка на софтуер и ИС"
            else:
                subcategory = "ИТ консултиране, облак, данни и интеграция"
        else:
            subcategory = "Хардуер, сървъри и оборудване"

    # Detect true Design-Build Engineering (Инженеринг — проектиране + строителство/СМР)
    is_engineering_db = (
        bool(ENGINEERING_DB_RX.search(full_text))
        and not bool(ENGINEERING_SUP_EXCLUDE_RX.search(full_text))
        and (
            contract_type == 3
            or cpv2 == "45"
            or (bool(rx(r"\bинженеринг\b").search(full_text)) and not is_it)
        )
    )

    # B. Pure Design, Architecture & Supervision (Само проектиране и надзор — БЕЗ строителство/инженеринг П+С)
    if category is None and not is_engineering_db:
        is_design_cpv = (cpv2 == "71")
        bldg_d = bool(DESIGN_BLDG_RX.search(full_text))
        infra_d = bool(DESIGN_INFRA_RX.search(full_text))
        sup_d = bool(DESIGN_SUPERVISION_RX.search(full_text))
        gen_d = bool(DESIGN_GENERAL_RX.search(full_text))

        if is_design_cpv or (contract_type != 3 and (bldg_d or infra_d or sup_d or gen_d)):
            category = "Проектиране, архитектура и надзор"
            if sup_d or cpv3 == "715":
                subcategory = "Строителен надзор, оценка и консултации по ЗУТ"
            elif infra_d or (cpv4 in ("7132", "7135") and CONSTR_ROAD_RX.search(full_text)):
                subcategory = "Инфраструктурно и пътно проектиране (само проектиране)"
            elif bldg_d or cpv3 == "712":
                subcategory = "Архитектурно и сградно проектиране (само проектиране)"
            elif cpv4 in ("7131", "7132", "7133", "7135"):
                if CONSTR_BLDG_RX.search(full_text):
                    subcategory = "Архитектурно и сградно проектиране (само проектиране)"
                else:
                    subcategory = "Инфраструктурно и пътно проектиране (само проектиране)"
            elif cpv3 == "715" or sup_d:
                subcategory = "Строителен надзор, оценка и консултации по ЗУТ"
            elif cpv3 == "714":
                subcategory = "Инфраструктурно и пътно проектиране (само проектиране)"
            else:
                subcategory = "Инфраструктурно и пътно проектиране (само проектиране)" if (CONSTR_ROAD_RX.search(full_text) or CONSTR_WATER_RX.search(full_text) or CONSTR_ENERGY_RX.search(full_text)) else "Архитектурно и сградно проектиране (само проектиране)"

    # C. Construction, Renovations & Infrastructure (with dedicated Design-Build Engineering subcategory!)
    if category is None and (is_engineering_db or contract_type == 3 or cpv2 == "45" or (cpv2 == "44" and CONSTR_BLDG_RX.search(full_text)) or CONSTR_BLDG_RX.search(full_text)):
        category = "Строителство, ремонти и инфраструктура"
        if is_engineering_db:
            subcategory = "Инженеринг (проектиране + строителство)"
        elif CONSTR_ENERGY_RX.search(full_text) or cpv.startswith("452314") or cpv.startswith("452322") or (cpv4 in ("4531", "4533") and not CONSTR_BLDG_RX.search(full_text)):
            subcategory = "Енергийна и газова инфраструктура"
        elif CONSTR_WATER_RX.search(full_text) or cpv4 in ("4524", "4525") or cpv.startswith("452313") or cpv.startswith("452321"):
            subcategory = "ВиК, хидротехническа и екоинфраструктура"
        elif CONSTR_ROAD_RX.search(full_text) or cpv4 in ("4523", "4522"):
            subcategory = "Пътна и транспортна инфраструктура"
        else:
            subcategory = "Сгради, СМР и ремонти"

    # D. Healthcare, Pharmaceuticals & Medical Equipment
    if category is None and (cpv2 in ("33", "85") or HEALTH_RX.search(full_text)):
        category = "Здравеопазване, лекарства и мед. апаратура"
        if cpv3 == "336" or rx(r"лекарств|медикамент|ваксин|инфузион|антибиотик|онколог").search(full_text):
            subcategory = "Лекарства и медикаменти"
        elif cpv3 == "331" and rx(r"апаратур|оборудван|рентген|томограф|скенер|ехограф|система|монитор|лазер|анестези|дефибрилатор").search(full_text):
            subcategory = "Медицинска апаратура и поддръжка"
        elif rx(r"реактив|лаборатор|тестов|ин\s*витро|кръв").search(full_text):
            subcategory = "Реактиви и лабораторни консумативи"
        elif cpv2 == "85" or rx(r"трудова\s+медицина|преглед|здравн\w*\s+услуг|медицинск\w*\s+услуг").search(full_text):
            subcategory = "Здравни и социални услуги"
        else:
            subcategory = "Медицински изделия и консумативи"

    # E. Energy, Fuels & Utilities
    if category is None and (cpv2 in ("09", "65", "41") or ENERGY_FUEL_RX.search(full_text)):
        category = "Енергия, горива и комунални услуги"
        if rx(r"електроенерги|електрическ\w*\s+енерги").search(full_text) or cpv3 == "093":
            subcategory = "Електроенергия и топлоенергия"
        elif rx(r"природен\s+газ|газоснабдяван").search(full_text) or cpv3 == "091" and "газ" in full_text.lower():
            subcategory = "Природен газ"
        elif rx(r"горив|бензин|дизел|смазочн|масла").search(full_text):
            subcategory = "Горива и смазочни материали"
        else:
            subcategory = "Комунални услуги (вода, топло, др.)"

    # F. Transport, Fleet & Logistics
    if category is None and (cpv2 in ("34", "60", "63") or cpv3 == "641" or TRANSPORT_RX.search(full_text)):
        category = "Транспорт, автопарк и логистика"
        if rx(r"пощенск|куриерск").search(full_text) or cpv3 == "641":
            subcategory = "Пощенски и куриерски услуги"
        elif rx(r"самолетн\w*\s+билет|пътуван|командировк|туристическ").search(full_text):
            subcategory = "Самолетни билети и пътувания"
        elif rx(r"автобус|тролейбус|трамва|локомотив|вагон|мотрис|влак|подвижен\s+състав").search(full_text):
            subcategory = "Обществен и жп транспорт / подвижен състав"
        else:
            subcategory = "Автомобили, сервиз и резервни части"

    # G. Security, Cleaning & Facility Management
    if category is None and (cpv3 in ("797", "909") or cpv2 == "70" or SECURITY_FACILITY_RX.search(full_text)):
        category = "Охрана, почистване и фасилити"
        if rx(r"охран|\bсот\b|видеонаблюден|контрол\s+на\s+достъп|пожароизвестит|пожарогасит").search(full_text) or cpv3 == "797":
            subcategory = "Охрана, СОТ и пожарна безопасност"
        elif rx(r"почистван|хигиенизиран|дезинсекц|дератизац|\bддд\b|пране").search(full_text) or cpv3 == "909":
            subcategory = "Почистване, ДДД и хигиена"
        else:
            subcategory = "Техническа поддръжка на сгради и наеми"

    # H. Consulting, Legal, Financial & Insurance
    if category is None and (cpv2 in ("66", "79", "73") or CONSULT_FIN_RX.search(full_text)):
        category = "Консултантски, правни и финансови услуги"
        if cpv3 == "665" or rx(r"застрахов|каско|гражданска\s+отговорност").search(full_text):
            subcategory = "Застрахователни услуги"
        elif cpv3 == "791" or rx(r"правн|адвокат|нотариал|юридическ").search(full_text):
            subcategory = "Правни и адвокатски услуги"
        elif cpv3 == "792" or cpv2 == "66" or rx(r"одит|счетовод|банков|кредит|лизинг|ваучер").search(full_text):
            subcategory = "Финансови, одиторски и банкови услуги"
        elif rx(r"реклам|медийн|публичност|комуникац|превод|маркетинг|събити").search(full_text):
            category = "Обучения, комуникации, култура и събития"
            subcategory = "ПР, реклама, медии и преводи"
        else:
            subcategory = "Бизнес консултации, анализи и проучвания"

    # I. Education, Training, Culture & Events
    if category is None and (cpv2 in ("80", "92", "55") or EDU_EVENT_RX.search(full_text)):
        category = "Обучения, комуникации, култура и събития"
        if cpv2 == "80" or rx(r"обучени|квалификац|семинар").search(full_text):
            subcategory = "Обучения и квалификация"
        elif rx(r"реклам|медийн|публичност|кампани|превод").search(full_text):
            subcategory = "ПР, реклама, медии и преводи"
        else:
            subcategory = "Събития, култура, спорт и настаняване"

    # J. Ecology, Waste, Forestry & Agriculture
    if category is None and (cpv2 in ("03", "77", "90") or ECO_AGRI_RX.search(full_text)):
        category = "Екология, отпадъци, горско и селско стопанство"
        if cpv2 == "90" or rx(r"отпадъц|смето|обезвреждан|екологич|овос").search(full_text):
            subcategory = "Отпадъци и екологични услуги"
        else:
            subcategory = "Горско и селско стопанство"

    # K. Industrial Equipment, Machinery, Materials & Maintenance
    if category is None and cpv2 in ("14", "16", "24", "31", "35", "38", "42", "43", "44", "50", "51"):
        category = "Оборудване, машини, материали и сервиз"
        if cpv2 == "35":
            subcategory = "Оборудване за сигурност, пожарна и отбрана"
        elif cpv2 in ("50", "51"):
            subcategory = "Ремонт, монтаж и сервиз на техника"
        elif cpv2 in ("31", "38", "42", "43"):
            subcategory = "Машини, електро-, лабораторно и пром. оборудване"
        else:
            subcategory = "Строителни, химически и технически материали"

    # L. Office, Food, Printing, Furniture & Consumables
    if category is None and (cpv2 in ("15", "18", "19", "22", "30", "37", "39") or OFFICE_FOOD_RX.search(full_text)):
        category = "Офис, печат, храни, мебели и консумативи"
        if cpv2 == "15" or rx(r"хранител|храна|кетъринг|вода").search(full_text):
            subcategory = "Хранителни продукти и кетъринг"
        elif cpv2 == "39" or rx(r"мебел|обзавеждан").search(full_text):
            subcategory = "Мебели, обзавеждане и хигиенни материали"
        elif cpv2 == "18" or rx(r"облекл|обувк|униформ|предпазни").search(full_text):
            subcategory = "Работно, униформено облекло и ЛПС"
        else:
            subcategory = "Канцеларски, печатни и офис материали"

    # Fallback
    if category is None:
        category = "Други обществени поръчки"
        subcategory = CPV_DIVISIONS.get(cpv2, "Некатегоризирани")

    # --- 4. Extract auxiliary tags ---
    tags = []
    for tlabel, tpat in TAG_PATTERNS:
        if tpat.search(full_text):
            tags.append(tlabel)
    if is_green_construction:
        for gt in green_tags:
            if gt not in tags:
                tags.append(gt)
    if is_engineering_db:
        tags.append("Инженеринг (П+С)")
    if is_zzki and zzki_level == "direct":
        tags.append("ЗЗКИ / Класифицирана инф.")

    return category, subcategory, is_it, is_green_construction, green_tags, is_zzki, zzki_level, zzki_reasons, tags, is_engineering_db


def duration_to_months(val, unit):
    if val is None:
        return None
    try:
        v = float(val)
    except Exception:
        return None
    if v <= 0:
        return None
    if unit == 1:  # days
        return round(v / 30.0, 2)
    if unit == 2:  # months
        return round(v, 2)
    if unit == 3:  # years
        return round(v * 12.0, 2)
    return None


def parse_date_ym(iso_str):
    if not iso_str:
        return "", ""
    s = str(iso_str)[:10]
    if len(s) == 10 and s[4] == "-":
        return s, s[:7]
    return "", ""


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(DASH_DIR, exist_ok=True)

    manifest = json.load(open(MANIFEST_PATH, encoding="utf-8"))
    org_entries = manifest["organizations"]

    all_items = []
    org_summaries = []
    all_pins = []

    for org in org_entries:
        org_id = org["organization_id"]
        org_items_count = 0
        org_total_eur = 0.0
        org_it_eur = 0.0
        org_it_count = 0
        org_green_eur = 0.0
        org_green_count = 0
        org_design_eur = 0.0
        org_design_count = 0
        org_eng_db_eur = 0.0
        org_eng_db_count = 0
        org_zzki_direct_count = 0
        org_zzki_direct_eur = 0.0

        if org["has_2027_plan"] and org["json_path"]:
            jpath = os.path.join(BASE_DIR, org["json_path"])
            plan_data = json.load(open(jpath, encoding="utf-8"))
            versions = plan_data.get("Versions") or []
            if versions:
                latest = max(versions, key=lambda v: (v.get("Plan") or {}).get("PlanVersion", 0))
                plan_meta = latest.get("Plan") or {}
                items = latest.get("Items") or []
                ver = plan_meta.get("PlanVersion", 1)
                pub_date, _ = parse_date_ym(plan_meta.get("PublishedDate"))

                for idx_i, entry in enumerate(items, 1):
                    pi = entry.get("PlanItem") or {}
                    cpv_obj = entry.get("CpvCode") or {}
                    rel_tenders = entry.get("RelatedTenders") or []

                    name = (pi.get("Name") or "").strip()
                    add_info = (pi.get("AdditionalInformation") or "").strip()
                    adm_info = (pi.get("AdministrativeInformation") or "").strip()
                    extra = " | ".join([x for x in [add_info, adm_info] if x])

                    cpv_code = str(cpv_obj.get("CodeText") or "").strip()
                    cpv_kw = (cpv_obj.get("Keyword") or "").strip()
                    cpv_div = cpv_code[:2] if len(cpv_code) >= 2 else ""
                    cpv_div_name = CPV_DIVISIONS.get(cpv_div, "Други / Непосочен CPV")

                    est_val = pi.get("EstimatedValue")
                    try:
                        val_eur = round(float(est_val), 2) if est_val is not None else 0.0
                    except Exception:
                        val_eur = 0.0

                    contract_type = pi.get("TypeOfContract") or 0
                    contract_type_bg = TYPE_OF_CONTRACT_BG.get(contract_type, "Непосочен")

                    funding_code = pi.get("FundingSource") or 0
                    funding_bg = FUNDING_SOURCE_BG.get(funding_code, "Непосочен")
                    secured = pi.get("SecuredFunding")

                    proc_code = pi.get("ProcedureType") or 0
                    proc_bg = PROCEDURE_TYPE_BG.get(proc_code, f"Ред #{proc_code}")
                    proc_grp = PROCEDURE_GROUP.get(proc_code, "Други")

                    proc_date, proc_ym = parse_date_ym(pi.get("EstimatedProcurementDate"))
                    ctr_date, ctr_ym = parse_date_ym(pi.get("EstimatedContractDate"))
                    exec_date, exec_ym = parse_date_ym(pi.get("EstimatedExecutionStartDate"))

                    dur_val = pi.get("EstimatedExecutionDurationValue")
                    dur_unit = pi.get("EstimatedExecutionDurationUnit") or 0
                    dur_unit_bg = DURATION_UNIT_BG.get(dur_unit, "")
                    dur_text = f"{dur_val} {dur_unit_bg}".strip() if dur_val else ""
                    dur_months = duration_to_months(dur_val, dur_unit)

                    cat, subcat, is_it, is_green, green_tags, is_zzki, zzki_level, zzki_reasons, tags, is_engineering_db = classify_item(
                        name, extra, cpv_code, cpv_kw, contract_type, org["is_security_org"]
                    )

                    related_links = []
                    for rt in rel_tenders:
                        if isinstance(rt, dict) and rt.get("TenderId"):
                            related_links.append({
                                "tender_id": rt.get("TenderId"),
                                "special_number": rt.get("SpecialNumber") or "",
                                "url": f"https://app.eop.bg/today/{rt.get('TenderId')}",
                            })

                    rec = {
                        "id": pi.get("Id") or f"{org_id}_{idx_i}",
                        "order_number": pi.get("OrderNumber") or idx_i,
                        "organization_id": org_id,
                        "org_short": org["short_name"],
                        "org_official": org["official_name"],
                        "org_group_key": org["group_key"],
                        "org_group": org["group_label"],
                        "org_eik": org["eik"],
                        "org_city": org["city"],
                        "is_security_org": org["is_security_org"],
                        "plan_version": ver,
                        "plan_published_date": pub_date,
                        "name": name,
                        "additional_info": extra,
                        "contract_type": contract_type_bg,
                        "cpv_code": cpv_code,
                        "cpv_name": cpv_kw,
                        "cpv_division": cpv_div,
                        "cpv_division_name": cpv_div_name,
                        "category": cat,
                        "subcategory": subcat,
                        "is_it": is_it,
                        "is_green_construction": is_green,
                        "green_tags": green_tags,
                        "is_design": (cat == "Проектиране, архитектура и надзор"),
                        "is_engineering_db": is_engineering_db,
                        "is_zzki": is_zzki,
                        "zzki_level": zzki_level,
                        "zzki_reasons": zzki_reasons,
                        "tags": tags,
                        "estimated_value_eur": val_eur,
                        "funding_source": funding_bg,
                        "secured_funding": secured,
                        "procedure_type": proc_bg,
                        "procedure_group": proc_grp,
                        "is_direct_award": (proc_code == 26),
                        "planned_procurement_date": proc_date,
                        "planned_procurement_ym": proc_ym,
                        "planned_contract_date": ctr_date,
                        "planned_contract_ym": ctr_ym,
                        "planned_exec_start_date": exec_date,
                        "planned_duration_text": dur_text,
                        "planned_duration_months": dur_months,
                        "buyer_url": org["buyer_url"],
                        "local_xlsx_path": org["xlsx_path"] or "",
                        "related_tenders": related_links,
                    }
                    all_items.append(rec)

                    org_items_count += 1
                    org_total_eur += val_eur
                    if is_it:
                        org_it_count += 1
                        org_it_eur += val_eur
                    if is_green:
                        org_green_count += 1
                        org_green_eur += val_eur
                    if cat == "Проектиране, архитектура и надзор":
                        org_design_count += 1
                        org_design_eur += val_eur
                    if is_engineering_db:
                        org_eng_db_count += 1
                        org_eng_db_eur += val_eur
                    if zzki_level == "direct":
                        org_zzki_direct_count += 1
                        org_zzki_direct_eur += val_eur

        # Process Preliminary Notices (Art. 23 ZOP) for 2026-2027
        if org.get("pins_json_path"):
            ppath = os.path.join(BASE_DIR, org["pins_json_path"])
            if os.path.exists(ppath):
                pdata = json.load(open(ppath, encoding="utf-8"))
                for p in pdata.get("recent_2026_2027") or []:
                    subj = (p.get("ContractSubject") or "").strip()
                    p_cpv = str(p.get("CpvCodeValue") or "").strip()
                    p_ct = p.get("TypeOfContract") or 0
                    p_val = float(p.get("EstimatedValue") or 0.0)
                    p_curr = p.get("Currency")
                    # Currency: 1=BGN (pre-2026) or EUR; CAIS EOP Currency enum: check value
                    p_cat, p_sub, p_it, p_green, p_gtags, p_zzki, p_zlev, p_zreas, p_tags, p_eng_db = classify_item(
                        subj, "", p_cpv, "", p_ct, org["is_security_org"]
                    )
                    all_pins.append({
                        "tender_publication_id": p.get("TenderPublicationId"),
                        "organization_id": org_id,
                        "org_short": org["short_name"],
                        "org_group": org["group_label"],
                        "subject": subj,
                        "ted_publish_date": str(p.get("TedPublishDate") or "")[:10],
                        "cpv_code": p_cpv,
                        "contract_type": TYPE_OF_CONTRACT_BG.get(p_ct, "Непосочен"),
                        "is_eu_financed": bool(p.get("IsEUFinanced")),
                        "estimated_value": round(p_val, 2),
                        "currency_code": p_curr,
                        "category": p_cat,
                        "subcategory": p_sub,
                        "is_it": p_it,
                        "is_green_construction": p_green,
                        "is_design": (p_cat == "Проектиране, архитектура и надзор"),
                        "is_engineering_db": p_eng_db,
                        "is_zzki": p_zzki,
                        "zzki_level": p_zlev,
                        "buyer_url": org["buyer_url"],
                    })

        org_summaries.append({
            "organization_id": org_id,
            "short_name": org["short_name"],
            "official_name": org["official_name"],
            "group_key": org["group_key"],
            "group_label": org["group_label"],
            "eik": org["eik"],
            "batch_number": org["batch_number"],
            "city": org["city"],
            "is_security_org": org["is_security_org"],
            "has_2027_plan": org["has_2027_plan"],
            "plan_version": org["plan_version"],
            "published_date": parse_date_ym(org["published_date"])[0],
            "item_count": org_items_count,
            "total_eur": round(org_total_eur, 2),
            "it_count": org_it_count,
            "it_eur": round(org_it_eur, 2),
            "green_count": org_green_count,
            "green_eur": round(org_green_eur, 2),
            "design_count": org_design_count,
            "design_eur": round(org_design_eur, 2),
            "engineering_db_count": org_eng_db_count,
            "engineering_db_eur": round(org_eng_db_eur, 2),
            "zzki_direct_count": org_zzki_direct_count,
            "zzki_direct_eur": round(org_zzki_direct_eur, 2),
            "pins_2026_2027_count": org.get("pins_2026_2027_count", 0),
            "buyer_url": org["buyer_url"],
            "local_xlsx_path": org["xlsx_path"] or "",
            "xlsx_size_kb": round((org.get("xlsx_size_bytes") or 0) / 1024.0, 1),
        })

    # Sort items by estimated_value_eur descending
    all_items.sort(key=lambda r: (-r["estimated_value_eur"], r["org_short"], r["order_number"]))

    # --- Process nationwide 2026 eForms PIN documents (Art. 23 ZOP) ---
    eforms_pins = []
    eforms_path = os.path.join(RAW_DIR, "preliminary_notices", "eforms_pins_2026_nationwide.json")
    if os.path.exists(eforms_path):
        ef_data = json.load(open(eforms_path, encoding="utf-8"))
        for d in ef_data.get("documents") or []:
            ft = d.get("PublicationFormType") or 0
            ted_no = (d.get("PublishedNoDocExt") or "").strip()
            ptid = d.get("PublishedTenderId")
            tid = d.get("TenderId")
            eforms_pins.append({
                "tender_publication_id": d.get("TenderPublicationId"),
                "tender_id": tid,
                "published_tender_id": ptid,
                "special_number": d.get("SpecialNumber") or "",
                "buyer_name": (d.get("BuyerName") or "").strip(),
                "form_type_code": ft,
                "form_type_label": PIN_FORM_TYPE_BG.get(ft, f"Форма #{ft}"),
                "is_defense_pin": ft in (16, 45, 48),
                "publish_date": str(d.get("EuropeanPublishDate") or d.get("CreatedDate") or "")[:10],
                "ted_number": ted_no,
                "ted_url": f"https://ted.europa.eu/udl?uri=TED:NOTICE:{ted_no}:TEXT:BG:HTML" if ted_no else "",
                "eop_url": f"https://app.eop.bg/today/{ptid or tid}" if (ptid or tid) else "",
            })

    # --- Process nationwide H2 2026 Market Consultations (Art. 44 ZOP) ---
    org_by_id = {o["organization_id"]: o for o in org_summaries}
    market_consultations = []
    mc_path = os.path.join(RAW_DIR, "market_consultations_2026_h2.json")
    if os.path.exists(mc_path):
        mc_data = json.load(open(mc_path, encoding="utf-8"))
        for m in mc_data.get("consultations") or []:
            oid = m.get("OrganizationId")
            o_match = org_by_id.get(oid)
            tname = (m.get("TenderName") or "").strip()
            tdesc = (m.get("TenderDescription") or "").strip()
            cpv = str(m.get("TenderMainCpv") or "").strip()
            ct = m.get("TypeOfContract") or 0
            spec = m.get("Specialty") or {}
            is_sec = bool(spec.get("IsSecurityAndDefense")) or bool(o_match and o_match["is_security_org"])
            cat, subcat, is_it, is_green, green_tags, is_zzki, zzki_level, zzki_reasons, tags, is_engineering_db = classify_item(
                tname, tdesc, cpv, "", ct, is_sec
            )
            if spec.get("HasGreenCriteria") or m.get("IsEcoTender"):
                is_green = True
                if "Зелени критерии (ЦАИС ЕОП)" not in green_tags:
                    green_tags.append("Зелени критерии (ЦАИС ЕОП)")
            if spec.get("IsSecurityAndDefense"):
                is_zzki = True
                zzki_level = "direct"
                if "Отбрана и сигурност (ЦАИС флаг)" not in zzki_reasons:
                    zzki_reasons.append("Отбрана и сигурност (ЦАИС флаг)")
            ptid = m.get("PublishedTenderId") or m.get("TenderId")
            market_consultations.append({
                "published_tender_id": ptid,
                "special_number": m.get("SpecialNumber") or "",
                "organization_id": oid,
                "buyer_name": (o_match["short_name"] if o_match else (m.get("OrganizationName") or "").strip()),
                "buyer_group": (o_match["group_label"] if o_match else "Друг възложител (национално)"),
                "in_tracked_roster": bool(o_match),
                "eik": str(m.get("OwnerRegistryNumber") or ""),
                "name": tname,
                "publication_date": str(m.get("PublicationDate") or "")[:10],
                "deadline": str(m.get("Deadline") or "")[:10],
                "cpv_code": cpv,
                "contract_type": TYPE_OF_CONTRACT_BG.get(ct, "Непосочен"),
                "category": cat,
                "subcategory": subcat,
                "is_it": is_it,
                "is_green": is_green,
                "is_design": (cat == "Проектиране, архитектура и надзор"),
                "is_engineering_db": is_engineering_db,
                "is_zzki": is_zzki,
                "zzki_level": zzki_level,
                "is_eu_funded": bool(spec.get("IsEUFunded")),
                "is_innovative": bool(m.get("IsInnovativeTender")),
                "is_eco": bool(m.get("IsEcoTender") or spec.get("HasGreenCriteria")),
                "amount": round(float(m.get("TenderAmount") or 0), 2) if m.get("TenderAmount") else None,
                "eop_url": f"https://app.eop.bg/today/{ptid}" if ptid else "",
                "buyer_url": f"https://app.eop.bg/buyer/{oid}" if oid else "",
            })

    # Save structured JSON files
    with open(os.path.join(DATA_DIR, "organizations.json"), "w", encoding="utf-8") as f:
        json.dump(org_summaries, f, ensure_ascii=False, indent=2)

    with open(os.path.join(DATA_DIR, "procurements_2027.json"), "w", encoding="utf-8") as f:
        json.dump(all_items, f, ensure_ascii=False)

    with open(os.path.join(DATA_DIR, "preliminary_notices.json"), "w", encoding="utf-8") as f:
        json.dump({"org_pins": all_pins, "eforms_pins_2026": eforms_pins}, f, ensure_ascii=False, indent=2)

    with open(os.path.join(DATA_DIR, "market_consultations_2026.json"), "w", encoding="utf-8") as f:
        json.dump(market_consultations, f, ensure_ascii=False)

    # Save Market Consultations CSV
    mc_csv_cols = [
        "publication_date", "deadline", "special_number", "buyer_name", "buyer_group", "in_tracked_roster",
        "eik", "name", "category", "subcategory", "cpv_code", "is_it", "is_green", "is_design",
        "is_zzki", "is_eu_funded", "is_eco", "is_innovative", "amount", "eop_url", "buyer_url"
    ]
    with open(os.path.join(DATA_DIR, "market_consultations_2026.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=mc_csv_cols)
        w.writeheader()
        for m in market_consultations:
            w.writerow({k: m.get(k, "") for k in mc_csv_cols})

    # Save UTF-8 BOM CSV for Excel
    csv_cols = [
        "id", "org_group", "org_short", "org_eik", "plan_version", "plan_published_date",
        "order_number", "name", "additional_info", "contract_type",
        "cpv_code", "cpv_name", "cpv_division", "cpv_division_name",
        "category", "subcategory", "is_it", "is_green_construction", "green_tags",
        "is_design", "is_engineering_db", "is_zzki", "zzki_level", "zzki_reasons", "tags",
        "estimated_value_eur", "funding_source", "secured_funding",
        "procedure_type", "procedure_group", "is_direct_award",
        "planned_procurement_date", "planned_contract_date", "planned_exec_start_date",
        "planned_duration_text", "planned_duration_months",
        "buyer_url", "local_xlsx_path",
    ]
    with open(os.path.join(DATA_DIR, "procurements_2027.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=csv_cols)
        w.writeheader()
        for r in all_items:
            row = dict(r)
            row["green_tags"] = "; ".join(r["green_tags"])
            row["zzki_reasons"] = "; ".join(r["zzki_reasons"])
            row["tags"] = "; ".join(r["tags"])
            w.writerow({k: row.get(k, "") for k in csv_cols})

    # Compute rich summary stats
    cat_stats = defaultdict(lambda: {"count": 0, "eur": 0.0})
    it_sub_stats = defaultdict(lambda: {"count": 0, "eur": 0.0})
    design_sub_stats = defaultdict(lambda: {"count": 0, "eur": 0.0})
    green_tag_stats = defaultdict(lambda: {"count": 0, "eur": 0.0})
    grp_stats = defaultdict(lambda: {"orgs_total": 0, "orgs_published": 0, "items": 0, "eur": 0.0})

    for o in org_summaries:
        g = grp_stats[o["group_label"]]
        g["orgs_total"] += 1
        if o["has_2027_plan"]:
            g["orgs_published"] += 1
        g["items"] += o["item_count"]
        g["eur"] += o["total_eur"]

    total_eur = 0.0
    total_it_eur = 0.0
    total_it_cnt = 0
    total_green_eur = 0.0
    total_green_cnt = 0
    total_design_eur = 0.0
    total_design_cnt = 0
    total_eng_db_eur = 0.0
    total_eng_db_cnt = 0
    total_zzki_direct_cnt = 0
    total_zzki_direct_eur = 0.0
    total_zzki_all_cnt = 0
    total_zzki_all_eur = 0.0

    for r in all_items:
        v = r["estimated_value_eur"]
        total_eur += v
        cat_stats[r["category"]]["count"] += 1
        cat_stats[r["category"]]["eur"] += v
        if r["is_it"]:
            total_it_cnt += 1
            total_it_eur += v
            it_sub_stats[r["subcategory"]]["count"] += 1
            it_sub_stats[r["subcategory"]]["eur"] += v
        if r["is_design"]:
            total_design_cnt += 1
            total_design_eur += v
            design_sub_stats[r["subcategory"]]["count"] += 1
            design_sub_stats[r["subcategory"]]["eur"] += v
        if r["is_engineering_db"]:
            total_eng_db_cnt += 1
            total_eng_db_eur += v
        if r["is_green_construction"]:
            total_green_cnt += 1
            total_green_eur += v
            for gt in r["green_tags"]:
                green_tag_stats[gt]["count"] += 1
                green_tag_stats[gt]["eur"] += v
        if r["is_zzki"]:
            total_zzki_all_cnt += 1
            total_zzki_all_eur += v
            if r["zzki_level"] == "direct":
                total_zzki_direct_cnt += 1
                total_zzki_direct_eur += v

    summary = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "fetched_at": manifest.get("fetched_at"),
        "target_orgs_count": len(org_summaries),
        "published_orgs_count": sum(1 for o in org_summaries if o["has_2027_plan"]),
        "total_items": len(all_items),
        "total_eur": round(total_eur, 2),
        "total_pins_2026_2027": len(all_pins),
        "it_count": total_it_cnt,
        "it_eur": round(total_it_eur, 2),
        "green_count": total_green_cnt,
        "green_eur": round(total_green_eur, 2),
        "design_count": total_design_cnt,
        "design_eur": round(total_design_eur, 2),
        "engineering_db_count": total_eng_db_cnt,
        "engineering_db_eur": round(total_eng_db_eur, 2),
        "zzki_direct_count": total_zzki_direct_cnt,
        "zzki_direct_eur": round(total_zzki_direct_eur, 2),
        "zzki_all_count": total_zzki_all_cnt,
        "zzki_all_eur": round(total_zzki_all_eur, 2),
        "by_group": {k: {**v, "eur": round(v["eur"], 2)} for k, v in grp_stats.items()},
        "by_category": {k: {"count": v["count"], "eur": round(v["eur"], 2)} for k, v in sorted(cat_stats.items(), key=lambda kv: -kv[1]["eur"])},
        "by_it_subcategory": {k: {"count": v["count"], "eur": round(v["eur"], 2)} for k, v in sorted(it_sub_stats.items(), key=lambda kv: -kv[1]["eur"])},
        "by_design_subcategory": {k: {"count": v["count"], "eur": round(v["eur"], 2)} for k, v in sorted(design_sub_stats.items(), key=lambda kv: -kv[1]["eur"])},
        "by_green_tag": {k: {"count": v["count"], "eur": round(v["eur"], 2)} for k, v in sorted(green_tag_stats.items(), key=lambda kv: -kv[1]["eur"])},
    }
    with open(os.path.join(DATA_DIR, "summary_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    # --- Build ultra-compact dashboard/data.js (works directly via file:// with ZERO CORS issues!) ---
    def make_dict(vals):
        uniq = sorted(set(vals))
        return uniq, {v: i for i, v in enumerate(uniq)}

    org_idx_map = {o["organization_id"]: i for i, o in enumerate(org_summaries)}
    cats, cat_m = make_dict(r["category"] for r in all_items)
    subcats, subcat_m = make_dict(r["subcategory"] for r in all_items)
    ctypes, ctype_m = make_dict(r["contract_type"] for r in all_items)
    procs, proc_m = make_dict(r["procedure_type"] for r in all_items)
    pgrps, pgrp_m = make_dict(r["procedure_group"] for r in all_items)
    funds, fund_m = make_dict(r["funding_source"] for r in all_items)
    cpv_divs, cpvd_m = make_dict(f"{r['cpv_division']} – {r['cpv_division_name']}" if r["cpv_division"] else "Без CPV" for r in all_items)

    # Compact row tuple:
    # [0:orgIdx, 1:name, 2:extra, 3:catIdx, 4:subcatIdx, 5:ctypeIdx, 6:cpvCode, 7:cpvName, 8:cpvDivIdx,
    #  9:eur, 10:procIdx, 11:pgrpIdx, 12:fundIdx, 13:secured(0/1/2), 14:procDate, 15:ctrDate, 16:durText,
    #  17:durMonths, 18:flagsBitmask, 19:greenTagsStr, 20:zzkiReasonsStr, 21:tagsStr, 22:orderNo, 23:relTenderUrl]
    # flagsBitmask: 1=is_it, 2=is_green, 4=is_design, 8=zzki_direct, 16=zzki_sec_org, 32=is_direct_award, 64=is_engineering_db
    compact_rows = []
    for r in all_items:
        flags = 0
        if r["is_it"]: flags |= 1
        if r["is_green_construction"]: flags |= 2
        if r["is_design"]: flags |= 4
        if r["zzki_level"] == "direct": flags |= 8
        elif r["zzki_level"] == "security_org": flags |= 16
        if r["is_direct_award"]: flags |= 32
        if r["is_engineering_db"]: flags |= 64

        sec = 1 if r["secured_funding"] is True else (0 if r["secured_funding"] is False else 2)
        cpvd_label = f"{r['cpv_division']} – {r['cpv_division_name']}" if r["cpv_division"] else "Без CPV"
        rel_url = r["related_tenders"][0]["url"] if r["related_tenders"] else ""

        compact_rows.append([
            org_idx_map[r["organization_id"]],
            r["name"],
            r["additional_info"],
            cat_m[r["category"]],
            subcat_m[r["subcategory"]],
            ctype_m[r["contract_type"]],
            r["cpv_code"],
            r["cpv_name"],
            cpvd_m[cpvd_label],
            r["estimated_value_eur"],
            proc_m[r["procedure_type"]],
            pgrp_m[r["procedure_group"]],
            fund_m[r["funding_source"]],
            sec,
            r["planned_procurement_date"],
            r["planned_contract_date"],
            r["planned_duration_text"],
            r["planned_duration_months"],
            flags,
            "|".join(r["green_tags"]),
            "|".join(r["zzki_reasons"]),
            "|".join(r["tags"]),
            r["order_number"],
            rel_url,
        ])

    # --- Snapshot Diff & Change Digest (for automated weekly GitHub Actions updates) ---
    snapshot_path = os.path.join(DATA_DIR, "last_snapshot.json")
    changelog_path = os.path.join(DATA_DIR, "changelog.json")
    commit_msg_path = os.path.join(DATA_DIR, "last_commit_summary.txt")

    now_iso = datetime.utcnow().isoformat() + "Z"
    today_date = now_iso[:10]

    # Build compact current snapshot (small enough to commit cleanly to git: ~400 KB)
    cur_orgs_snap = {}
    for o in org_summaries:
        cur_orgs_snap[str(o["organization_id"])] = {
            "short_name": o["short_name"],
            "group_label": o["group_label"],
            "has_2027_plan": o["has_2027_plan"],
            "plan_version": o["plan_version"],
            "published_date": o["published_date"],
            "item_count": o["item_count"],
            "total_eur": o["total_eur"],
        }

    # Track major items (>= 250,000 EUR) for change digest highlights
    MAJOR_THRESHOLD_EUR = 250000.0
    cur_major_items = {}
    for r in all_items:
        if r["estimated_value_eur"] >= MAJOR_THRESHOLD_EUR:
            cur_major_items[str(r["id"])] = [
                r["organization_id"],
                r["org_short"],
                r["estimated_value_eur"],
                r["name"][:110],
                r["category"],
            ]

    cur_snapshot = {
        "captured_at": now_iso,
        "published_orgs_count": summary["published_orgs_count"],
        "target_orgs_count": summary["target_orgs_count"],
        "total_items": summary["total_items"],
        "total_eur": summary["total_eur"],
        "eforms_pins_count": len(eforms_pins),
        "market_consultations_count": len(market_consultations),
        "orgs": cur_orgs_snap,
        "major_items": cur_major_items,
    }

    changelog = {"last_checked_at": now_iso, "entries": []}
    if os.path.exists(changelog_path):
        try:
            changelog = json.load(open(changelog_path, encoding="utf-8"))
        except Exception:
            changelog = {"last_checked_at": now_iso, "entries": []}
    changelog["last_checked_at"] = now_iso

    commit_summary = f"chore(data): weekly sync {today_date} (no changes)"

    if not os.path.exists(snapshot_path):
        # Initial baseline entry
        baseline_entry = {
            "date": today_date,
            "captured_at": now_iso,
            "type": "baseline",
            "summary": f"Първоначална база: {summary['published_orgs_count']}/{summary['target_orgs_count']} организации, {summary['total_items']:,} поръчки, {summary['total_eur']/1e9:.2f} млрд. €",
            "delta_orgs_published": summary["published_orgs_count"],
            "delta_items": summary["total_items"],
            "delta_eur": summary["total_eur"],
            "delta_eforms_pins": len(eforms_pins),
            "delta_market_consultations": len(market_consultations),
            "newly_submitted_orgs": [],
            "updated_orgs": [],
            "new_major_items": [],
        }
        changelog["entries"] = [baseline_entry]
        commit_summary = f"feat(data): initial 2027 baseline ({summary['published_orgs_count']}/{summary['target_orgs_count']} orgs, {summary['total_items']} items)"
    else:
        prev = json.load(open(snapshot_path, encoding="utf-8"))
        prev_orgs = prev.get("orgs") or {}
        prev_major = prev.get("major_items") or {}

        newly_submitted = []
        updated_orgs = []
        for oid_str, co in cur_orgs_snap.items():
            po = prev_orgs.get(oid_str)
            if not po:
                if co["has_2027_plan"]:
                    newly_submitted.append({
                        "organization_id": int(oid_str),
                        "short_name": co["short_name"],
                        "group_label": co["group_label"],
                        "item_count": co["item_count"],
                        "total_eur": co["total_eur"],
                        "plan_version": co["plan_version"],
                    })
                continue
            if (not po.get("has_2027_plan")) and co["has_2027_plan"]:
                newly_submitted.append({
                    "organization_id": int(oid_str),
                    "short_name": co["short_name"],
                    "group_label": co["group_label"],
                    "item_count": co["item_count"],
                    "total_eur": co["total_eur"],
                    "plan_version": co["plan_version"],
                })
            elif po.get("has_2027_plan") and co["has_2027_plan"]:
                v_changed = (co.get("plan_version") != po.get("plan_version"))
                d_items = co["item_count"] - (po.get("item_count") or 0)
                d_eur = round(co["total_eur"] - (po.get("total_eur") or 0.0), 2)
                if v_changed or d_items != 0 or abs(d_eur) >= 1.0:
                    updated_orgs.append({
                        "organization_id": int(oid_str),
                        "short_name": co["short_name"],
                        "group_label": co["group_label"],
                        "prev_version": po.get("plan_version"),
                        "new_version": co.get("plan_version"),
                        "delta_items": d_items,
                        "delta_eur": d_eur,
                        "total_eur": co["total_eur"],
                    })

        newly_submitted.sort(key=lambda x: -x["total_eur"])
        updated_orgs.sort(key=lambda x: -abs(x["delta_eur"]))

        new_major = []
        for iid, info in cur_major_items.items():
            if iid not in prev_major:
                new_major.append({
                    "id": iid,
                    "organization_id": info[0],
                    "org_short": info[1],
                    "eur": info[2],
                    "name": info[3],
                    "category": info[4],
                })
        new_major.sort(key=lambda x: -x["eur"])

        d_pub = summary["published_orgs_count"] - (prev.get("published_orgs_count") or 0)
        d_items_tot = summary["total_items"] - (prev.get("total_items") or 0)
        d_eur_tot = round(summary["total_eur"] - (prev.get("total_eur") or 0.0), 2)
        d_pins = len(eforms_pins) - (prev.get("eforms_pins_count") or 0)
        d_mc = len(market_consultations) - (prev.get("market_consultations_count") or 0)

        has_changes = bool(newly_submitted or updated_orgs or new_major or d_pins != 0 or d_mc != 0)
        if has_changes:
            parts = []
            if newly_submitted:
                parts.append(f"+{len(newly_submitted)} нови плана")
            if updated_orgs:
                parts.append(f"{len(updated_orgs)} актуализирани")
            if d_items_tot:
                parts.append(f"{d_items_tot:+d} поръчки")
            if abs(d_eur_tot) >= 1000:
                parts.append(f"{d_eur_tot/1e6:+.2f} млн. €")
            if d_pins > 0:
                parts.append(f"+{d_pins} ОПИ (чл. 23)")
            if d_mc > 0:
                parts.append(f"+{d_mc} паз. конс. (чл. 44)")

            digest_entry = {
                "date": today_date,
                "captured_at": now_iso,
                "type": "update",
                "summary": ", ".join(parts) if parts else "Актуализация на данните",
                "delta_orgs_published": d_pub,
                "delta_items": d_items_tot,
                "delta_eur": d_eur_tot,
                "delta_eforms_pins": d_pins,
                "delta_market_consultations": d_mc,
                "newly_submitted_orgs": newly_submitted[:50],
                "updated_orgs": updated_orgs[:50],
                "new_major_items": new_major[:25],
            }
            # Prepend newest entry; keep last 52 weekly entries
            entries = [e for e in changelog.get("entries", []) if not (e.get("date") == today_date and e.get("type") == "update")]
            changelog["entries"] = [digest_entry] + entries[:51]
            commit_summary = f"chore(data): weekly sync {today_date} — {', '.join(parts)}"

    with open(snapshot_path, "w", encoding="utf-8") as f:
        json.dump(cur_snapshot, f, ensure_ascii=False)
    with open(changelog_path, "w", encoding="utf-8") as f:
        json.dump(changelog, f, ensure_ascii=False, indent=2)
    with open(commit_msg_path, "w", encoding="utf-8") as f:
        f.write(commit_summary + "\n")

    payload = {
        "meta": {
            "generated_at": summary["generated_at"],
            "fetched_at": summary["fetched_at"],
            "target_orgs_count": summary["target_orgs_count"],
            "published_orgs_count": summary["published_orgs_count"],
            "total_items": summary["total_items"],
            "total_eur": summary["total_eur"],
            "total_pins_2026_2027": summary["total_pins_2026_2027"],
            "total_eforms_pins_2026": len(eforms_pins),
            "total_market_consultations": len(market_consultations),
        },
        "orgs": org_summaries,
        "dicts": {
            "cats": cats,
            "subcats": subcats,
            "ctypes": ctypes,
            "procs": procs,
            "pgrps": pgrps,
            "funds": funds,
            "cpv_divs": cpv_divs,
        },
        "rows": compact_rows,
        "pins": all_pins,
        "eforms_pins": eforms_pins,
        "market_consultations": market_consultations,
        "changelog": changelog,
    }

    js_path = os.path.join(DASH_DIR, "data.js")
    with open(js_path, "w", encoding="utf-8") as f:
        f.write("window.PROCUREMENT_DATA = ")
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")

    print("=== DATABASE BUILD COMPLETE ===")
    print(f"Organizations:      {summary['published_orgs_count']} / {summary['target_orgs_count']} published 2027 plans")
    print(f"Total 2027 items:   {summary['total_items']:,}")
    print(f"Total 2027 budget:  {summary['total_eur']:,.2f} EUR (без ДДС)")
    print(f"Art. 23 Org PINs:   {summary['total_pins_2026_2027']:,}")
    print(f"Art. 23 eForms 26:  {len(eforms_pins):,}")
    print(f"Art. 44 Mkt Cons.:  {len(market_consultations):,}")
    print(f"IT & Digital:       {summary['it_count']:,} items | {summary['it_eur']:,.2f} EUR")
    print(f"Green Construction: {summary['green_count']:,} items | {summary['green_eur']:,.2f} EUR")
    print(f"Design & Arch.:     {summary['design_count']:,} items | {summary['design_eur']:,.2f} EUR")
    print(f"Engineering (D+B):  {summary['engineering_db_count']:,} items | {summary['engineering_db_eur']:,.2f} EUR")
    print(f"ZZKI Direct:        {summary['zzki_direct_count']:,} items | {summary['zzki_direct_eur']:,.2f} EUR")
    print(f"ZZKI + Sec. Orgs:   {summary['zzki_all_count']:,} items | {summary['zzki_all_eur']:,.2f} EUR")
    print(f"dashboard/data.js:  {os.path.getsize(js_path)/1024/1024:.2f} MB")
    print("\n--- By Category ---")
    for k, v in summary["by_category"].items():
        print(f"  {k:48s}: {v['count']:6d} items | {v['eur']:16,.2f} EUR")
    print("\n--- IT Subcategories ---")
    for k, v in summary["by_it_subcategory"].items():
        print(f"  {k:48s}: {v['count']:6d} items | {v['eur']:16,.2f} EUR")
    print("\n--- Design Subcategories ---")
    for k, v in summary["by_design_subcategory"].items():
        print(f"  {k:48s}: {v['count']:6d} items | {v['eur']:16,.2f} EUR")
    print("\n--- Green Construction Tags ---")
    for k, v in summary["by_green_tag"].items():
        print(f"  {k:48s}: {v['count']:6d} items | {v['eur']:16,.2f} EUR")


if __name__ == "__main__":
    main()
