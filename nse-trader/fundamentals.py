"""Public fundamental-data imports and NSE swing-stock fundamental scoring."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import re
import sqlite3
from pathlib import Path
import uuid
import zipfile
import xml.etree.ElementTree as ET

import pandas as pd
import requests

PARSER_VERSION = "nse-fundamentals-v1"
QUALIFIED = "QUALIFIED"
REVIEW = "REVIEW"
DISQUALIFIED = "DISQUALIFIED"


class FundamentalImportError(ValueError):
    pass


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


CONCEPT_ALIASES = {
    "revenue": ("RevenueFromOperations", "Revenue"),
    "operating_profit": ("ProfitLossFromOperatingActivities", "OperatingProfit", "OperatingProfitLoss",
                          "OperatingProfitBeforeProvisionAndContingencies"),
    "ebitda": ("EBITDA",),
    "net_profit": ("ProfitLossForThePeriod", "NetProfitLossForThePeriod", "ProfitLoss"),
    "eps": ("EarningsPerShare", "BasicEarningsPerShare"),
    "total_assets": ("Assets", "TotalAssets"),
    "total_liabilities": ("Liabilities", "TotalLiabilities"),
    "equity": ("Equity", "TotalEquity"),
    "borrowings": ("Borrowings", "TotalBorrowings"),
    "cash": ("CashAndCashEquivalents", "CashCashEquivalents"),
    "operating_cash_flow": ("NetCashFromOperatingActivities", "CashFlowsFromUsedInOperatingActivities"),
    "investing_cash_flow": ("NetCashFromInvestingActivities",),
    "financing_cash_flow": ("NetCashFromFinancingActivities",),
    "capital_expenditure": ("PurchaseOfPropertyPlantAndEquipment", "CapitalExpenditure"),
    "roe": ("ReturnOnEquity",),
    "roce": ("ReturnOnCapitalEmployed",),
    "debt_equity": ("DebtEquityRatio",),
    "interest_coverage": ("InterestCoverageRatio",),
    "pe": ("PriceToEarningsRatio", "PE"),
    "pb": ("PriceToBookRatio", "PB"),
    "ev_ebitda": ("EnterpriseValueToEBITDA",),
    "promoter_holding": ("PromoterAndPromoterGroupShareholding",),
    "promoter_pledge": ("PromotersPledgedShareholding",),
    "loan_growth": ("LoanGrowth",),
    "deposit_growth": ("DepositGrowth",),
    "net_interest_margin": ("NetInterestMargin",),
    "gnpa": ("GrossNPA", "GrossNPARatio", "GrossNonPerformingAssets",
             "PercentageOfGrossNpa"),
    "nnpa": ("NetNPA", "NetNPARatio", "NetNonPerformingAssets",
             "PercentageOfNetNpa"),
    "roa": ("ReturnOnAssets",),
    "provision_coverage": ("ProvisionCoverageRatio",),
    "capital_adequacy": ("CapitalAdequacyRatio",),
    "cet1": ("CET1Ratio", "CommonEquityTier1Ratio"),
    "cost_to_income": ("CostToIncomeRatio",),
    "aum_growth": ("AssetsUnderManagementGrowth",),
    "nim": ("NetInterestMargin",),
    "solvency_ratio": ("SolvencyRatio",),
    "persistency": ("PersistencyRatio",),
    "expense_ratio": ("ExpenseRatio",),
    "vnb_margin": ("VNBMargin",),
    "embedded_value": ("EmbeddedValue",),
}


def _period_context(context_element: ET.Element, context_by_id: dict[str, dict]) -> dict:
    context_id = context_element.attrib.get("id")
    if not context_id:
        return {}
    if context_id in context_by_id:
        return context_by_id[context_id]
    period = context_element.find(".//{*}period")
    result = {}
    if period is None:
        return result
    instant = period.find("{*}instant")
    start = period.find("{*}startDate")
    end = period.find("{*}endDate")
    if instant is not None:
        result["period_start"] = instant.text or ""
        result["period_end"] = instant.text or ""
        result["period_type"] = "instant"
    elif start is not None and end is not None:
        result["period_start"] = start.text or ""
        result["period_end"] = end.text or ""
        result["period_type"] = "duration"
    context_by_id[context_id] = result
    return result


def _decimal(value: str) -> Decimal:
    text = str(value).strip().replace(",", "")
    try:
        number = Decimal(text)
    except (InvalidOperation, AttributeError):
        raise FundamentalImportError(f"Invalid financial value: {value!r}") from None
    if not number.is_finite():
        raise FundamentalImportError(f"Non-finite financial value: {value!r}")
    return number


def archive_source_file(source: str | Path, archive_dir: str | Path) -> dict:
    source, archive_dir = Path(source), Path(archive_dir)
    if not source.is_file():
        raise FileNotFoundError(source)
    digest = sha256_file(source)
    archive_dir.mkdir(parents=True, exist_ok=True)
    target = archive_dir / f"{digest}_{source.name}"
    if not target.exists():
        target.write_bytes(source.read_bytes())
    elif sha256_file(target) != digest:
        raise FundamentalImportError("Archive source hash conflict")
    return {
        "sha256": digest,
        "source_filename": source.name,
        "archived_path": str(target),
    }


def fetch_official_filing(source_url: str, archive_dir: str | Path,
                          *, session: requests.Session | None = None) -> dict:
    if not re.match(r"^https://", str(source_url).strip(), re.I):
        raise FundamentalImportError("Only HTTPS official filing URLs are accepted")
    http = session or requests.Session()
    response = http.get(source_url, timeout=60)
    if not response.ok:
        raise FundamentalImportError(
            f"Official filing download failed (HTTP {response.status_code})"
        )
    archive_dir = Path(archive_dir)
    archive_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", source_url.rsplit("/", 1)[-1]) or "filing"
    target = archive_dir / name
    target.write_bytes(response.content)
    return archive_source_file(target, archive_dir)


def parse_xbrl_filing(source: str | Path, *,
                      isin: str = "",
                      symbol: str = "",
                      company_name: str = "",
                      filing_type: str = "OTHER",
                      filing_revised: bool = False,
                      consolidated: bool | None = None,
                      publication_timestamp: str | None = None,
                      source_url: str = "",
                      retrieved_at_utc: str | None = None) -> dict:
    source = Path(source)
    if source.is_dir():
        raise FundamentalImportError("A filing file or ZIP is required")
    retrieved = retrieved_at_utc or datetime.now(timezone.utc).isoformat()
    digest = sha256_file(source)
    xml_candidates: list[tuple[str, bytes]] = []
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as archive:
            for name in archive.namelist():
                if name.lower().endswith((".xml", ".xbrl")):
                    xml_candidates.append((name, archive.read(name)))
    else:
        xml_candidates.append((source.name, source.read_bytes()))
    if not xml_candidates:
        raise FundamentalImportError("No XML/XBRL filing document found")

    observed: dict[str, dict] = {}
    unsupported: list[str] = []
    context_by_id: dict[str, dict] = {}
    for document_name, content in xml_candidates:
        try:
            root = ET.fromstring(content)
        except ET.ParseError as exc:
            raise FundamentalImportError(
                f"Invalid XML/XBRL in {document_name}: {exc}"
            ) from exc
        contexts = {}
        for context in root.iter():
            if context.tag.rsplit("}", 1)[-1] == "context":
                contexts[context.attrib.get("id", "")] = _period_context(
                    context, context_by_id
                )
        for element in root.iter():
            local_name = element.tag.rsplit("}", 1)[-1]
            if not element.text or not element.text.strip():
                continue
            aliases = {
                metric: tuple(alias.lower() for alias in names)
                for metric, names in CONCEPT_ALIASES.items()
            }
            metric = next(
                (name for name, names in aliases.items()
                 if local_name.lower() in names),
                None,
            )
            if metric is None:
                continue
            context_id = element.attrib.get("contextRef", "")
            period = contexts.get(context_id, {})
            try:
                number = _decimal(element.text)
            except FundamentalImportError:
                unsupported.append(local_name)
                continue
            prior = observed.get(metric)
            one_context = 1 if context_id.startswith("One") else 0
            concept_priority = 1
            if metric in {"gnpa", "nnpa"} and "Percentage" in local_name:
                concept_priority = 2
            rank = (period.get("period_end", ""), period.get("period_start", ""),
                    one_context, concept_priority, document_name)
            if prior is None or rank > prior["_rank"]:
                observed[metric] = {
                    "_rank": rank,
                    "value": str(number),
                    "unit": element.attrib.get("unitRef", ""),
                    "period_start": period.get("period_start", ""),
                    "period_end": period.get("period_end", ""),
                    "source_value": element.text.strip(),
                    "concept": local_name,
                }

    filing_id = hashlib.sha256(
        f"{digest}|{isin}|{symbol}|{filing_type}|{publication_timestamp or ''}".encode()
    ).hexdigest()
    observations = []
    for metric, item in observed.items():
        observations.append({
            "metric": metric,
            "value": item["value"],
            "unit": item["unit"],
            "period_start": item["period_start"],
            "period_end": item["period_end"],
            "publication_timestamp": publication_timestamp or "",
            "source_value": item["source_value"],
            "validation_status": "VALID",
        })
    return {
        "filing": {
            "filing_id": filing_id,
            "isin": isin.upper(),
            "symbol": symbol.upper(),
            "company_name": company_name,
            "filing_type": filing_type,
            "filing_revised": filing_revised,
            "consolidated": consolidated,
            "publication_timestamp": publication_timestamp or "",
            "source_url": source_url,
            "retrieved_at_utc": retrieved,
            "source_sha256": digest,
            "source_filename": source.name,
            "validation_status": "VALID" if observations else "NO_SUPPORTED_CONCEPTS",
        },
        "observations": observations,
        "unsupported_concepts": sorted(set(unsupported)),
        "filing_period": {
            "start": min((o["period_start"] for o in observations if o["period_start"]), default=""),
            "end": max((o["period_end"] for o in observations if o["period_end"]), default=""),
        },
    }


SCREENER_ALIASES = {
    "revenue": ("sales", "revenue", "total income"),
    "net_profit": ("net profit", "profit after tax", "net income"),
    "operating_profit": ("operating profit", "ebit"),
    "roe": ("roe", "return on equity"),
    "roce": ("roce", "return on capital employed"),
    "debt_equity": ("debt to equity", "debt/equity", "debt equity"),
    "interest_coverage": ("interest coverage",),
    "pe": ("stock p/e", "p/e", "price earnings"),
    "pb": ("price to book", "p/b", "price/book"),
    "ev_ebitda": ("ev/ebitda", "ev ebitda"),
    "promoter_holding": ("promoter holding",),
    "promoter_pledge": ("promoter pledge",),
    "market_cap": ("market capitalisation", "market cap"),
    "operating_cash_flow": ("operating cash flow",),
}


def _header_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()


def import_screener_csv(path: str | Path, *,
                        retrieved_at_utc: str | None = None,
                        source_url: str = "") -> dict:
    path = Path(path)
    frame = pd.read_csv(path, dtype=str)
    frame.columns = [str(column).strip() for column in frame.columns]
    header_keys = {_header_key(column): column for column in frame.columns}
    symbol_header = next(
        (header_keys[key] for key in header_keys
         if "nse code" in key or key in {"symbol", "ticker"}),
        None,
    )
    isin_header = next(
        (header_keys[key] for key in header_keys if "isin" in key),
        None,
    )
    if symbol_header is None:
        raise FundamentalImportError(
            "Screener CSV must include NSE Code or symbol/ticker column"
        )

    digest = sha256_file(path)
    rows = []
    unmapped_columns = []
    for column in frame.columns:
        key = _header_key(column)
        if not any(alias in key for aliases in SCREENER_ALIASES.values()
                   for alias in (_header_key(item) for item in aliases)) and column not in {symbol_header, isin_header}:
            unmapped_columns.append(column)
    for index, raw in frame.iterrows():
        symbol = str(raw.get(symbol_header, "") or "").strip().upper()
        if not symbol:
            continue
        isin = str(raw.get(isin_header, "") or "").strip().upper() if isin_header else ""
        observations = []
        for metric, aliases in SCREENER_ALIASES.items():
            column = next(
                (header_keys[key] for key in header_keys
                 if any(_header_key(alias) in key for alias in aliases)),
                None,
            )
            if column is None:
                continue
            text = str(raw.get(column, "") or "").strip()
            if not text or text.lower() in {"na", "n/a", "-", "nan"}:
                continue
            cleaned = text.replace(",", "").replace("%", "").replace("₹", "").strip()
            try:
                number = _decimal(cleaned)
            except FundamentalImportError:
                observations.append({
                    "metric": metric,
                    "value": None,
                    "unit": "UNKNOWN",
                    "source_value": text,
                    "validation_status": "INVALID",
                })
                continue
            unit = "PERCENT" if "%" in text else "RATIO"
            if metric in {"roe", "roce"}:
                number = number / Decimal("100") if number > Decimal("100") else number
                unit = "PERCENT"
            elif metric == "debt_equity":
                unit = "RATIO"
            observations.append({
                "metric": metric,
                "value": str(number),
                "unit": unit,
                "source_value": text,
                "validation_status": "VALID",
            })
        filing_id = hashlib.sha256(
            f"{digest}|{isin}|{symbol}|{index}".encode("utf-8")
        ).hexdigest()
        rows.append({
            "filing_id": filing_id,
            "isin": isin,
            "symbol": symbol,
            "source_sha256": digest,
            "source_filename": path.name,
            "retrieved_at_utc": retrieved_at_utc or datetime.now(timezone.utc).isoformat(),
            "source_url": source_url,
            "filing_type": "SCREENER_CSV",
            "observations": observations,
        })
    return {
        "source_filename": path.name,
        "source_sha256": digest,
        "imported_rows": len(rows),
        "rows": rows,
        "unmapped_columns": sorted(set(unmapped_columns)),
        "duplicates": len(rows) - len({row["symbol"] for row in rows}),
    }


def store_filing(db_path: str | Path, filing_result: dict) -> None:
    connection = sqlite3.connect(db_path)
    _ensure_fundamental_schema(connection)
    try:
        filing = filing_result["filing"]
        connection.execute(
            """
            INSERT INTO fundamental_filings (
                filing_id, isin, symbol, company_name, filing_type,
                reporting_period_start, reporting_period_end, publication_timestamp,
                filing_revised, consolidated, source_url, retrieved_at_utc,
                source_sha256, source_filename, validation_status
            ) VALUES (
                :filing_id, :isin, :symbol, :company_name, :filing_type,
                :period_start, :period_end, :publication_timestamp,
                :filing_revised, :consolidated, :source_url, :retrieved_at_utc,
                :source_sha256, :source_filename, :validation_status
            )
            ON CONFLICT(filing_id) DO UPDATE SET
                publication_timestamp=excluded.publication_timestamp,
                validation_status=excluded.validation_status
            """,
            {
                **filing,
                "period_start": filing_result["filing_period"]["start"],
                "period_end": filing_result["filing_period"]["end"],
                "filing_revised": int(filing.get("filing_revised", False)),
                "consolidated": None if filing.get("consolidated") is None
                else int(bool(filing["consolidated"])),
            },
        )
        for observation in filing_result["observations"]:
            connection.execute(
                """
                INSERT INTO fundamental_observations (
                    filing_id, metric, value, unit, reporting_period_start,
                    reporting_period_end, publication_timestamp, source_value,
                    validation_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(filing_id, metric) DO UPDATE SET
                    value=excluded.value,
                    unit=excluded.unit,
                    reporting_period_start=excluded.reporting_period_start,
                    reporting_period_end=excluded.reporting_period_end,
                    validation_status=excluded.validation_status
                """,
                (
                    filing["filing_id"], observation["metric"], observation["value"],
                    observation["unit"], observation["period_start"],
                    observation["period_end"], observation["publication_timestamp"],
                    observation["source_value"], observation["validation_status"],
                ),
            )
        connection.commit()
    finally:
        connection.close()


HIGHER_BETTER = {
    "growth": ("revenue", "net_profit", "loan_growth", "deposit_growth",
               "aum_growth", "solvency_ratio", "persistency"),
    "profitability": ("roe", "roce", "net_interest_margin", "nim"),
    "debt": ("interest_coverage", "capital_adequacy", "cet1",
             "provision_coverage"),
    "cash_flow": ("operating_cash_flow",),
    "valuation": ("roe", "roce"),
    "shareholding": ("promoter_holding",),
}


def _decimal_value(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None
    return number if number.is_finite() else None


def _bounded(value: Decimal) -> Decimal:
    if value < 0:
        return Decimal("0")
    if value > 100:
        return Decimal("100")
    return value


def _percentile(values: list[Decimal | None], value: Decimal,
                *, higher_better: bool) -> Decimal | None:
    usable = [item for item in values if item is not None]
    if not usable:
        return None
    if len(usable) == 1:
        return Decimal("50")
    usable.sort(reverse=not higher_better)
    # Strictly bounded percentile rank with no outlier amplification.
    below = sum(1 for item in usable if (item < value if higher_better else item > value))
    return _bounded(Decimal("100") * Decimal(below) / Decimal(max(1, len(usable))))


def _latest_metrics(connection: sqlite3.Connection, isin: str) -> dict[str, Decimal]:
    rows = connection.execute(
        """
        SELECT o.metric, o.value
        FROM fundamental_observations o
        JOIN fundamental_filings f ON f.filing_id=o.filing_id
        WHERE f.isin=? AND o.validation_status='VALID'
          AND o.value IS NOT NULL
        ORDER BY COALESCE(f.publication_timestamp, f.reporting_period_end, ''),
                 COALESCE(o.reporting_period_end, '')
        """,
        (isin,),
    ).fetchall()
    metrics: dict[str, Decimal] = {}
    for metric, value in rows:
        number = _decimal_value(value)
        if number is not None:
            metrics[metric] = number
    return metrics


def _liquidity(connection: sqlite3.Connection, isin: str) -> dict[str, Decimal | int]:
    row = connection.execute(
        """
        SELECT COUNT(*),
               AVG(CASE WHEN turnover IS NOT NULL AND CAST(turnover AS REAL)>0
                        THEN CAST(turnover AS REAL)
                        ELSE CAST(close AS REAL)*volume END)
        FROM daily_bars
        WHERE isin=? 
        """,
        (isin,),
    ).fetchone()
    if not row:
        return {"sessions": 0, "average_turnover": Decimal("0"), "eligible": 0}
    sessions = int(row[0])
    avg_turnover = Decimal(str(row[1] or 0))
    return {
        "sessions": sessions,
        "average_turnover": avg_turnover,
        "eligible": int(sessions >= 252 and avg_turnover >= Decimal("5000000")),
    }


def _ordinary_pillars(metrics: dict[str, Decimal], peer_values: dict[str, list[Decimal]],
                      liquidity: dict) -> tuple[dict[str, Decimal], Decimal]:
    pillars: dict[str, Decimal] = {}
    weights = {
        "growth": Decimal("20"),
        "profitability": Decimal("20"),
        "debt": Decimal("15"),
        "cash_flow": Decimal("15"),
        "valuation": Decimal("10"),
        "shareholding": Decimal("10"),
        "liquidity": Decimal("10"),
    }
    direct = {
        "growth": ["revenue", "net_profit"],
        "profitability": ["roe", "roce"],
        "debt": ["debt_equity", "interest_coverage"],
        "cash_flow": ["operating_cash_flow"],
        "shareholding": ["promoter_holding", "promoter_pledge"],
    }
    for pillar, required in direct.items():
        usable = [metrics[name] for name in required if name in metrics]
        if not usable:
            continue
        scores = []
        for name in required:
            if name not in metrics:
                continue
            higher = name not in {"debt_equity", "promoter_pledge"}
            score = _percentile(peer_values.get(name, []), metrics[name],
                                higher_better=higher)
            if score is not None:
                scores.append(score)
        if scores:
            pillars[pillar] = sum(scores, Decimal("0")) / Decimal(len(scores))

    valuation_metrics = [metrics[name] for name in ("pe", "pb", "ev_ebitda")
                         if name in metrics]
    if valuation_metrics:
        scores = []
        for name in ("pe", "pb", "ev_ebitda"):
            if name in metrics:
                score = _percentile(peer_values.get(name, []), metrics[name],
                                    higher_better=False)
                if score is not None:
                    scores.append(score)
        if scores:
            pillars["valuation"] = sum(scores, Decimal("0")) / Decimal(len(scores))
    if liquidity["eligible"]:
        pillars["liquidity"] = Decimal("100")
    elif liquidity["sessions"] > 0:
        pillars["liquidity"] = Decimal("50")

    available_weight = sum(weights[pillar] for pillar in pillars)
    if available_weight == 0:
        return pillars, Decimal("0")
    total = sum(pillars[pillar] * weights[pillar] for pillar in pillars)
    return pillars, _bounded(total / available_weight)


def _financial_pillar_scores(metrics: dict[str, Decimal],
                             peer_values: dict[str, list[Decimal]],
                             financial_category: str) -> tuple[dict[str, Decimal], Decimal]:
    category_metrics = {
        "BANK": ("loan_growth", "deposit_growth", "net_interest_margin", "gnpa",
                 "nnpa", "provision_coverage", "capital_adequacy", "cet1",
                 "cost_to_income", "roe", "roce"),
        "NBFC": ("aum_growth", "gnpa", "nnpa", "nim", "provision_coverage",
                 "capital_adequacy"),
        "INSURANCE": ("solvency_ratio", "persistency", "expense_ratio",
                      "vnb_margin", "embedded_value"),
    }.get(financial_category.upper(), ())
    pillars: dict[str, Decimal] = {}
    usable_scores: list[Decimal] = []
    for name in category_metrics:
        if name not in metrics:
            continue
        if name in {"gnpa", "nnpa", "cost_to_income", "expense_ratio"}:
            higher = False
        else:
            higher = True
        score = _percentile(peer_values.get(name, []), metrics[name],
                            higher_better=higher)
        if score is not None:
            usable_scores.append(score)
    if usable_scores:
        pillars["sector_specific"] = sum(usable_scores, Decimal("0")) / Decimal(len(usable_scores))
    return pillars, (pillars.get("sector_specific", Decimal("0")))


def generate_fundamental_snapshots(db_path: str | Path,
                                   snapshot_timestamp: str | None = None) -> dict:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    _ensure_fundamental_schema(connection)
    try:
        securities = connection.execute(
            """
            SELECT isin, symbol, company_name, segment, source, effective_date
            FROM securities
            WHERE security_type='EQUITY' AND suspended=0
            """
        ).fetchall()
        timestamp = snapshot_timestamp or datetime.now(timezone.utc).isoformat()
        snapshot_id = timestamp
        results = []
        for isin, symbol, company_name, segment, source, effective_date in securities:
            metrics = _latest_metrics(connection, isin)
            peer_values = {}
            peers = connection.execute(
                "SELECT isin FROM securities WHERE segment=? AND suspended=0",
                (segment,),
            ).fetchall()
            for (peer_isin,) in peers:
                for metric, value in _latest_metrics(connection, peer_isin).items():
                    peer_values.setdefault(metric, []).append(value)
            liquidity = _liquidity(connection, isin)
            category = ("BANK" if "bank" in str(company_name).lower()
                        else "NBFC" if "nbfc" in str(company_name).lower()
                        else "INSURANCE" if "insurance" in str(company_name).lower()
                        else "ORDINARY")
            if category in {"BANK", "NBFC", "INSURANCE"}:
                category_scores, score = _financial_pillar_scores(
                    metrics, peer_values, category
                )
            else:
                category_scores, score = _ordinary_pillars(metrics, peer_values, liquidity)

            reasons = []
            if not metrics:
                reasons.append("NO_SUPPORTED_FINANCIAL_METRICS")
            if liquidity["sessions"] < 252:
                reasons.append("INSUFFICIENT_LIQUIDITY_HISTORY")
            if not liquidity["eligible"]:
                reasons.append("FAILS_MINIMUM_LIQUIDITY")
            debt = metrics.get("debt_equity")
            if debt is not None and debt > Decimal("3"):
                reasons.append("EXCESSIVE_DEBT_EQUITY")
            pledge = metrics.get("promoter_pledge")
            if pledge is not None and pledge > Decimal("50"):
                reasons.append("HIGH_PROMOTER_PLEDGE")

            coverage = Decimal(len(metrics)) / Decimal("25")
            if coverage > 1:
                coverage = Decimal("1")
            status = REVIEW
            if coverage >= Decimal("0.40") and not reasons:
                status = QUALIFIED
            elif any(reason in {
                "EXCESSIVE_DEBT_EQUITY",
                "HIGH_PROMOTER_PLEDGE",
            } for reason in reasons):
                status = DISQUALIFIED
            elif coverage < Decimal("0.20"):
                status = DISQUALIFIED

            latest = connection.execute(
                """
                SELECT COALESCE(MAX(o.reporting_period_end), ''),
                       COALESCE(MAX(f.publication_timestamp), '')
                FROM fundamental_observations o
                JOIN fundamental_filings f ON f.filing_id=o.filing_id
                WHERE f.isin=? 
                """,
                (isin,),
            ).fetchone()
            latest_reporting = latest[0] if latest else ""
            latest_publication = latest[1] if latest else ""
            refs = connection.execute(
                """
                SELECT source_url, source_sha256
                FROM fundamental_filings
                WHERE isin=? AND COALESCE(source_url, '')!=''
                """,
                (isin,),
            ).fetchall()
            snapshot_uuid = hashlib.sha256(
                f"{snapshot_id}|{isin}".encode("utf-8")
            ).hexdigest()
            source_refs = ";".join(
                f"{url}|{digest}" for url, digest in refs if url or digest
            )
            connection.execute(
                """
                INSERT INTO fundamental_snapshots (
                    snapshot_id, snapshot_timestamp, isin, symbol, company_name,
                    sector, financial_category, market_cap_classification,
                    fundamental_score, category_score, qualification_status,
                    data_coverage, latest_reporting_date,
                    latest_publication_timestamp, reason_codes, source_references
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_id) DO UPDATE SET
                    fundamental_score=excluded.fundamental_score,
                    category_score=excluded.category_score,
                    qualification_status=excluded.qualification_status,
                    reason_codes=excluded.reason_codes
                """,
                (
                    snapshot_uuid, timestamp, isin, symbol, company_name,
                    segment or "", category, str(score),
                    json.dumps({key: str(value) for key, value in category_scores.items()},
                               sort_keys=True),
                    status, str(coverage),
                    latest_reporting, latest_publication,
                    ";".join(reasons), source_refs,
                ),
            )
            results.append({
                "isin": isin,
                "symbol": symbol,
                "financial_category": category,
                "fundamental_score": str(score),
                "qualification_status": status,
                "data_coverage": str(coverage),
                "reason_codes": reasons,
            })
        connection.commit()
        counts = {status: sum(1 for row in results if row["qualification_status"] == status)
                  for status in (QUALIFIED, REVIEW, DISQUALIFIED)}
        return {"snapshot_timestamp": timestamp,
                "snapshot_id": snapshot_id,
                "counts": counts,
                "companies": results}
    finally:
        connection.close()


FUNDAMENTAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS fundamental_filings (
    filing_id TEXT PRIMARY KEY,
    isin TEXT,
    symbol TEXT,
    company_name TEXT,
    filing_type TEXT,
    reporting_period_start TEXT,
    reporting_period_end TEXT,
    publication_timestamp TEXT,
    filing_revised INTEGER NOT NULL DEFAULT 0,
    consolidated INTEGER,
    source_url TEXT,
    retrieved_at_utc TEXT,
    source_sha256 TEXT,
    source_filename TEXT,
    validation_status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fundamental_observations (
    filing_id TEXT NOT NULL,
    metric TEXT NOT NULL,
    value TEXT,
    unit TEXT,
    reporting_period_start TEXT,
    reporting_period_end TEXT,
    publication_timestamp TEXT,
    source_value TEXT,
    validation_status TEXT NOT NULL,
    PRIMARY KEY (filing_id, metric),
    FOREIGN KEY (filing_id) REFERENCES fundamental_filings(filing_id)
);
CREATE TABLE IF NOT EXISTS fundamental_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    snapshot_timestamp TEXT NOT NULL,
    isin TEXT NOT NULL,
    symbol TEXT,
    company_name TEXT,
    sector TEXT,
    financial_category TEXT,
    market_cap_classification TEXT,
    fundamental_score TEXT,
    category_score TEXT,
    qualification_status TEXT,
    data_coverage TEXT,
    latest_reporting_date TEXT,
    latest_publication_timestamp TEXT,
    reason_codes TEXT,
    source_references TEXT
);
"""


def _ensure_fundamental_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(FUNDAMENTAL_SCHEMA)
    connection.commit()



def store_screener_import(db_path: str | Path, result: dict) -> None:
    connection = sqlite3.connect(db_path)
    _ensure_fundamental_schema(connection)
    try:
        for row in result["rows"]:
            filing_id = row["filing_id"]
            connection.execute(
                """
                INSERT INTO fundamental_filings (
                    filing_id, isin, symbol, company_name, filing_type,
                    reporting_period_start, reporting_period_end, publication_timestamp,
                    filing_revised, consolidated, source_url, retrieved_at_utc,
                    source_sha256, source_filename, validation_status
                ) VALUES (?, ?, ?, '', 'SCREENER_CSV', '', '', '', 0, NULL, ?, ?, ?, ?, 'VALID')
                ON CONFLICT(filing_id) DO NOTHING
                """,
                (
                    filing_id, row["isin"], row["symbol"], row["source_url"],
                    row["retrieved_at_utc"], row["source_sha256"], row["source_filename"],
                ),
            )
            for observation in row["observations"]:
                connection.execute(
                    """
                    INSERT INTO fundamental_observations (
                        filing_id, metric, value, unit, reporting_period_start,
                        reporting_period_end, publication_timestamp, source_value,
                        validation_status
                    ) VALUES (?, ?, ?, ?, '', '', '', ?, ?)
                    ON CONFLICT(filing_id, metric) DO UPDATE SET
                        value=excluded.value,
                        unit=excluded.unit,
                        validation_status=excluded.validation_status
                    """,
                    (
                        filing_id, observation["metric"], observation["value"],
                        observation["unit"], observation["source_value"],
                        observation["validation_status"],
                    ),
                )
        connection.commit()
    finally:
        connection.close()
