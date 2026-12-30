"""Lightweight multi-source reference integrity scanner ("参考文献扫雷").

Checks citations/DOIs/PMIDs/BibTeX against real public academic metadata sources:
- OpenAlex (is_retracted, citations, journal, ISSN, reconstructed abstract)
- Crossref (Retraction Watch updates, Expression of Concern, metadata verification)
- PubMed E-utilities esummary (NLM publication types: Retracted Publication / EoC / Erratum)
- Transparent local rule checks (Tortured Phrases, DOI/title mismatch hallucination check,
  user-maintained warning journal blacklist, bioinformatics reproducibility advisory)
"""
from __future__ import annotations

import asyncio
import re
from typing import Any
from urllib.parse import quote

import httpx

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]}]+)", re.IGNORECASE)
PMID_TAG_RE = re.compile(r"\bPMID\s*[:#]?\s*(\d{5,9})\b", re.IGNORECASE)
PURE_PMID_RE = re.compile(r"^\s*(\d{6,9})\s*$")
BIB_ENTRY_RE = re.compile(r"@\w+\s*\{[\s\S]*?\n\}", re.MULTILINE)

# Curated high-specificity "tortured phrases" from Problematic Paper Screener (Cabanac et al.)
TORTURED_PHRASES: list[tuple[str, str]] = [
    ("counterfeit consciousness", "artificial intelligence"),
    ("counterfeit neural", "artificial neural"),
    ("bosom peril", "breast cancer"),
    ("bosom disease", "breast cancer"),
    ("profound neural", "deep neural"),
    ("profound learning", "deep learning"),
    ("irregular woodland", "random forest"),
    ("irregular backwoods", "random forest"),
    ("colossal information", "big data"),
    ("haze computing", "cloud computing"),
    ("fluffy rationale", "fuzzy logic"),
    ("signal to clamor", "signal to noise"),
    ("glucose resilience", "glucose tolerance"),
    ("mean squared mistake", "mean squared error"),
    ("backing vector machine", "support vector machine"),
    ("k-closest neighbor", "k-nearest neighbor"),
    ("flag to commotion", "signal to noise"),
    ("worldwide positioning framework", "global positioning system"),
    ("parkinson's sickness", "parkinson's disease"),
    ("alzheimer's sickness", "alzheimer's disease"),
]

BIO_COMP_RE = re.compile(
    r"\b(rna-?seq|single[- ]cell|scrna|transcriptom|bioinformatic|prognostic signature|"
    r"machine learning|deep learning|multi-?omics|differential expression|co-?expression)\b",
    re.IGNORECASE,
)
OPEN_DATA_CODE_RE = re.compile(
    r"(GSE\d+|GSM\d+|PRJNA\d+|SRP\d+|SRR\d+|E-MTAB-\d+|TCGA|GTEx|GEO\b|SRA\b|"
    r"github\.com|gitlab\.com|zenodo\.org|figshare|bioconductor|cran\.r-project|"
    r"open[- ]source|code availability|publicly available)",
    re.IGNORECASE,
)

STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "using", "based",
    "analysis", "study", "effect", "effects", "role", "human", "cell", "cells",
    "gene", "genes", "expression", "between", "through", "during", "after", "under",
}


def _clean_doi(raw: str) -> str:
    s = (raw or "").strip()
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s, flags=re.IGNORECASE)
    s = s.rstrip(".,;)]}>\"'")
    return s.strip()


def _extract_bib_field(block: str, field: str) -> str:
    m = re.search(rf"\b{field}\s*=\s*(?:\{{([^{{}}]*)\}}|\"([^\"]*)\"|(\d+))", block, re.IGNORECASE)
    if not m:
        return ""
    val = m.group(1) or m.group(2) or m.group(3) or ""
    return re.sub(r"\s+", " ", val).strip()


def parse_references(raw_text: str, max_items: int = 50) -> list[dict[str, str]]:
    """Parse pasted DOIs, PMIDs, BibTeX entries, or numbered reference lines."""
    text = (raw_text or "").strip()
    if not text:
        return []

    items: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(entry: dict[str, str]):
        key = (entry.get("doi") or "").lower() or f"pmid:{entry.get('pmid')}" if (entry.get("doi") or entry.get("pmid")) else entry.get("query", "").lower()[:120]
        if not key or key in seen:
            return
        seen.add(key)
        items.append(entry)

    # 1. BibTeX entries if present
    if "@" in text and "{" in text:
        bib_blocks = BIB_ENTRY_RE.findall(text)
        if bib_blocks:
            for block in bib_blocks:
                doi = _clean_doi(_extract_bib_field(block, "doi"))
                pmid = re.sub(r"\D+", "", _extract_bib_field(block, "pmid"))
                title = _extract_bib_field(block, "title")
                year = _extract_bib_field(block, "year")
                journal = _extract_bib_field(block, "journal") or _extract_bib_field(block, "booktitle")
                if doi or pmid or title:
                    _add({
                        "raw": title or doi or f"PMID:{pmid}",
                        "doi": doi,
                        "pmid": pmid,
                        "title_hint": title,
                        "year_hint": year,
                        "journal_hint": journal,
                        "query": title or doi or pmid,
                    })
                if len(items) >= max_items:
                    return items
            return items

    # 2. Line-by-line (numbered refs, plain DOIs, PMIDs, or titles)
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if DOI_RE.match(line):
            cleaned_line = line
        else:
            cleaned_line = re.sub(r"^\s*(?:\[\d+\]\s*|\d+[.)、]\s+)", "", line).strip()
        if not cleaned_line:
            continue
        doi_m = DOI_RE.search(cleaned_line)
        pmid_m = PMID_TAG_RE.search(cleaned_line)
        doi = _clean_doi(doi_m.group(1)) if doi_m else ""
        pmid = pmid_m.group(1) if pmid_m else ""
        if not doi and not pmid:
            pure = PURE_PMID_RE.match(cleaned_line)
            if pure:
                pmid = pure.group(1)
        # Extract a rough title hint when user pasted a full citation alongside DOI/PMID
        title_hint = cleaned_line
        if doi:
            title_hint = DOI_RE.sub("", title_hint)
            title_hint = re.sub(r"https?://(dx\.)?doi\.org/\S*", "", title_hint, flags=re.IGNORECASE)
            title_hint = re.sub(r"\bdoi\s*[:：]?\s*", "", title_hint, flags=re.IGNORECASE)
        if pmid:
            title_hint = PMID_TAG_RE.sub("", title_hint)
            if PURE_PMID_RE.match(title_hint):
                title_hint = ""
        title_hint = re.sub(r"\s+", " ", title_hint).strip(" .;,|-")
        _add({
            "raw": cleaned_line[:280],
            "doi": doi,
            "pmid": pmid,
            "title_hint": title_hint if len(title_hint) >= 12 else "",
            "year_hint": "",
            "journal_hint": "",
            "query": title_hint or doi or pmid,
        })
        if len(items) >= max_items:
            break
    return items


def _reconstruct_abstract(inv: dict | None) -> str:
    if not isinstance(inv, dict) or not inv:
        return ""
    pairs: list[tuple[int, str]] = []
    for word, positions in inv.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int):
                pairs.append((pos, str(word)))
    if not pairs:
        return ""
    pairs.sort(key=lambda x: x[0])
    return " ".join(w for _, w in pairs[:400])


def _content_tokens(text: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {t for t in toks if t not in STOP_WORDS}


def _title_overlap(hint: str, resolved: str) -> float:
    a = _content_tokens(hint)
    b = _content_tokens(resolved)
    if len(a) < 4 or len(b) < 3:
        return 1.0  # too short to judge mismatch safely
    inter = len(a & b)
    return inter / max(1, min(len(a), len(b)))


def _normalize_blacklist(blacklist_lines: list[str] | None) -> tuple[list[str], set[str]]:
    names: list[str] = []
    issns: set[str] = set()
    for raw in blacklist_lines or []:
        s = str(raw or "").strip()
        if not s or s.startswith("#"):
            continue
        compact = s.replace("-", "").upper()
        if re.fullmatch(r"\d{7}[\dX]", compact):
            issns.add(compact)
        else:
            names.append(s.lower())
    return names, issns


def evaluate_reference(
    item: dict[str, Any],
    *,
    openalex: dict[str, Any] | None = None,
    crossref: dict[str, Any] | None = None,
    pubmed_summary: dict[str, Any] | None = None,
    pubpeer_comments: int | None = None,
    blacklist: list[str] | None = None,
) -> dict[str, Any]:
    """Combine multi-source signals into a transparent 4-level verdict."""
    flags: list[dict[str, str]] = []
    severity_rank = {"green": 0, "yellow": 1, "orange": 2, "red": 3}
    level = "green"

    def add_flag(sev: str, code: str, source: str, message: str):
        nonlocal level
        flags.append({"severity": sev, "code": code, "source": source, "message": message})
        if severity_rank[sev] > severity_rank[level]:
            level = sev

    # Resolve canonical metadata
    doi = _clean_doi(item.get("doi") or "")
    pmid = str(item.get("pmid") or "").strip()
    title = ""
    journal = ""
    year = ""
    authors = ""
    cited_by: int | None = None
    issns: list[str] = []
    abstract = str(item.get("abstract") or "")

    if crossref:
        cr_titles = crossref.get("title") or []
        if isinstance(cr_titles, list) and cr_titles:
            title = str(cr_titles[0]).strip()
        cr_j = crossref.get("container-title") or []
        if isinstance(cr_j, list) and cr_j:
            journal = str(cr_j[0]).strip()
        if not doi and crossref.get("DOI"):
            doi = _clean_doi(str(crossref["DOI"]))
        for k in ("published-print", "published-online", "issued", "created"):
            dp = (crossref.get(k) or {}).get("date-parts") or []
            if dp and dp[0]:
                year = str(dp[0][0])
                break
        cr_auth = crossref.get("author") or []
        if isinstance(cr_auth, list) and cr_auth:
            names = []
            for a in cr_auth[:4]:
                nm = " ".join(x for x in [a.get("given"), a.get("family")] if x).strip()
                if nm:
                    names.append(nm)
            authors = ", ".join(names) + (" et al." if len(cr_auth) > 4 else "")
        for x in crossref.get("ISSN") or []:
            issns.append(str(x))
        if not abstract and crossref.get("abstract"):
            abstract = re.sub(r"<[^>]+>", " ", str(crossref["abstract"])).strip()

    if openalex:
        if not title and openalex.get("title"):
            title = str(openalex["title"]).strip()
        src = ((openalex.get("primary_location") or {}).get("source") or {})
        if not journal and src.get("display_name"):
            journal = str(src["display_name"]).strip()
        for x in src.get("issn") or []:
            if str(x) not in issns:
                issns.append(str(x))
        if src.get("issn_l") and str(src["issn_l"]) not in issns:
            issns.append(str(src["issn_l"]))
        if not year and openalex.get("publication_year"):
            year = str(openalex["publication_year"])
        if openalex.get("cited_by_count") is not None:
            cited_by = int(openalex["cited_by_count"])
        ids = openalex.get("ids") or {}
        if not doi and ids.get("doi"):
            doi = _clean_doi(str(ids["doi"]))
        if not pmid and ids.get("pmid"):
            m = re.search(r"(\d+)$", str(ids["pmid"]))
            if m:
                pmid = m.group(1)
        if not authors and openalex.get("authorships"):
            names = [
                str((a.get("author") or {}).get("display_name") or "").strip()
                for a in (openalex.get("authorships") or [])[:4]
            ]
            names = [n for n in names if n]
            if names:
                authors = ", ".join(names) + (" et al." if len(openalex.get("authorships") or []) > 4 else "")
        if not abstract and openalex.get("abstract_inverted_index"):
            abstract = _reconstruct_abstract(openalex.get("abstract_inverted_index"))

    if pubmed_summary:
        if not title and pubmed_summary.get("title"):
            title = str(pubmed_summary["title"]).strip().rstrip(".")
        if not journal and pubmed_summary.get("fulljournalname"):
            journal = str(pubmed_summary["fulljournalname"]).strip()
        if not year and pubmed_summary.get("pubdate"):
            m = re.search(r"(19|20)\d{2}", str(pubmed_summary["pubdate"]))
            if m:
                year = m.group(0)
        if not authors and pubmed_summary.get("authors"):
            names = [str(a.get("name") or "").strip() for a in (pubmed_summary.get("authors") or [])[:4] if a.get("name")]
            if names:
                authors = ", ".join(names) + (" et al." if len(pubmed_summary.get("authors") or []) > 4 else "")

    verified = bool(openalex or crossref or pubmed_summary)
    if not verified:
        add_flag(
            "red",
            "unverified",
            "多源核验",
            "未在 Crossref / OpenAlex / PubMed 检索到该文献，请警惕 AI 幻觉编造或 DOI/PMID 录入错误。",
        )

    # 1. Retraction / Expression of Concern checks (RED hard mines)
    if openalex and openalex.get("is_retracted"):
        add_flag("red", "retracted_openalex", "OpenAlex / Retraction Watch", "OpenAlex 标记该文献已被撤稿（is_retracted=true），严禁继续引用。")

    if crossref:
        cr_type = str(crossref.get("type") or "").lower()
        if "retract" in cr_type:
            add_flag("red", "retracted_crossref_type", "Crossref", f"Crossref 文档类型为 {cr_type}（撤稿相关记录）。")
        for upd in crossref.get("updated-by") or []:
            utype = str(upd.get("type") or "").lower()
            ulabel = str(upd.get("label") or "").lower()
            if "retract" in utype or "retract" in ulabel:
                add_flag("red", "retracted_crossref", "Crossref / Retraction Watch", f"Crossref 记录存在撤稿更新（{upd.get('label') or upd.get('type')}），严禁引用。")
            elif "concern" in utype or "concern" in ulabel:
                add_flag("red", "eoc_crossref", "Crossref", f"期刊已发布关注声明（Expression of Concern：{upd.get('label') or upd.get('type')}），高撤稿风险。")
            elif "errat" in utype or "correct" in utype or "corrig" in utype:
                add_flag("yellow", "erratum_crossref", "Crossref", f"存在勘误/更正记录（{upd.get('label') or upd.get('type')}），引用前请核对关键数据是否已修正。")
        rel = crossref.get("relation") or {}
        if isinstance(rel, dict):
            if rel.get("is-retracted-by"):
                add_flag("red", "retracted_relation", "Crossref", "Crossref relation 标记 is-retracted-by（已被撤稿）。")
            if rel.get("has-expression-of-concern"):
                add_flag("red", "eoc_relation", "Crossref", "Crossref relation 标记存在 Expression of Concern（关注声明）。")

    if pubmed_summary:
        pubtypes = [str(t) for t in (pubmed_summary.get("pubtype") or [])]
        for pt in pubtypes:
            low = pt.lower()
            if "retracted publication" in low or "retraction of publication" in low:
                add_flag("red", "retracted_pubmed", "PubMed", f"PubMed 官方标记为 {pt}（已撤稿）。")
            elif "expression of concern" in low:
                add_flag("red", "eoc_pubmed", "PubMed", f"PubMed 官方标记为 {pt}（关注声明）。")
            elif "published erratum" in low:
                add_flag("yellow", "erratum_pubmed", "PubMed", "PubMed 标记存在 Published Erratum（已发布勘误），建议核对原更正内容。")

    if title and re.match(r"^\s*(retracted|retraction\s*(notice|note|of)|withdrawn)\b", title, re.IGNORECASE):
        add_flag("red", "retracted_title", "标题核查", "文献标题带有 RETRACTED / WITHDRAWN 标记。")

    # 2. Title mismatch / hallucination check
    hint = str(item.get("title_hint") or "").strip()
    if verified and title and hint:
        # Only check mismatch if user provided an explicit DOI/PMID AND also a citation/title string
        if item.get("doi") or item.get("pmid"):
            ov = _title_overlap(hint, title)
            if ov < 0.25:
                add_flag(
                    "red",
                    "title_mismatch",
                    "交叉核对",
                    f"粘贴的引文文本与 DOI/PMID 解析标题高度不一致（重合度 {ov:.0%}），疑似张冠李戴或 AI 幻觉引文。",
                )
        else:
            ov = _title_overlap(hint, title)
            if ov < 0.45:
                add_flag(
                    "yellow",
                    "fuzzy_match",
                    "交叉核对",
                    f"无 DOI/PMID 仅按文本模糊匹配（重合度 {ov:.0%}），请确认解析出的文献是否为你引用的原文。",
                )

    # 3. PubPeer active comments
    if pubpeer_comments is not None and pubpeer_comments > 0:
        add_flag(
            "orange",
            "pubpeer_comments",
            "PubPeer",
            f"PubPeer 存在 {pubpeer_comments} 条同行公开质疑评论（常见为图像重复、数据异常或论文工厂质疑），请务必点开核查。",
        )

    # 4. Custom warning journal blacklist
    bl_names, bl_issns = _normalize_blacklist(blacklist)
    j_low = journal.lower()
    norm_issns = {x.replace("-", "").upper() for x in issns}
    matched_bl = ""
    if j_low and any(bn == j_low or (len(bn) >= 5 and bn in j_low) for bn in bl_names):
        matched_bl = journal
    elif norm_issns & bl_issns:
        matched_bl = ", ".join(sorted(norm_issns & bl_issns))
    if matched_bl:
        add_flag(
            "orange",
            "journal_blacklist",
            "自定义预警名单",
            f"期刊「{matched_bl}」命中你的预警期刊/黑名单，投稿前建议替换为更稳妥的同领域期刊文献。",
        )

    # 5. Tortured phrases (paper mill indicator)
    haystack = f"{title}\n{abstract}".lower()
    tp_hits = [f"“{tp}”（正常表述应为 {norm}）" for tp, norm in TORTURED_PHRASES if re.search(rf"\b{re.escape(tp)}\b", haystack)]
    if tp_hits:
        add_flag(
            "orange",
            "tortured_phrase",
            "论文工厂特征",
            "检测到疑似机器洗稿异常措辞（Tortured Phrases）：" + "、".join(tp_hits[:3]) + "。",
        )

    # 6. Bioinformatics reproducibility advisory (mild yellow)
    if verified and abstract and BIO_COMP_RE.search(haystack) and not OPEN_DATA_CODE_RE.search(haystack):
        add_flag(
            "yellow",
            "no_open_data_signal",
            "可复现性提示",
            "属于计算/生信类研究但摘要未提及公开数据或代码库编号（如 GEO/SRA/TCGA/GitHub/Zenodo），建议核查正文 Data & Code Availability。",
        )

    # Deduplicate same flag codes
    dedup_flags: list[dict[str, str]] = []
    seen_codes: set[str] = set()
    for f in flags:
        if f["code"] in seen_codes:
            continue
        seen_codes.add(f["code"])
        dedup_flags.append(f)

    pubpeer_q = doi or title or item.get("raw", "")
    doi_url = f"https://doi.org/{quote(doi)}" if doi else ""
    pubmed_url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else ""
    pubpeer_url = f"https://pubpeer.com/search?q={quote(pubpeer_q)}" if pubpeer_q else "https://pubpeer.com/"

    verdict_label = {
        "red": "🔴 硬雷 · 禁止引用",
        "orange": "🟠 高危 · 重点核查",
        "yellow": "🟡 注意 · 建议复核",
        "green": "🟢 通过 · 暂未发现雷点",
    }[level]

    return {
        "raw": item.get("raw", ""),
        "level": level,
        "verdict": verdict_label,
        "verified": verified,
        "title": title or item.get("title_hint") or item.get("raw", ""),
        "authors": authors,
        "journal": journal,
        "year": year,
        "doi": doi,
        "pmid": pmid,
        "cited_by": cited_by,
        "pubpeer_comments": pubpeer_comments,
        "flags": dedup_flags,
        "links": {
            "doi": doi_url,
            "pubmed": pubmed_url,
            "pubpeer": pubpeer_url,
        },
    }


async def _fetch_json(client: httpx.AsyncClient, url: str, params: dict | None = None, timeout: float = 10.0) -> dict | None:
    try:
        r = await client.get(url, params=params, timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            return data if isinstance(data, dict) else None
    except Exception:
        return None
    return None


async def _lookup_single(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    item: dict[str, Any],
    blacklist: list[str] | None,
) -> dict[str, Any]:
    async with sem:
        doi = _clean_doi(item.get("doi") or "")
        pmid = str(item.get("pmid") or "").strip()
        query = str(item.get("query") or item.get("title_hint") or item.get("raw") or "").strip()

        openalex: dict[str, Any] | None = None
        crossref: dict[str, Any] | None = None
        pubmed_summary: dict[str, Any] | None = None
        pubpeer_comments: int | None = None

        # Step 1: OpenAlex + Crossref in parallel
        oa_task = None
        cr_task = None
        if doi:
            oa_task = _fetch_json(client, f"https://api.openalex.org/works/https://doi.org/{quote(doi, safe='')}")
            cr_task = _fetch_json(client, f"https://api.crossref.org/works/{quote(doi, safe='')}")
        elif pmid:
            oa_task = _fetch_json(client, f"https://api.openalex.org/works/pmid:{quote(pmid, safe='')}")
        elif query:
            oa_task = _fetch_json(client, "https://api.openalex.org/works", params={"search": query[:200], "per-page": 1})
            cr_task = _fetch_json(client, "https://api.crossref.org/works", params={"query.bibliographic": query[:200], "rows": 1})

        oa_raw, cr_raw = await asyncio.gather(
            oa_task if oa_task else asyncio.sleep(0, result=None),
            cr_task if cr_task else asyncio.sleep(0, result=None),
        )

        if isinstance(oa_raw, dict):
            if oa_raw.get("id"):
                openalex = oa_raw
            elif oa_raw.get("results"):
                openalex = oa_raw["results"][0]

        if isinstance(cr_raw, dict):
            msg = cr_raw.get("message")
            if isinstance(msg, dict):
                if msg.get("DOI"):
                    crossref = msg
                elif msg.get("items"):
                    crossref = msg["items"][0]

        # Backfill DOI from OpenAlex -> Crossref if we started from PMID
        resolved_doi = doi or _clean_doi(str((openalex or {}).get("ids", {}).get("doi") or (crossref or {}).get("DOI") or ""))
        if resolved_doi and not crossref:
            cr_raw2 = await _fetch_json(client, f"https://api.crossref.org/works/{quote(resolved_doi, safe='')}")
            if isinstance(cr_raw2, dict) and isinstance(cr_raw2.get("message"), dict):
                crossref = cr_raw2["message"]

        # Backfill PMID from OpenAlex
        resolved_pmid = pmid
        if not resolved_pmid and openalex:
            m = re.search(r"(\d+)$", str((openalex.get("ids") or {}).get("pmid") or ""))
            if m:
                resolved_pmid = m.group(1)

        # Step 2: PubMed esummary (for official NLM retraction / EoC pubtype)
        if resolved_pmid:
            pm_raw = await _fetch_json(
                client,
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                params={"db": "pubmed", "id": resolved_pmid, "retmode": "json"},
                timeout=8.0,
            )
            if isinstance(pm_raw, dict):
                res_map = pm_raw.get("result") or {}
                if isinstance(res_map, dict) and isinstance(res_map.get(resolved_pmid), dict):
                    pubmed_summary = res_map[resolved_pmid]

        # Step 3: Best-effort PubPeer lightweight check (non-blocking, short timeout)
        if resolved_doi:
            try:
                pp = await client.post(
                    "https://pubpeer.com/v3/publications",
                    json={"dois": [resolved_doi]},
                    timeout=4.0,
                )
                if pp.status_code == 200:
                    pdata = pp.json()
                    feedbacks = pdata.get("feedbacks") if isinstance(pdata, dict) else None
                    if isinstance(feedbacks, list) and feedbacks:
                        pubpeer_comments = int(feedbacks[0].get("total_comments") or 0)
                    elif isinstance(feedbacks, list):
                        pubpeer_comments = 0
            except Exception:
                pubpeer_comments = None

        return evaluate_reference(
            item,
            openalex=openalex,
            crossref=crossref,
            pubmed_summary=pubmed_summary,
            pubpeer_comments=pubpeer_comments,
            blacklist=blacklist,
        )


def build_scan_report_markdown(results: list[dict[str, Any]], summary: dict[str, int]) -> str:
    lines = [
        "# 参考文献扫雷体检报告",
        "",
        f"- 共扫描：**{summary['total']}** 篇",
        f"- 🔴 硬雷（撤稿 / 关注声明 / 幻觉）：**{summary['red']}** 篇",
        f"- 🟠 高危（PubPeer 质疑 / 预警期刊 / 论文工厂特征）：**{summary['orange']}** 篇",
        f"- 🟡 注意（勘误 / 模糊匹配 / 可复现性提示）：**{summary['yellow']}** 篇",
        f"- 🟢 通过（暂未发现雷点）：**{summary['green']}** 篇",
        "",
        "---",
        "",
    ]
    for idx, r in enumerate(results, 1):
        lines.append(f"## {idx}. {r['verdict']} · {r['title']}")
        meta = [x for x in [r.get("journal"), r.get("year"), f"DOI: {r['doi']}" if r.get("doi") else "", f"PMID: {r['pmid']}" if r.get("pmid") else ""] if x]
        if meta:
            lines.append("- 元数据：" + " | ".join(meta))
        if r.get("flags"):
            lines.append("- 命中风险证据：")
            for f in r["flags"]:
                lines.append(f"  - [{f['source']}] {f['message']}")
        else:
            lines.append("- 核验结论：已通过 Crossref / OpenAlex / PubMed 核验，暂未发现撤稿或高危标记。")
        if r.get("links", {}).get("pubpeer"):
            lines.append(f"- PubPeer 核查：{r['links']['pubpeer']}")
        lines.append("")
    return "\n".join(lines)


async def scan_references(
    *,
    raw_text: str = "",
    items: list[dict[str, Any]] | None = None,
    blacklist: list[str] | None = None,
    contact_email: str = "bio-agent-workbench@local",
) -> dict[str, Any]:
    parsed: list[dict[str, Any]] = []
    if items:
        for it in items[:50]:
            doi = _clean_doi(str(it.get("doi") or ""))
            pmid = re.sub(r"\D+", "", str(it.get("pmid") or ""))
            title = str(it.get("title") or "").strip()
            abstract = str(it.get("abstract") or "").strip()
            if doi or pmid or title:
                parsed.append({
                    "raw": title or doi or f"PMID:{pmid}",
                    "doi": doi,
                    "pmid": pmid,
                    "title_hint": title,
                    "abstract": abstract,
                    "query": title or doi or pmid,
                })
    else:
        parsed = parse_references(raw_text, max_items=50)

    if not parsed:
        return {
            "ok": True,
            "summary": {"total": 0, "red": 0, "orange": 0, "yellow": 0, "green": 0},
            "results": [],
            "report_markdown": "",
        }

    headers = {
        "User-Agent": f"bio-agent-workbench/1.0 (mailto:{contact_email})",
        "Accept": "application/json",
    }
    sem = asyncio.Semaphore(4)
    async with httpx.AsyncClient(headers=headers, follow_redirects=True) as client:
        results = await asyncio.gather(*[_lookup_single(client, sem, item, blacklist) for item in parsed])

    order = {"red": 0, "orange": 1, "yellow": 2, "green": 3}
    results_sorted = sorted(results, key=lambda r: order.get(r["level"], 9))
    summary = {
        "total": len(results_sorted),
        "red": sum(1 for r in results_sorted if r["level"] == "red"),
        "orange": sum(1 for r in results_sorted if r["level"] == "orange"),
        "yellow": sum(1 for r in results_sorted if r["level"] == "yellow"),
        "green": sum(1 for r in results_sorted if r["level"] == "green"),
    }
    return {
        "ok": True,
        "summary": summary,
        "results": results_sorted,
        "report_markdown": build_scan_report_markdown(results_sorted, summary),
    }
