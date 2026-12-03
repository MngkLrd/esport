from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "VRS_Top100_Logos_2026-09-07"
LOGOS = OUT / "logos"
ZIP_PATH = ROOT / "VRS_Top100_Logos_2026-09-07.zip"
RANKING_URL = "https://www.hltv.org/valve-ranking/teams/2026/september/7"
VRS_FILE = ROOT / "src" / "vrs.ts"
RETRIEVED_AT = datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm(value: str) -> str:
    value = re.sub(r"^image:\s*", "", value.strip(), flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]", "", value.casefold())


@dataclass
class LogoCandidate:
    team: str
    url: str
    width_hint: int


class RankingImageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.images: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "img":
            return
        values = {key.lower(): (value or "") for key, value in attrs}
        alt = html.unescape(values.get("alt", "") or values.get("title", "")).strip()
        src = html.unescape(
            values.get("src", "")
            or values.get("data-src", "")
            or values.get("data-original", "")
        ).strip()
        srcset = html.unescape(
            values.get("srcset", "")
            or values.get("data-srcset", "")
        ).strip()
        if alt and ("teamlogo" in src or "teamlogo" in srcset):
            self.images.append((alt, src, srcset))


def load_top100() -> list[dict[str, object]]:
    text = VRS_FILE.read_text(encoding="utf-8")
    rows = re.findall(
        r'\{\s*rank:\s*(\d+),\s*points:\s*(\d+),\s*name:\s*"([^"]+)"',
        text,
    )
    top = [
        {"rank": int(rank), "points": int(points), "team": name}
        for rank, points, name in rows[:100]
    ]
    if len(top) != 100 or [row["rank"] for row in top] != list(range(1, 101)):
        raise RuntimeError(f"Expected ranks 1..100 in src/vrs.ts, found {len(top)} rows")
    return top


def parse_srcset(srcset: str, src: str) -> list[tuple[int, str]]:
    candidates: list[tuple[int, str]] = []
    if src:
        width = 0
        match = re.search(r"(?:^|[?&])w=(\d+)", src)
        if match:
            width = int(match.group(1))
        candidates.append((width, src))
    for item in srcset.split(","):
        parts = item.strip().split()
        if not parts:
            continue
        url = parts[0]
        descriptor = parts[1] if len(parts) > 1 else ""
        width = 0
        match = re.search(r"(\d+)w$", descriptor)
        if match:
            width = int(match.group(1))
        else:
            match = re.search(r"(\d+(?:\.\d+)?)x$", descriptor)
            if match:
                width = int(float(match.group(1)) * 100)
        width_match = re.search(r"(?:^|[?&])w=(\d+)", url)
        if width_match:
            width = max(width, int(width_match.group(1)))
        candidates.append((width, url))
    return candidates


def choose_logo_images(page: str, teams: list[dict[str, object]]) -> dict[str, LogoCandidate]:
    parser = RankingImageParser()
    parser.feed(page)
    wanted = {norm(str(row["team"])): str(row["team"]) for row in teams}
    found: dict[str, LogoCandidate] = {}
    for alt, src, srcset in parser.images:
        key = norm(alt)
        if key not in wanted:
            continue
        options = parse_srcset(srcset, src)
        if not options:
            continue
        width, url = max(options, key=lambda item: item[0])
        absolute = urljoin(RANKING_URL, url)
        if urlparse(absolute).netloc not in {"img-cdn.hltv.org", "img-cdn.hltv.org."}:
            continue
        current = found.get(key)
        if current is None or width > current.width_hint:
            found[key] = LogoCandidate(wanted[key], absolute, width)
    return found


def save_as_png(data: bytes, dest: Path) -> tuple[int, int, str]:
    if b"<svg" in data[:2000].lower():
        import cairosvg
        png = cairosvg.svg2png(bytestring=data, output_width=1024)
        image = Image.open(io.BytesIO(png)).convert("RGBA")
        source_format = "SVG"
    else:
        image = Image.open(io.BytesIO(data))
        source_format = image.format or "UNKNOWN"
        image.load()
        if image.mode not in ("RGBA", "RGB"):
            image = image.convert("RGBA")
    source_width, source_height = image.size
    if max(image.size) < 512:
        scale = 512 / max(image.size)
        target = (
            max(1, round(image.width * scale)),
            max(1, round(image.height * scale)),
        )
        image = image.resize(target, Image.Resampling.LANCZOS)
    image.save(dest, format="PNG", optimize=True)
    return source_width, source_height, source_format


def main() -> None:
    LOGOS.mkdir(parents=True, exist_ok=True)
    teams = load_top100()
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    })
    page_response = session.get(RANKING_URL, timeout=45)
    page_response.raise_for_status()
    candidates = choose_logo_images(page_response.text, teams)
    print(f"HLTV image candidates matched: {len(candidates)}/100", flush=True)

    manifest: list[list[object]] = []
    missing: list[list[object]] = []
    for row in teams:
        rank = int(row["rank"])
        team = str(row["team"])
        candidate = candidates.get(norm(team))
        if candidate is None:
            missing.append([
                rank, team,
                "No matching teamlogo image in the official HLTV VRS snapshot page",
            ])
            print(f"[{rank:03}] MISSING {team}", flush=True)
            continue

        safe = re.sub(r'[\\/:*?"<>|]', "_", team)
        dest = LOGOS / f"{safe}.png"
        try:
            response = session.get(
                candidate.url,
                headers={"Referer": RANKING_URL},
                timeout=45,
            )
            response.raise_for_status()
            width, height, source_format = save_as_png(response.content, dest)
            manifest.append([
                rank, team, dest.name, int(row["points"]), source_format,
                width, height, candidate.width_hint, candidate.url, RETRIEVED_AT,
            ])
            print(
                f"[{rank:03}] OK {team} "
                f"({source_format} {width}x{height}; srcset hint {candidate.width_hint})",
                flush=True,
            )
        except Exception as exc:
            missing.append([
                rank, team,
                f"Download/conversion failed: {type(exc).__name__}: {exc}",
            ])
            if dest.exists():
                dest.unlink()
            print(f"[{rank:03}] FAILED {team}: {exc}", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "sources.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow([
            "vrs_rank", "team", "filename", "vrs_points", "source_format",
            "source_width", "source_height", "srcset_width_hint",
            "source_url", "retrieved_at_utc",
        ])
        writer.writerows(manifest)
    with (OUT / "missing.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["vrs_rank", "team", "reason"])
        writer.writerows(missing)

    readme = (
        "VRS Top 100 team logos\n"
        "Ranking snapshot: Valve Global Ranking, 2026-09-07 "
        "(the same snapshot used by src/vrs.ts).\n"
        "Logo source: current team-logo images displayed on the official HLTV snapshot page.\n"
        f"Retrieved at: {RETRIEVED_AT}\n"
        "All saved images are PNG. SVG sources were rasterized; raster sources below "
        "512px were enlarged for consistent handling.\n"
        "sources.csv records source URL and original pixel dimensions. "
        "missing.csv records entries without a verified image.\n"
        "Team logos are trademarks of their respective owners. "
        "This archive is for reference/integration work, not a claim of affiliation.\n"
    )
    (OUT / "README.txt").write_text(readme, encoding="utf-8")
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in OUT.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(ROOT))

    print(
        f"RESULT: {len(manifest)} logos downloaded; {len(missing)} missing; "
        f"archive={ZIP_PATH.name}",
        flush=True,
    )
    if not manifest:
        raise RuntimeError("No team logos were downloaded")
    if len(manifest) + len(missing) != 100:
        raise RuntimeError("Manifest accounting does not add up to 100 teams")


if __name__ == "__main__":
    main()
