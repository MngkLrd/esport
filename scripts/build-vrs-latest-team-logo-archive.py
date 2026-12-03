from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "VRS_Top100_Logos_2026-11-02"
LOGOS = OUT / "logos"
ZIP_PATH = ROOT / "VRS_Top100_Logos_2026-11-02.zip"
VRS_URL = "https://raw.githubusercontent.com/ValveSoftware/counter-strike_regional_standings/main/live/2026/standings_global_2026_11_02.md"
FALLBACKS_FILE = ROOT / "scripts" / "vrs-hltv-logo-fallbacks-2026-11-02.json"
CURATED_REPO = "Aut-sep/Astrbot-plugin-CS2-match-push"
CURATED_RAW = f"https://raw.githubusercontent.com/{CURATED_REPO}/main"
RETRIEVED_AT = datetime.now(timezone.utc).isoformat(timespec="seconds")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def read_top100(session: requests.Session) -> list[dict[str, object]]:
    response = session.get(VRS_URL, timeout=45)
    response.raise_for_status()
    rows = re.findall(
        r'^\\|\\s*(\\d+)\\s*\\|\\s*(\\d+)\\s*\\|\\s*([^|]+?)\\s*\\|',
        response.text,
        flags=re.MULTILINE,
    )
    top = [
        {"rank": int(rank), "points": int(points), "team": name.strip()}
        for rank, points, name in rows
        if int(rank) <= 100
    ]
    top.sort(key=lambda row: int(row["rank"]))
    if len(top) != 100 or [row["rank"] for row in top] != list(range(1, 101)):
        raise RuntimeError(f"Expected Valve VRS ranks 1..100 in {VRS_URL}; found {len(top)}")
    return top


def build_alias_index(catalog: dict) -> dict[str, str]:
    result: dict[str, str] = {}
    for canonical, entry in catalog.items():
        if not isinstance(entry, dict):
            continue
        for alias in [canonical, entry.get("name", ""), *entry.get("aliases", [])]:
            key = norm(alias)
            if key:
                result[key] = canonical
    return result


def get_json(session: requests.Session, url: str) -> dict:
    response = session.get(url, timeout=45)
    response.raise_for_status()
    return response.json()


def download_bytes(session: requests.Session, url: str, referer: str | None = None) -> bytes:
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer
    response = session.get(url, headers=headers, timeout=45)
    response.raise_for_status()
    if len(response.content) < 80:
        raise ValueError(f"Image response too small ({len(response.content)} bytes)")
    return response.content


def to_png(data: bytes, destination: Path) -> tuple[str, int, int]:
    if b"<svg" in data[:3000].lower():
        import cairosvg
        rendered = cairosvg.svg2png(bytestring=data, output_width=1024)
        image = Image.open(io.BytesIO(rendered)).convert("RGBA")
        source_format = "SVG"
    else:
        image = Image.open(io.BytesIO(data))
        source_format = image.format or "UNKNOWN"
        image.load()
        image = image.convert("RGBA")
    width, height = image.size
    image.save(destination, format="PNG", optimize=True)
    return source_format, width, height


def main() -> None:
    LOGOS.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json,text/html,image/avif,image/webp,image/png,image/svg+xml,*/*;q=0.8",
    })

    official = get_json(session, f"{CURATED_RAW}/team_logos.json")
    search = get_json(session, f"{CURATED_RAW}/team_search.json").get("teams", {})
    official_aliases = build_alias_index(official)
    search_aliases = build_alias_index(search)
    hltv_fallbacks = json.loads(FALLBACKS_FILE.read_text(encoding="utf-8"))
    teams = read_top100(session)

    manifest: list[list[object]] = []
    missing: list[list[object]] = []
    low_resolution: list[list[object]] = []
    source_counts = {"official_verified": 0, "pandascore_fallback": 0, "hltv_profile": 0}

    for row in teams:
        rank = int(row["rank"])
        team = str(row["team"])
        key = norm(team)
        source_kind = ""
        source_url = ""
        source_page = ""
        checked_at = ""
        referer = None

        official_name = official_aliases.get(key)
        search_name = search_aliases.get(key)

        if official_name:
            entry = official[official_name]
            filename = str(entry.get("file", "")).strip()
            if filename:
                source_url = f"{CURATED_RAW}/pages/management/logos/{quote(filename)}"
                source_page = str(entry.get("source_url", ""))
                checked_at = str(entry.get("checked_at", ""))
                source_kind = "official_verified"
        if not source_url and search_name:
            entry = search[search_name]
            image_url = str(entry.get("image_url") or "").strip()
            if image_url:
                source_url = image_url
                sources = entry.get("sources") or []
                source_page = str(sources[0].get("url", "")) if sources and isinstance(sources[0], dict) else ""
                checked_at = str(entry.get("identity_checked_at", ""))
                source_kind = "pandascore_fallback"
        if not source_url and team in hltv_fallbacks:
            source_url = str(hltv_fallbacks[team])
            source_page = "https://www.hltv.org/valve-ranking/teams/2026/november/2"
            checked_at = RETRIEVED_AT
            source_kind = "hltv_profile"
            referer = source_page

        if not source_url:
            missing.append([rank, team, "No verified logo in the official catalog, PandaScore index, or HLTV profile"])
            print(f"[{rank:03}] MISSING {team}", flush=True)
            continue

        safe_name = re.sub(r'[\\/:*?"<>|]', "_", team)
        destination = LOGOS / f"{safe_name}.png"
        try:
            data = download_bytes(session, source_url, referer)
            source_format, width, height = to_png(data, destination)
            source_counts[source_kind] += 1
            manifest.append([
                rank, team, int(row["points"]), destination.name, source_kind,
                source_format, width, height, source_url, source_page,
                checked_at, RETRIEVED_AT,
            ])
            if source_format != "SVG" and max(width, height) <= 128:
                low_resolution.append([rank, team, width, height, source_kind, source_url])
            print(f"[{rank:03}] OK {team} | {source_kind} | {source_format} {width}x{height}", flush=True)
        except Exception as exc:
            if destination.exists():
                destination.unlink()
            missing.append([rank, team, f"{source_kind} download/conversion failed: {type(exc).__name__}: {exc}"])
            print(f"[{rank:03}] FAILED {team}: {exc}", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "sources.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow([
            "vrs_rank", "team", "vrs_points", "filename", "source_kind",
            "source_format", "source_width", "source_height", "source_url",
            "source_page", "source_checked_at", "downloaded_at_utc",
        ])
        writer.writerows(manifest)
    with (OUT / "missing.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["vrs_rank", "team", "reason"])
        writer.writerows(missing)
    with (OUT / "low_resolution.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["vrs_rank", "team", "source_width", "source_height", "source_kind", "source_url"])
        writer.writerows(low_resolution)

    readme = (
        "VRS Top 100 team logos\n"
        "Ranking snapshot: 2026-11-02, the latest published official Valve Global Ranking snapshot available as of 2026-12-03. The app's src/vrs.ts still contains the older 2026-09-07 snapshot; this archive does not modify app ranking data.\n"
        f"Downloaded at: {RETRIEVED_AT}\n\n"
        "Source priority:\n"
        "1. Official/authorized team marks from the curated catalog checked on 2026-10-13.\n"
        "2. PandaScore team images from the same identity-checked catalog where no official local mark was included.\n"
        "3. Current HLTV team-profile marks for remaining teams.\n\n"
        "All output files are PNG. SVG sources were rasterized to 1024px wide PNG; raster images were kept at their native dimensions.\n"
        "low_resolution.csv identifies small source images. They were not artificially enlarged.\n"
        "missing.csv lists teams for which no verified image was available; no placeholder or invented mark was substituted.\n"
        "sources.csv records source URL, source page, source category, original dimensions and check/download dates.\n"
        "Team marks are trademarks of their respective owners. This archive is for reference and team identification only.\n"
    )
    (OUT / "README.txt").write_text(readme, encoding="utf-8")

    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in OUT.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(ROOT))

    print(
        f"RESULT: {len(manifest)}/100 logos; missing={len(missing)}; "
        f"low_res={len(low_resolution)}; sources={source_counts}; zip={ZIP_PATH.name}",
        flush=True,
    )
    if len(manifest) + len(missing) != 100 or not manifest:
        raise RuntimeError("The final manifest does not account for all 100 VRS teams")


if __name__ == "__main__":
    main()
