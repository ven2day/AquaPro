"""Canonical NSE Cash Equities Sector CSV Catalog (15 Sectors, 619 Symbols)."""

from __future__ import annotations

from collections import OrderedDict

# Normalized ticker aliases (e.g. CSV underscore variants -> official NSE hyphenated symbols)
TICKER_ALIASES: dict[str, str] = {
    "BAJAJ_AUTO": "BAJAJ-AUTO",
    "SUDEEPHRM": "SUDEEPPHRM",
    "TATAMOTORS": "TMPV",
    "ZOMATO": "ETERNAL",
}

ALL_CSV_SECTORS_SLUG = "all_csv_sectors"

# 15 Balanced NSE Cash-Equity Sector Watchlists covering the full 619-stock universe
NSE_CSV_SECTORS: "OrderedDict[str, dict]" = OrderedDict(
    [
        (
            "sector_banking",
            {
                "name": "Banking",
                "short_name": "Banking",
                "symbols": [
                    "HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK",
                    "INDUSINDBK", "BANKBARODA", "PNB", "CANBK", "UNIONBANK",
                    "FEDERALBNK", "IDFCFIRSTB", "AUBANK", "BANDHANBNK", "RBLBANK",
                    "KARURVYSYA", "CUB", "KTKBANK", "DCBBANK", "CSBBANK",
                    "SOUTHBANK", "TMB", "J&KBANK", "INDIANB", "MAHABANK",
                    "IOB", "CENTRALBK", "UCOBANK", "BANKINDIA", "IDBI",
                    "YESBANK", "EQUITASBNK", "UJJIVANSFB", "JSFB",
                ],
            },
        ),
        (
            "sector_nbfc_housing",
            {
                "name": "NBFCs, Housing & Microfinance",
                "short_name": "NBFC & Housing",
                "symbols": [
                    "BAJFINANCE", "BAJAJFINSV", "SHRIRAMFIN", "CHOLAFIN", "CHOLAHLDNG",
                    "MUTHOOTFIN", "MANAPPURAM", "JIOFIN", "PFC", "RECLTD",
                    "IRFC", "IREDA", "HUDCO", "LICHSGFIN", "PNBHOUSING",
                    "BAJAJHFL", "AADHARHFC", "AAVAS", "APTUS", "HOMEFIRST",
                    "CANFINHOME", "SAMMAANCAP", "FIVESTAR", "CREDITACC", "SBFC",
                    "M&MFIN", "LTF", "POONAWALLA", "PIRAMALFIN", "ABCAPITAL",
                    "TATACAP", "HDBFS", "FEDFINA", "CGCL", "IFCI",
                    "TATAINVEST", "SBICARD",
                ],
            },
        ),
        (
            "sector_insurance_markets",
            {
                "name": "Insurance, Exchanges & Wealth",
                "short_name": "Insurance & Markets",
                "symbols": [
                    "LICI", "SBILIFE", "HDFCLIFE", "ICICIGI", "STARHEALTH",
                    "NIACL", "GICRE", "GODIGIT", "MFSL", "NIVABUPA",
                    "CANHLIFE", "BSE", "MCX", "CDSL", "CAMS",
                    "KFINTECH", "IEX", "HDFCAMC", "ICICIAMC", "ABSLAMC",
                    "CRAMC", "ANGELONE", "MOTILALOFS", "NUVAMA", "360ONE",
                    "ANANDRATHI", "JMFINANCIL", "IIFL", "IIFLCAPS", "EDELWEISS",
                    "PRUDENT", "SHAREINDIA", "CHOICEIN", "RELIGARE",
                ],
            },
        ),
        (
            "sector_it_tech",
            {
                "name": "IT Services & Digital Platforms",
                "short_name": "IT & Tech",
                "symbols": [
                    "TCS", "INFY", "HCLTECH", "WIPRO", "TECHM",
                    "LTM", "MPHASIS", "PERSISTENT", "COFORGE", "TATAELXSI",
                    "KPITTECH", "TATATECH", "CYIENT", "BSOFT", "ZENSARTECH",
                    "SONATSOFTW", "HAPPSTMNDS", "HEXT", "NEWGEN", "INTELLECT",
                    "TANLA", "AURIONPRO", "ROUTE", "LATENTVIEW", "FSL",
                    "SAGILITY", "QUESS", "CMSINFO", "NAUKRI", "POLICYBZR",
                    "PAYTM", "RATEGAIN", "CARTRADE", "IXIGO", "NAZARA",
                    "ZAGGLE", "BLACKBUCK", "PINELABS", "CCAVENUE", "BLS",
                    "URBANCO", "PWL",
                ],
            },
        ),
        (
            "sector_telecom_defense_ems",
            {
                "name": "Telecom, Defense Tech & EMS",
                "short_name": "Telecom & Defense",
                "symbols": [
                    "BHARTIARTL", "INDUSTOWER", "IDEA", "TTML", "RAILTEL",
                    "ITI", "TEJASNET", "STLTECH", "HFCL", "BBOX",
                    "BEL", "HAL", "BDL", "DATAPATTNS", "PARAS",
                    "ASTRAMICRO", "APOLLO", "AXISCADES", "ZENTEC", "MTARTECH",
                    "AEQUS", "DIXON", "KAYNES", "SYRMA", "AVALON",
                    "NETWEB", "PGEL", "WAAREEENER", "PREMIERENE", "WEBELSOLAR",
                    "VIKRAMSOLR", "EMMVEE", "UTLSOLAR",
                ],
            },
        ),
        (
            "sector_pharma",
            {
                "name": "Pharma & Life Sciences",
                "short_name": "Pharma",
                "symbols": [
                    "SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "LUPIN",
                    "AUROPHARMA", "TORNTPHARM", "MANKIND", "ZYDUSLIFE", "BIOCON",
                    "IPCALAB", "GLENMARK", "LAURUSLABS", "GLAND", "NATCOPHARM",
                    "GRANULES", "APLLTD", "PFIZER", "JUBLPHARMA", "WOCKPHARMA",
                    "EMCURE", "PPLPHARMA", "CONCORDBIO", "SAILIFE", "SYNGENE",
                    "ALIVUS", "AKUMS", "BLUEJET", "ONESOURCE", "RUBICON",
                    "ANTHEM", "SPARC", "VIYASH", "COHANCE", "INDGN",
                    "SUPRIYA", "STAR", "MARKSANS", "AARTIDRUGS", "SHILPAMED",
                    "AARTIPHARM", "ACUTAAS", "ANURAS", "CORONA", "SUDEEPPHRM",
                    "CUPID",
                ],
            },
        ),
        (
            "sector_healthcare",
            {
                "name": "Healthcare, Hospitals & Diagnostics",
                "short_name": "Healthcare",
                "symbols": [
                    "APOLLOHOSP", "MAXHEALTH", "FORTIS", "MEDANTA", "NH",
                    "KIMS", "ASTERDM", "RAINBOW", "HCG", "JLHL",
                    "YATHARTH", "PARKHOSPS", "AGARWALEYE", "JSLL", "LALPATHLAB",
                    "METROPOLIS", "THYROCARE", "VIJAYA", "MEDPLUS", "LENSKART",
                ],
            },
        ),
        (
            "sector_auto",
            {
                "name": "Automobiles & Auto Ancillaries",
                "short_name": "Auto",
                "symbols": [
                    "MARUTI", "M&M", "TMPV", "TMCV", "EICHERMOT",
                    "BAJAJ-AUTO", "TVSMOTOR", "HEROMOTOCO", "HYUNDAI", "FORCEMOT",
                    "OLECTRA", "OLAELEC", "ATHERENERG", "MOTHERSON", "MSUMI",
                    "BHARATFORG", "SONACOMS", "UNOMINDA", "ENDURANCE", "CUMMINSIND",
                    "EXIDEIND", "ARE&M", "BALKRISIND", "APOLLOTYRE", "CEATLTD",
                    "JKTYRE", "CRAFTSMAN", "SANSERA", "GABRIEL", "VARROC",
                    "PRICOLLTD", "MINDACORP", "ASKAUTOLTD", "LUMAXTECH", "SHRIPISTON",
                    "JAMNAAUTO", "BANCOINDIA", "BELRISE", "JBMA", "TENNIND",
                    "BALUFORGE", "RKFORGE", "TIINDIA",
                ],
            },
        ),
        (
            "sector_capital_goods",
            {
                "name": "Capital Goods, Electricals & Shipyards",
                "short_name": "Capital Goods",
                "symbols": [
                    "LT", "SIEMENS", "ENRIN", "ABB", "CGPOWER",
                    "POWERINDIA", "BHEL", "THERMAX", "POLYCAB", "KEI",
                    "HAVELLS", "RRKABEL", "FINCABLES", "DIACABS", "SCHNEIDER",
                    "GVT&D", "TARIL", "ATLANTAELE", "QPOWER", "MAZDOCK",
                    "COCHINSHIP", "GRSE", "TRITURBINE", "ELGIEQUIP", "KIRLOSENG",
                    "KIRLPNU", "KSB", "SHAKTIPUMP", "OSWALPUMPS", "ACE",
                    "BEML", "TITAGARH", "JWL", "TEXRAIL", "ELECON",
                    "AIAENG", "CARBORUNIV", "HBLENGINE", "AZAD", "JYOTICNC",
                    "INOXINDIA", "GMMPFAUDLR", "IONEXCHANG", "KRN", "GREAVESCOT",
                    "TDPOWERSYS", "SKIPPER", "SUZLON", "INOXWIND", "APARINDS",
                    "WELCORP", "USHAMART", "TIMETECHNO", "CROMPTON", "VOLTAS",
                    "BLUESTARCO", "AMBER",
                ],
            },
        ),
        (
            "sector_metals_cement",
            {
                "name": "Metals, Mining & Cement",
                "short_name": "Metals & Cement",
                "symbols": [
                    "TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "JINDALSTEL",
                    "SAIL", "NMDC", "NSLNISP", "NATIONALUM", "HINDZINC",
                    "HINDCOPPER", "JSL", "APLAPOLLO", "LLOYDSME", "SHYAMMETL",
                    "GPIL", "MIDHANI", "MOIL", "SANDUMA", "ASHAPURMIN",
                    "GMDCLTD", "GRAVITA", "JAINREC", "MAHSEAMLES", "JINDALSAW",
                    "ELECTCAST", "JAYNECOIND", "JAIBALAJI", "ULTRACEMCO", "GRASIM",
                    "AMBUJACEM", "DALBHARAT", "RAMCOCEM", "NUVOCO", "JSWCEMENT",
                    "STARCEMENT", "INDIACEM", "CEMPRO", "ADANIENT", "MMTC",
                    "MSTCLTD", "LLOYDSENT", "REFEX",
                ],
            },
        ),
        (
            "sector_chemicals_paints",
            {
                "name": "Chemicals, Paints & Fertilizers",
                "short_name": "Chemicals & Paints",
                "symbols": [
                    "PIDILITIND", "ASIANPAINT", "BERGEPAINT", "KANSAINER", "JSWDULUX",
                    "SRF", "PIIND", "NAVINFLUOR", "FLUOROCHEM", "UPL",
                    "COROMANDEL", "DEEPAKNTR", "DEEPAKFERT", "AARTIIND", "CLEAN",
                    "TATACHEM", "SUMICHEM", "CHAMBLFERT", "GNFC", "GSFC",
                    "RCF", "NFL", "PARADEEP", "RALLIS", "AETHER",
                    "NEOGEN", "ACI", "HSCL", "PCBL", "RAIN",
                    "GRAPHITE", "LXCHEM", "JUBLINGREA", "GHCL", "ELLEN",
                    "BORORENEW",
                ],
            },
        ),
        (
            "sector_fmcg_agri_textiles",
            {
                "name": "FMCG, Agri, Beverages & Textiles",
                "short_name": "FMCG & Textiles",
                "symbols": [
                    "HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "TATACONSUM",
                    "VBL", "DABUR", "MARICO", "GODREJCP", "COLPAL",
                    "EMAMILTD", "ZYDUSWELL", "PATANJALI", "BECTORFOOD", "CCL",
                    "LTFOODS", "KRBL", "GAEL", "AWL", "GOKULAGRO",
                    "MANORAMA", "AVANTIFEED", "GODFRYPHLP", "UNITDSPR", "UBL",
                    "RADICO", "ABDL", "TI", "PICCADIL", "BALRAMCHIN",
                    "RENUKA", "TRIVENI", "EIDPARRY", "TRIDENT", "WELSPUNLIV",
                    "KPRMILL", "ARVIND", "VTL", "GOKEX", "PGIL",
                    "RAYMONDLSL", "KITEX", "ALOKINDS", "JKPAPER", "SFL",
                    "VIPIND",
                ],
            },
        ),
        (
            "sector_retail_durables",
            {
                "name": "Retail, Jewellery & Building Durables",
                "short_name": "Retail & Durables",
                "symbols": [
                    "TITAN", "TRENT", "DMART", "VMM", "KALYANKJIL",
                    "SENCO", "SKYGOLD", "PCJEWELLER", "BLUESTONE", "PNGJL",
                    "IGIL", "NYKAA", "FIRSTCRY", "MEESHO", "ABFRL",
                    "ABLBL", "MANYAVAR", "ARVINDFASN", "BATAINDIA", "CAMPUS",
                    "REDTAPE", "VAIBHAVGBL", "HONASA", "V2RETAIL", "AVL",
                    "EMIL", "WHIRLPOOL", "LGEINDIA", "CELLO", "EUREKAFORB",
                    "VGUARD", "ASTRAL", "SUPREMEIND", "FINPIPE", "KAJARIACER",
                    "CENTURYPLY", "EPL", "ICIL", "CPPLUS", "REDINGTON",
                    "RTNINDIA",
                ],
            },
        ),
        (
            "sector_hotels_media_realty",
            {
                "name": "Hotels, QSR, Media & Real Estate",
                "short_name": "Hotels & Realty",
                "symbols": [
                    "INDHOTEL", "ITCHOTELS", "EIHOTEL", "LEMONTREE", "SAMHI",
                    "THELEELA", "IRCTC", "THOMASCOOK", "JUBLFOOD", "DEVYANI",
                    "SAPPHIRE", "RBA", "PVRINOX", "SUNTV", "ZEEL",
                    "NETWORK18", "SAREGAMA", "TIPSMUSIC", "PFOCUS", "DLF",
                    "LODHA", "GODREJPROP", "OBEROIRLTY", "PRESTIGE", "BRIGADE",
                    "PHOENIXLTD", "ANANTRAJ", "SIGNATURE", "SUNTECK", "DBREALTY",
                    "TARC", "EMBDL", "LOTUSDEV", "AWFIS",
                ],
            },
        ),
        (
            "sector_infra_energy_logistics",
            {
                "name": "Infra, Logistics, Oil & Power",
                "short_name": "Infra, Oil & Power",
                "symbols": [
                    "RELIANCE", "ONGC", "OIL", "IOC", "BPCL",
                    "HINDPETRO", "MRPL", "CHENNPETRO", "CASTROLIND", "COALINDIA",
                    "GAIL", "IGL", "MGL", "ATGL", "PETRONET",
                    "AEGISLOG", "AEGISVOPAK", "NTPC", "NTPCGREEN", "POWERGRID",
                    "TATAPOWER", "ADANIPOWER", "ADANIGREEN", "ADANIENSOL", "JSWENERGY",
                    "TORNTPOWER", "NHPC", "SJVN", "CESC", "NLCINDIA",
                    "KPIGREEN", "INOXGREEN", "JPPOWER", "RPOWER", "RTNPOWER",
                    "PTC", "NAVA", "SWANCORP", "ACMESOLAR", "ADANIPORTS",
                    "GMRAIRPORT", "JSWINFRA", "GPPL", "CONCOR", "INDIGO",
                    "DELHIVERY", "ETERNAL", "SWIGGY", "GESHIP", "SCI",
                    "TVSSCS", "RVNL", "IRCON", "RITES", "NBCC",
                    "IRB", "NCC", "KNRCON", "HGINFRA", "PNCINFRA",
                    "ASHOKA", "HCC", "AFCONS", "KEC", "ENGINERSIN",
                    "WABAG", "PRAJIND", "SWSOLAR", "TRANSRAILL", "LLOYDSENGG",
                    "GMRP&UI", "EIEL", "TECHNOE",
                ],
            },
        ),
    ]
)


def get_sector_universes_map() -> dict[str, list[str]]:
    """Return mapping of sector slug -> symbol list plus the combined 619-stock universe."""
    out: dict[str, list[str]] = {}
    all_syms: list[str] = []
    seen: set[str] = set()
    for slug, meta in NSE_CSV_SECTORS.items():
        syms = list(dict.fromkeys(meta["symbols"]))
        out[slug] = syms
        for s in syms:
            if s not in seen:
                seen.add(s)
                all_syms.append(s)
    out[ALL_CSV_SECTORS_SLUG] = all_syms
    return out


def get_sector_catalog_list() -> list[dict]:
    """Return detailed sector metadata with ready-to-download CSV payloads."""
    items: list[dict] = []
    for slug, meta in NSE_CSV_SECTORS.items():
        syms = list(dict.fromkeys(meta["symbols"]))
        csv_text = "Symbol,Sector\n" + "\n".join(f"{s},{meta['name']}" for s in syms)
        items.append(
            {
                "slug": slug,
                "name": meta["name"],
                "short_name": meta["short_name"],
                "label": f"Sector: {meta['short_name']}",
                "count": len(syms),
                "symbols": syms,
                "sample": syms[:6],
                "csv_text": csv_text,
                "is_sector": True,
            }
        )
    return items


def build_ticker_to_sector_map() -> dict[str, str]:
    """Return TICKER -> Sector display name for every stock in the 15-sector CSV catalog."""
    mapping: dict[str, str] = {}
    for _slug, meta in NSE_CSV_SECTORS.items():
        sec_name = str(meta["short_name"])
        for sym in meta["symbols"]:
            mapping[sym.upper()] = sec_name
    return mapping
