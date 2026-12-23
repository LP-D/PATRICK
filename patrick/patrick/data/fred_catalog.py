"""Catalogue local des séries FRED utiles (IM16 des 300 idées) : recherche sans réseau sur la page /donnees.

Deux origines : les séries déjà lues par le pipeline (noms de `config/instrument_names.py`, domaines de la page /macro) et `OTHERS`, des séries
que rien ne lit encore. Chaque identifiant a été téléchargé une fois sur FRED le 2026-12-23 : il existe, sa première date est celle notée ici, et
il était encore publié (sauf `STOPPED`). Figurer au catalogue ne branche rien : l'univers d'entraînement reste celui de `config/defaults.py`."""
from __future__ import annotations

from patrick.config import defaults as D
from patrick.config.instrument_names import INSTRUMENTS
from patrick.data import publication_lag
from patrick.data.freshness import fred_periodicity

CHECKED_ON = "2026-12-23"
STOPPED = {"TEDRATE": "2022-01-21"}                      # dernière valeur publiée

# (identifiant, domaine, périodicité, première date, nom français, nom anglais)
OTHERS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("DGS1MO", "policy", "daily", "2001-07-31", "Bons du Trésor US 1 mois (taux constant)", "US Treasury 1-month yield"),
    ("DGS3MO", "policy", "daily", "1981-09-01", "Bons du Trésor US 3 mois (taux constant)", "US Treasury 3-month yield"),
    ("DGS6MO", "policy", "daily", "1981-09-01", "Bons du Trésor US 6 mois (taux constant)", "US Treasury 6-month yield"),
    ("DFEDTARU", "policy", "daily", "2008-12-16", "Objectif de la Fed, borne haute", "Fed target range, upper limit"),
    ("DFEDTARL", "policy", "daily", "2008-12-16", "Objectif de la Fed, borne basse", "Fed target range, lower limit"),
    ("IORB", "policy", "daily", "2021-07-29", "Taux versé sur les réserves des banques (Fed)", "Interest rate on reserve balances (Fed)"),
    ("OBFR", "policy", "daily", "2016-03-01", "Taux bancaire au jour le jour (OBFR)", "Overnight bank funding rate (OBFR)"),
    ("ECBESTRVOLWGTTRMDMNRT", "euro", "daily", "2019-10-01", "€STR (taux au jour le jour de la zone euro)", "€STR (euro short-term rate)"),
    ("RRPONTSYD", "liquidity", "daily", "2003-02-07", "Prises en pension inversées de la Fed (reverse repo)", "Fed overnight reverse repo"),
    ("DFII7", "curve", "daily", "2003-01-02", "Taux réel US 7 ans", "US 7-year real yield"),
    ("DFII20", "curve", "daily", "2004-07-27", "Taux réel US 20 ans", "US 20-year real yield"),
    ("DFII30", "curve", "daily", "2010-02-22", "Taux réel US 30 ans", "US 30-year real yield"),
    ("T20YIEM", "inflation", "monthly", "2004-07-01", "Inflation anticipée à 20 ans (point mort, mensuel)", "20-year breakeven inflation (monthly)"),
    ("THREEFYTP10", "curve", "daily", "1990-01-02", "Prime de terme à 10 ans (Kim-Wright)", "10-year term premium (Kim-Wright)"),
    ("JTSQUR", "labor", "monthly", "2000-12-01", "Taux de démissions (JOLTS)", "Quits rate (JOLTS)"),
    ("JTSHIR", "labor", "monthly", "2000-12-01", "Taux d'embauches (JOLTS)", "Hires rate (JOLTS)"),
    ("JTSLDL", "labor", "monthly", "2000-12-01", "Licenciements (JOLTS)", "Layoffs and discharges (JOLTS)"),
    ("CES0500000003", "labor", "monthly", "2006-03-01", "Salaire horaire moyen, tous salariés du privé", "Average hourly earnings, all private employees"),
    ("LNS12032194", "labor", "monthly", "1955-05-01", "Temps partiel subi", "Part-time for economic reasons"),
    ("IC4WSA", "labor", "weekly", "1967-01-28", "Inscriptions au chômage, moyenne 4 semaines", "Initial claims, 4-week average"),
    ("USPRIV", "labor", "monthly", "1939-01-01", "Emplois du secteur privé", "Private payrolls"),
    ("MANEMP", "labor", "monthly", "1939-01-01", "Emplois de l'industrie", "Manufacturing employment"),
    ("ECIALLCIV", "labor", "quarterly", "2001-01-01", "Coût de l'emploi (ECI)", "Employment cost index (ECI)"),
    ("LNS11300060", "labor", "monthly", "1948-01-01", "Taux de participation des 25-54 ans", "Participation rate, ages 25-54"),
    ("TEMPHELPS", "labor", "monthly", "1990-01-01", "Emplois intérimaires", "Temporary help employment"),
    ("SAHMREALTIME", "labor", "monthly", "1959-12-01", "Règle de Sahm (signal de récession par le chômage)", "Sahm rule (unemployment recession signal)"),
    ("PPIFIS", "inflation", "monthly", "2009-11-01", "Prix à la production, demande finale", "Producer prices, final demand"),
    ("PPIFES", "inflation", "monthly", "2010-04-01", "Prix à la production, demande finale hors énergie et alimentation", "Producer prices, final demand ex food and energy"),
    ("CORESTICKM159SFRBATL", "inflation", "monthly", "1968-01-01", "Inflation « sticky » sous-jacente (Atlanta Fed)", "Core sticky-price CPI (Atlanta Fed)"),
    ("MEDCPIM158SFRBCLE", "inflation", "monthly", "1983-01-01", "Inflation médiane (Cleveland Fed)", "Median CPI (Cleveland Fed)"),
    ("TRMMEANCPIM158SFRBCLE", "inflation", "monthly", "1983-01-01", "Inflation tronquée à 16 % (Cleveland Fed)", "16% trimmed-mean CPI (Cleveland Fed)"),
    ("PCETRIM12M159SFRBDAL", "inflation", "monthly", "1978-01-01", "Inflation PCE tronquée, 12 mois (Dallas Fed)", "Trimmed-mean PCE, 12 months (Dallas Fed)"),
    ("IR", "inflation", "monthly", "1982-09-01", "Prix des importations", "Import price index"),
    ("IQ", "inflation", "monthly", "1983-09-01", "Prix des exportations", "Export price index"),
    ("EXPINF1YR", "inflation", "monthly", "1982-01-01", "Inflation anticipée à 1 an (Cleveland Fed)", "1-year expected inflation (Cleveland Fed)"),
    ("EXPINF10YR", "inflation", "monthly", "1982-01-01", "Inflation anticipée à 10 ans (Cleveland Fed)", "10-year expected inflation (Cleveland Fed)"),
    ("CPILFENS", "inflation", "monthly", "1957-01-01", "Inflation sous-jacente, non corrigée des saisons", "Core CPI, not seasonally adjusted"),
    ("GDPNOW", "growth", "quarterly", "2011-07-01", "Estimation du PIB en cours de trimestre (GDPNow)", "Real-time GDP estimate (GDPNow)"),
    ("WEI", "growth", "weekly", "2008-01-05", "Indice hebdomadaire d'activité (WEI)", "Weekly economic index (WEI)"),
    ("GDPPOT", "growth", "quarterly", "1949-01-01", "PIB potentiel réel (CBO)", "Real potential GDP (CBO)"),
    ("PNFI", "growth", "quarterly", "1947-01-01", "Investissement des entreprises", "Nonresidential fixed investment"),
    ("BUSINV", "growth", "monthly", "1992-01-01", "Stocks des entreprises", "Business inventories"),
    ("ISRATIO", "growth", "monthly", "1992-01-01", "Ratio stocks / ventes", "Inventories to sales ratio"),
    ("NEWORDER", "growth", "monthly", "1992-02-01", "Commandes de biens d'équipement hors défense et aviation", "Core capital goods orders"),
    ("TTLCONS", "growth", "monthly", "1993-01-01", "Dépenses de construction", "Construction spending"),
    ("CP", "growth", "quarterly", "1947-01-01", "Bénéfices des sociétés après impôts", "Corporate profits after tax"),
    ("USREC", "growth", "monthly", "1900-01-01", "Récessions US (NBER, datées après coup)", "US recessions (NBER, dated after the fact)"),
    ("RECPROUSM156N", "growth", "monthly", "1967-06-01", "Probabilité de récession lissée (révisée après coup)", "Smoothed recession probability (revised after the fact)"),
    ("GFDEBTN", "growth", "quarterly", "1966-01-01", "Dette publique fédérale", "Federal debt"),
    ("GFDEGDQ188S", "growth", "quarterly", "1966-01-01", "Dette publique fédérale en % du PIB", "Federal debt as % of GDP"),
    ("MTSDS133FMS", "growth", "monthly", "1980-10-01", "Solde budgétaire fédéral mensuel", "Monthly federal budget balance"),
    ("BOPGSTB", "international", "monthly", "1992-01-01", "Balance commerciale US", "US trade balance"),
    ("PCEC96", "consumption", "monthly", "2007-01-01", "Consommation réelle des ménages", "Real personal consumption"),
    ("RSXFS", "consumption", "monthly", "1992-01-01", "Ventes au détail hors restauration", "Retail sales ex food services"),
    ("TOTALSL", "consumption", "monthly", "1943-01-01", "Crédit à la consommation total", "Total consumer credit"),
    ("PRFI", "housing", "quarterly", "1947-01-01", "Investissement résidentiel", "Residential fixed investment"),
    ("HSN1F", "housing", "monthly", "1963-01-01", "Ventes de logements neufs", "New home sales"),
    ("MSPUS", "housing", "quarterly", "1963-01-01", "Prix de vente médian des logements", "Median home sale price"),
    ("CSUSHPISA", "housing", "monthly", "1987-01-01", "Prix immobiliers Case-Shiller, corrigés des saisons", "Case-Shiller home prices, seasonally adjusted"),
    ("M1SL", "liquidity", "monthly", "1959-01-01", "Masse monétaire M1", "M1 money supply"),
    ("BOGMBASE", "liquidity", "monthly", "1959-01-01", "Base monétaire", "Monetary base"),
    ("TREAST", "liquidity", "weekly", "2002-12-18", "Titres du Trésor détenus par la Fed", "Treasuries held by the Fed"),
    ("WSHOMCB", "liquidity", "weekly", "2002-12-18", "Titres hypothécaires détenus par la Fed", "Mortgage-backed securities held by the Fed"),
    ("ECBASSETSW", "liquidity", "weekly", "1999-01-01", "Bilan de la BCE", "ECB balance sheet"),
    ("JPNASSETS", "liquidity", "monthly", "1998-04-01", "Bilan de la Banque du Japon", "Bank of Japan balance sheet"),
    ("BUSLOANS", "credit", "monthly", "1947-01-01", "Prêts aux entreprises, toutes banques", "Commercial and industrial loans, all banks"),
    ("CONSUMER", "credit", "monthly", "1947-01-01", "Prêts à la consommation, toutes banques", "Consumer loans, all banks"),
    ("REALLN", "credit", "monthly", "1947-01-01", "Prêts immobiliers, toutes banques", "Real estate loans, all banks"),
    ("DRCCLACBS", "credit", "quarterly", "1991-01-01", "Défauts de paiement sur cartes de crédit", "Credit card delinquency rate"),
    ("DRALACBS", "credit", "quarterly", "1985-01-01", "Défauts de paiement, tous prêts", "Delinquency rate, all loans"),
    ("DRTSCILM", "credit", "quarterly", "1990-04-01", "Durcissement du crédit aux grandes entreprises (enquête Fed)", "Banks tightening standards, large firms (Fed survey)"),
    ("ANFCI", "credit", "weekly", "1971-01-08", "Conditions financières ajustées (ANFCI)", "Adjusted financial conditions (ANFCI)"),
    ("KCFSI", "credit", "monthly", "1990-02-01", "Stress financier (Kansas City Fed)", "Financial stress (Kansas City Fed)"),
    ("NFCINONFINLEVERAGE", "credit", "weekly", "1971-01-08", "Conditions financières, levier hors finance (NFCI)", "Financial conditions, nonfinancial leverage (NFCI)"),
    ("USEPUINDXD", "markets", "daily", "1985-01-01", "Incertitude de politique économique US", "US economic policy uncertainty"),
    ("WLEMUINDXD", "markets", "daily", "1985-01-01", "Incertitude liée aux marchés actions (presse)", "Equity market uncertainty (news-based)"),
    ("DTWEXAFEGS", "international", "daily", "2006-01-02", "Dollar face aux pays avancés", "Dollar index, advanced economies"),
    ("DTWEXEMEGS", "international", "daily", "2006-01-02", "Dollar face aux pays émergents", "Dollar index, emerging economies"),
    ("DEXUSEU", "international", "daily", "1999-01-04", "EUR/USD (FRED)", "EUR/USD (FRED)"),
    ("DEXINUS", "international", "daily", "1973-01-02", "USD/INR (FRED)", "USD/INR (FRED)"),
    ("DEXKOUS", "international", "daily", "1981-04-13", "USD/KRW (FRED)", "USD/KRW (FRED)"),
    ("DEXBZUS", "international", "daily", "1995-01-02", "USD/BRL (FRED)", "USD/BRL (FRED)"),
    ("DEXMXUS", "international", "daily", "1993-11-08", "USD/MXN (FRED)", "USD/MXN (FRED)"),
    ("DEXUSAL", "international", "daily", "1971-01-04", "AUD/USD (FRED)", "AUD/USD (FRED)"),
    ("JPNRGDPEXP", "international", "quarterly", "1994-01-01", "PIB réel du Japon", "Japan real GDP"),
    ("IRSTCI01JPM156N", "international", "monthly", "1985-07-01", "Taux au jour le jour du Japon", "Japan overnight rate"),
    ("DHHNGSP", "commodities", "daily", "1997-01-07", "Gaz naturel Henry Hub, prix au comptant", "Henry Hub natural gas spot price"),
    ("GASDESW", "commodities", "weekly", "1994-03-21", "Prix du gazole à la pompe (US)", "US diesel retail price"),
    ("PCOPPUSDM", "commodities", "monthly", "1992-01-01", "Prix mondial du cuivre", "Global copper price"),
    ("PALLFNFINDEXM", "commodities", "monthly", "1992-01-01", "Indice mondial des matières premières (FMI)", "Global commodity price index (IMF)"),
    ("PNRGINDEXM", "commodities", "monthly", "1992-01-01", "Indice mondial de l'énergie (FMI)", "Global energy price index (IMF)"),
    ("PWHEAMTUSDM", "commodities", "monthly", "1992-01-01", "Prix mondial du blé", "Global wheat price"),
    ("PMAIZMTUSDM", "commodities", "monthly", "1992-01-01", "Prix mondial du maïs", "Global corn price"),
    ("CLVMNACSCAB1GQDE", "euro", "quarterly", "1991-01-01", "PIB réel de l'Allemagne", "Germany real GDP"),
    ("CLVMNACSCAB1GQFR", "euro", "quarterly", "1980-01-01", "PIB réel de la France", "France real GDP"),
    ("LRHUTTTTFRM156S", "euro", "monthly", "1983-01-01", "Taux de chômage français", "French unemployment rate"),
)

# première date des séries du pipeline
FIRST = {
    "A191RL1Q225SBEA": "1947-04-01", "AAA10Y": "1983-01-03", "AHETPI": "1964-01-01", "AMTMNO": "1992-02-01", "AWHMAN": "1939-01-01",
    "BAA10Y": "1986-01-02", "BAMLC0A0CM": "2023-12-26", "BAMLC0A4CBBB": "2023-12-26", "BAMLH0A0HYM2": "2023-12-26", "CCSA": "1967-01-07",
    "CFNAI": "1967-03-01", "CIVPART": "1948-01-01", "CLVMNACSCAB1GQEA19": "1995-01-01", "CP0000EZ19M086NEST": "1996-12-01",
    "CPIAUCSL": "1947-01-01", "CPIENGSL": "1957-01-01", "CPILFESL": "1957-01-01", "CPIMEDSL": "1947-01-01", "CPIUFDSL": "1947-01-01",
    "CSUSHPINSA": "1987-01-01", "CUSR0000SAH1": "1953-01-01", "DAAA": "1983-01-03", "DBAA": "1986-01-02", "DCOILBRENTEU": "1987-05-20",
    "DCOILWTICO": "1986-01-02", "DEXCAUS": "1971-01-04", "DEXCHUS": "1981-01-02", "DEXJPUS": "1971-01-04", "DEXSZUS": "1971-01-04",
    "DEXUSUK": "1971-01-04", "DFF": "1954-07-01", "DFII10": "2003-01-02", "DFII5": "2003-01-02", "DGORDER": "1992-02-01", "DGS1": "1962-01-02",
    "DGS10": "1962-01-02", "DGS2": "1976-06-01", "DGS20": "1962-01-02", "DGS3": "1962-01-02", "DGS30": "1977-02-15", "DGS5": "1962-01-02",
    "DGS7": "1969-07-01", "DPRIME": "1955-08-04", "DSPIC96": "1959-01-01", "DTB3": "1954-01-04", "DTB4WK": "2001-07-31", "DTB6": "1958-12-09",
    "ECBDFR": "1999-01-01", "ECBMRRFR": "1999-01-01", "EFFR": "2000-07-03", "EMRATIO": "1948-01-01", "FEDFUNDS": "1954-07-01",
    "GASREGW": "1990-08-20", "GDP": "1947-01-01", "GDPC1": "1947-01-01", "GVZCLS": "2008-06-03", "HOUST": "1959-01-01", "ICSA": "1967-01-07",
    "INDPRO": "1919-01-01", "IPMAN": "1972-01-01", "IRLTLT01DEM156N": "1956-05-01", "IRLTLT01FRM156N": "1960-01-01",
    "IRLTLT01GBM156N": "1960-01-01", "IRLTLT01ITM156N": "1991-03-01", "IRLTLT01JPM156N": "1989-01-01", "JTSJOL": "2000-12-01",
    "LRHUTTTTDEM156S": "1991-01-01", "M2SL": "1959-01-01", "MICH": "1978-01-01", "MORTGAGE15US": "1991-08-30", "MORTGAGE30US": "1971-04-02",
    "NFCI": "1971-01-08", "NFCICREDIT": "1971-01-08", "NFCILEVERAGE": "1971-01-08", "NFCIRISK": "1971-01-08", "OVXCLS": "2007-05-10",
    "PAYEMS": "1939-01-01", "PCE": "1959-01-01", "PCEPI": "1959-01-01", "PCEPILFE": "1959-01-01", "PERMIT": "1960-01-01",
    "PPIACO": "1913-01-01", "PSAVERT": "1959-01-01", "RSAFS": "1992-01-01", "RVXCLS": "2004-01-02", "SOFR": "2018-04-03",
    "SP500": "2016-12-23", "STICKCPIM159SFRBATL": "1968-01-01", "STLFSI4": "1993-12-31", "T10Y2Y": "1976-06-01", "T10Y3M": "1982-01-04",
    "T10YFF": "1962-01-02", "T10YIE": "2003-01-02", "T5YFF": "1962-01-02", "T5YIE": "2003-01-02", "T5YIFR": "2003-01-02", "TCU": "1967-01-01",
    "TEDRATE": "1986-01-02", "TOTALSA": "1976-01-01", "TOTCI": "1973-01-03", "U6RATE": "1994-01-01", "UEMPMEAN": "1948-01-01",
    "UMCSENT": "1952-11-01", "UNRATE": "1948-01-01", "VIXCLS": "1990-01-02", "VXNCLS": "2001-02-02", "WALCL": "2002-12-18",
    "WRESBAL": "2002-12-18", "WTREGEN": "2002-12-18",
}

# domaine des séries que la page /macro ne montre que dans « Indicateurs clés »
_KEY_DOMAINS = {"GDP": "growth", "A191RL1Q225SBEA": "growth", "PAYEMS": "labor", "UNRATE": "labor", "CPIAUCSL": "inflation", "PCEPILFE": "inflation",
                "FEDFUNDS": "policy", "DGS10": "curve", "T10Y2Y": "curve", "VIXCLS": "markets"}


def _delay(series_id: str) -> tuple[int, str]:
    """Le délai appliqué par le pipeline et son unité, tels que `publication_lag.availability_dates` les lit."""
    per = fred_periodicity(series_id)
    if per == "daily":
        return publication_lag.DAILY_LAG_BDAYS.get(series_id, publication_lag.DEFAULT_DAILY_LAG_BDAYS), "bdays"
    if per == "weekly":
        return publication_lag.WEEKLY_LAG_DAYS.get(series_id, publication_lag.DEFAULT_WEEKLY_LAG_DAYS), "days"
    default = publication_lag.DEFAULT_MONTHLY_LAG_DAYS if per == "monthly" else publication_lag.DEFAULT_QUARTERLY_LAG_DAYS
    return publication_lag.PERIOD_END_LAG_DAYS.get(series_id, default), "days_after_period"


def catalog(lang: str = "fr") -> list[dict]:
    """Toutes les séries, celles du pipeline d'abord. `delay` : seulement pour elles (aucun délai n'a été établi pour les autres)."""
    domains = {sid: name for name, ids in reversed(D.MACRO_PAGE_SECTIONS) if name != "key" for sid in ids}
    trained = set(D.DEFAULT_UNIVERSE_FRED_SERIES.values())
    rows = []
    for sid, (kind, fr, en) in INSTRUMENTS.items():
        if kind != "macro":
            continue
        delay, unit = _delay(sid)
        rows.append({"id": sid, "name": en if lang == "en" else fr, "domain": domains.get(sid) or _KEY_DOMAINS[sid], "periodicity": fred_periodicity(sid),
                     "first": FIRST.get(sid), "stopped": STOPPED.get(sid), "trained": sid in trained, "delay": delay, "delay_unit": unit})
    rows += [{"id": sid, "name": en if lang == "en" else fr, "domain": domain, "periodicity": per, "first": first, "stopped": None, "trained": False,
              "delay": None, "delay_unit": None} for sid, domain, per, first, fr, en in OTHERS]
    return sorted(rows, key=lambda r: (not r["trained"], r["domain"], r["name"].lower()))
