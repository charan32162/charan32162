#!/usr/bin/env python3
"""Generate the profile README and self-contained SVG cards from GitHub API data."""

from __future__ import annotations

import argparse
import html
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps


ROOT = Path(__file__).resolve().parents[1]
API = "https://api.github.com"
USER_AGENT = "charan32162-profile-generator"
AVATAR_VECTOR_SIZE = 512
AVATAR_VECTOR_COLORS = 128
THEME = {
    "bg": "#0D1117",
    "panel": "#111923",
    "panel2": "#151E2B",
    "line": "#263445",
    "muted": "#9BAEC2",
    "text": "#E6EDF3",
    "blue": "#4EA1FF",
    "cyan": "#55E6E0",
    "green": "#63D9A5",
}
TECH_MARKS = {
    "Python": "PY",
    "Java": "J",
    "SQL": "DB",
    "TypeScript": "TS",
    "FastAPI": "API",
    "REST APIs": "HTTP",
    "Pydantic": "V",
    "SQLAlchemy": "ORM",
    "RAG": "RAG",
    "LLM applications": "LLM",
    "AI agents": "AI",
    "LangGraph": "LG",
    "Embeddings": "EM",
    "PostgreSQL": "PG",
    "MySQL": "MY",
    "SQLite": "SQ",
    "Redis": "R",
    "React": "RE",
    "Vite": "V",
    "Tailwind CSS": "TW",
    "Docker": "DK",
    "Git": "G",
    "GitHub Actions": "CI",
    "Linux": "LX",
    "AWS": "AWS",
}


def escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def request_json(url: str, token: str, *, payload: dict[str, Any] | None = None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": USER_AGENT,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"GitHub API request failed ({error.code}) for {url}: {detail}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"GitHub API request failed for {url}: {error.reason}") from error


def request_bytes(url: str, token: str = "") -> tuple[bytes, str]:
    headers = {"Accept": "image/*", "User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read(3 * 1024 * 1024 + 1)
            if len(data) > 3 * 1024 * 1024:
                raise RuntimeError("The profile image exceeded the 3 MiB safety limit.")
            content_type = response.headers.get_content_type()
            if not content_type.startswith("image/"):
                raise RuntimeError(f"GitHub returned an unexpected profile image type: {content_type}")
            return data, content_type
    except (urllib.error.HTTPError, urllib.error.URLError) as error:
        raise RuntimeError(f"Could not retrieve the public GitHub profile image: {error}") from error


def fetch_user_data(username: str, token: str, today: date) -> dict[str, Any]:
    user = request_json(f"{API}/users/{urllib.parse.quote(username)}", token)
    repositories: list[dict[str, Any]] = []
    page = 1
    while True:
        query = urllib.parse.urlencode(
            {"type": "owner", "sort": "updated", "per_page": 100, "page": page}
        )
        batch = request_json(
            f"{API}/users/{urllib.parse.quote(username)}/repos?{query}", token
        )
        repositories.extend(repository for repository in batch if not repository.get("private"))
        if len(batch) < 100:
            break
        page += 1

    owned_public = [repo for repo in repositories if repo.get("owner", {}).get("login", "").lower() == username.lower()]
    authored_public = [repo for repo in owned_public if not repo.get("fork")]
    language_totals: defaultdict[str, int] = defaultdict(int)
    for repo in authored_public:
        languages = request_json(repo["languages_url"], token)
        for language, size in languages.items():
            language_totals[language] += int(size)

    window_start = today - timedelta(days=364)
    contribution_data = fetch_contributions(username, token, window_start, today)
    events = request_json(
        f"{API}/users/{urllib.parse.quote(username)}/events/public?per_page=100", token
    )
    activity = summarize_activity(events, today - timedelta(days=13))

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "today": today.isoformat(),
        "window_start": window_start.isoformat(),
        "public_repository_count": len(owned_public),
        "followers": int(user.get("followers", 0)),
        "total_stars": sum(int(repo.get("stargazers_count", 0)) for repo in owned_public),
        "languages": dict(language_totals),
        "contributions": contribution_data,
        "activity": activity,
    }


def summarize_activity(events: list[dict[str, Any]], cutoff: date) -> list[dict[str, Any]]:
    summaries: dict[tuple[str, str, str], dict[str, Any]] = {}
    for event in events:
        created_at = datetime.fromisoformat(event["created_at"].replace("Z", "+00:00"))
        if created_at.date() < cutoff:
            continue
        event_type = event.get("type", "Activity")
        repository = event.get("repo", {}).get("name", "")
        event_date = created_at.date().isoformat()
        key = (event_type, repository, event_date)
        if key not in summaries:
            if len(summaries) >= 6:
                break
            summaries[key] = {
                "type": event_type,
                "repo": repository,
                "url": f"https://github.com/{repository}" if repository else "https://github.com/",
                "date": event_date,
                "count": 0,
            }
        summaries[key]["count"] += 1
    return list(summaries.values())


def fetch_contributions(
    username: str, token: str, start: date, end: date
) -> dict[str, Any]:
    if not token:
        raise RuntimeError(
            "GitHub GraphQL contributions require authentication. Set GH_TOKEN or GITHUB_TOKEN."
        )
    query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays { date contributionCount }
            }
          }
        }
      }
    }
    """
    variables = {
        "login": username,
        "from": datetime.combine(start, time.min, tzinfo=timezone.utc).isoformat(),
        "to": datetime.combine(end, time.max, tzinfo=timezone.utc).isoformat(),
    }
    result = request_json(
        f"{API}/graphql", token, payload={"query": query, "variables": variables}
    )
    if result.get("errors"):
        raise RuntimeError(f"GitHub GraphQL contributions query failed: {result['errors']}")
    try:
        calendar = result["data"]["user"]["contributionsCollection"]["contributionCalendar"]
        days = [
            {
                "date": day["date"],
                "count": int(day["contributionCount"]),
            }
            for week in calendar["weeks"]
            for day in week["contributionDays"]
        ]
    except (KeyError, TypeError) as error:
        raise RuntimeError("GitHub GraphQL returned no contribution calendar for this user.") from error
    current, longest = calculate_streaks(days, end)
    return {
        "total": int(calendar["totalContributions"]),
        "days": days,
        "current_streak": current,
        "longest_streak": longest,
    }


def calculate_streaks(days: list[dict[str, Any]], today: date) -> tuple[int, int]:
    active = {
        date.fromisoformat(item["date"])
        for item in days
        if int(item["count"]) > 0
    }
    longest = 0
    run = 0
    previous: date | None = None
    for contribution_day in sorted(active):
        run = run + 1 if previous == contribution_day - timedelta(days=1) else 1
        longest = max(longest, run)
        previous = contribution_day

    cursor = today if today in active else today - timedelta(days=1)
    current = 0
    while cursor in active:
        current += 1
        cursor -= timedelta(days=1)
    return current, longest


def load_config(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read profile configuration at {path}: {error}") from error


def svg_document(width: int, height: int, title: str, description: str, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" role="img" aria-labelledby="title desc" width="{width}" height="{height}" viewBox="0 0 {width} {height}" preserveAspectRatio="xMidYMid meet">
  <title id="title">{escape(title)}</title>
  <desc id="desc">{escape(description)}</desc>
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop stop-color="{THEME['bg']}"/><stop offset="1" stop-color="#101D2D"/></linearGradient>
    <linearGradient id="accent" x1="0" y1="0" x2="1" y2="0"><stop stop-color="{THEME['blue']}"/><stop offset="1" stop-color="{THEME['cyan']}"/></linearGradient>
    <linearGradient id="glow" x1="0" y1="1" x2="1" y2="0"><stop stop-color="{THEME['blue']}" stop-opacity=".02"/><stop offset="1" stop-color="{THEME['cyan']}" stop-opacity=".17"/></linearGradient>
    <pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#8ab7df" stroke-opacity=".055" stroke-width="1"/></pattern>
    <style>
      text {{ font-family: Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }}
      .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
      .muted {{ fill: {THEME['muted']}; }}
      .small {{ font-size: 13px; }}
      .label {{ font-size: 12px; font-weight: 700; letter-spacing: 1.6px; }}
      .pulse {{ transform-box: fill-box; transform-origin: center; animation: pulse 2.8s ease-in-out infinite; }}
      .reveal {{ animation: reveal .6s ease both; }}
      @keyframes pulse {{ 0%,100% {{ opacity: .35; transform: scale(.85); }} 50% {{ opacity: 1; transform: scale(1.13); }} }}
      @keyframes reveal {{ from {{ opacity: .15; }} to {{ opacity: 1; }} }}
      @media (prefers-reduced-motion: reduce) {{ .pulse, .reveal {{ animation: none !important; }} }}
    </style>
    <filter id="soft-glow" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="8" result="blur"/><feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  </defs>
  {body}
</svg>
"""


def panel(x: int, y: int, width: int, height: int, radius: int = 18) -> str:
    return (
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" '
        f'fill="{THEME["panel"]}" stroke="{THEME["line"]}"/>'
    )


def text(x: int, y: int, value: str, size: int = 16, fill: str | None = None, weight: int = 400, extra: str = "") -> str:
    color = fill or THEME["text"]
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" {extra}>{escape(value)}</text>'


def badge(x: int, y: int, label: str, accent: str = THEME["cyan"]) -> str:
    width = max(72, 16 + len(label) * 7)
    return (
        f'<g><rect x="{x}" y="{y - 19}" width="{width}" height="28" rx="14" '
        f'fill="{accent}" fill-opacity=".09" stroke="{accent}" stroke-opacity=".45"/>'
        f'{text(x + 12, y, label, 12, accent, 650)}</g>'
    )


def wrap_svg_text(
    x: int,
    y: int,
    value: str,
    max_chars: int,
    size: int,
    fill: str,
    weight: int = 450,
    line_height: int = 16,
) -> str:
    lines: list[str] = []
    current = ""
    for word in value.split():
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    spans = "".join(
        f'<tspan x="{x}" dy="{0 if index == 0 else line_height}">{escape(line)}</tspan>'
        for index, line in enumerate(lines)
    )
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}">{spans}</text>'


def vectorize_avatar(avatar_bytes: bytes) -> str:
    size = AVATAR_VECTOR_SIZE
    try:
        with Image.open(io.BytesIO(avatar_bytes)) as source:
            image = ImageOps.fit(
                source.convert("RGB"),
                (size, size),
                method=Image.Resampling.LANCZOS,
            )
            quantized = image.quantize(
                colors=AVATAR_VECTOR_COLORS,
                method=Image.Quantize.MEDIANCUT,
            )
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Could not convert the GitHub profile image to SVG: {error}") from error

    palette = quantized.getpalette()
    pixels = quantized.tobytes()
    paths: defaultdict[int, list[str]] = defaultdict(list)
    color_counts: defaultdict[int, int] = defaultdict(int)
    active_rectangles: dict[tuple[int, int, int], int] = {}
    for y in range(size):
        row_runs: set[tuple[int, int, int]] = set()
        x = 0
        while x < size:
            color = pixels[y * size + x]
            end = x + 1
            while end < size and pixels[y * size + end] == color:
                end += 1
            row_runs.add((color, x, end - x))
            color_counts[color] += end - x
            x = end

        for rectangle in sorted(active_rectangles.keys() - row_runs):
            color, x, width = rectangle
            start_y = active_rectangles.pop(rectangle)
            height = y - start_y
            paths[color].append(f"M{x} {start_y}h{width}v{height}h-{width}z")
        for rectangle in sorted(row_runs):
            active_rectangles.setdefault(rectangle, y)

    for (color, x, width), start_y in sorted(active_rectangles.items()):
        height = size - start_y
        paths[color].append(f"M{x} {start_y}h{width}v{height}h-{width}z")

    fills = []
    for color in sorted(paths, key=lambda value: color_counts[value], reverse=True):
        red, green, blue = palette[color * 3 : color * 3 + 3]
        fill = f"#{red:02x}{green:02x}{blue:02x}"
        path_data = "".join(paths[color])
        fills.append(f'<path fill="{fill}" d="{path_data}"/>')
    scale = 196 / size
    return (
        f'<g id="avatar-vector" data-resolution="{size}" data-colors="{AVATAR_VECTOR_COLORS}" '
        f'transform="translate(865 79) scale({scale:g})" '
        'clip-path="url(#avatar-clip)">'
        f'{"".join(fills)}</g>'
    )


def load_saved_avatar(path: Path) -> str:
    """Read the pinned vector portrait without re-fetching the account avatar."""
    document = path.read_text(encoding="utf-8")
    root = ET.fromstring(document)
    vector = root.find(".//*[@id='avatar-vector']")
    if vector is None or vector.get("data-resolution") != str(AVATAR_VECTOR_SIZE):
        raise RuntimeError(f"Missing or incompatible saved banner portrait: {path}")
    match = re.search(r'<g id="avatar-vector"[^>]*>.*?</g>', document, re.DOTALL)
    if match is None:
        raise RuntimeError(f"Could not extract saved banner portrait: {path}")
    return match.group(0)


def make_banner(profile: dict[str, Any], avatar_bytes: bytes | None = None, *, saved_avatar: str | None = None) -> str:
    name = escape(profile["name"])
    if saved_avatar is not None:
        avatar_markup = saved_avatar
    elif avatar_bytes is not None:
        avatar_markup = vectorize_avatar(avatar_bytes)
    else:
        raise ValueError("Banner requires an avatar")
    body = f"""<rect width="1200" height="360" rx="24" fill="url(#bg)"/>
  <rect width="1200" height="360" rx="24" fill="url(#grid)"/>
  <path d="M0 302H500L558 244H735" fill="none" stroke="{THEME['blue']}" stroke-opacity=".35"/>
  <path d="M620 0V70L700 150H848" fill="none" stroke="{THEME['cyan']}" stroke-opacity=".2"/>
  <path d="M0 94H265L308 137H425" fill="none" stroke="{THEME['cyan']}" stroke-opacity=".24"/>
  <ellipse cx="962" cy="177" rx="180" ry="152" fill="url(#glow)"/>
  <g fill="none" stroke="{THEME['cyan']}" stroke-opacity=".24">
    <path d="M740 74L812 112L768 177L843 226L806 281"/>
    <path d="M1120 62L1040 112L1091 176L1022 229L1066 295"/>
    <path d="M812 112L1040 112M768 177L1091 176M843 226L1022 229"/>
  </g>
  <g fill="{THEME['cyan']}" filter="url(#soft-glow)">
    <circle class="pulse" cx="812" cy="112" r="3"/><circle class="pulse" cx="768" cy="177" r="3"/>
    <circle class="pulse" cx="843" cy="226" r="3"/><circle class="pulse" cx="1040" cy="112" r="3"/>
    <circle class="pulse" cx="1091" cy="176" r="3"/><circle class="pulse" cx="1022" cy="229" r="3"/>
  </g>
  <rect x="54" y="46" width="7" height="243" rx="4" fill="url(#accent)"/>
  {text(84, 78, "COMPUTER SCIENCE / GRADUATE 2026", 11, THEME["cyan"], 700, 'class="mono" letter-spacing="1.5"')}
  {text(82, 150, profile["name"], 43, THEME["text"], 750)}
  {wrap_svg_text(84, 192, profile["tagline"], 74, 16, THEME["muted"], 450, 19)}
  {text(84, 239, profile["headline"], 13, THEME["blue"], 600)}
  {badge(84, 274, profile["availability"], THEME["green"])}
  {text(84, 327, profile["location"], 14, THEME["muted"], 500)}
  <circle cx="963" cy="177" r="114" fill="{THEME['bg']}" stroke="{THEME['blue']}" stroke-width="2"/>
  <circle cx="963" cy="177" r="105" fill="none" stroke="{THEME['cyan']}" stroke-opacity=".65" stroke-width="1"/>
  <clipPath id="avatar-clip">
    <circle cx="{AVATAR_VECTOR_SIZE / 2:g}" cy="{AVATAR_VECTOR_SIZE / 2:g}" r="{AVATAR_VECTOR_SIZE / 2:g}"/>
  </clipPath>
  {avatar_markup}
  <circle class="pulse" cx="1075" cy="96" r="6" fill="{THEME['cyan']}"/>
  <circle class="pulse" cx="850" cy="255" r="4" fill="{THEME['blue']}"/>
  {text(963, 324, "CS GRADUATE  /  SOFTWARE  /  IT", 11, THEME["muted"], 600, 'text-anchor="middle" class="mono" letter-spacing="1.2"')}
  <rect x="1181" y="26" width="2" height="34" rx="1" fill="{THEME['cyan']}"/>"""
    return svg_document(1200, 360, f"{name} — {profile['headline']}", profile["headline"], body)


def make_about(profile: dict[str, Any]) -> str:
    education = profile["education"]
    body = [
        f'<rect width="1100" height="392" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>',
        f'<rect width="1100" height="392" rx="20" fill="url(#grid)"/>',
        text(34, 38, "ABOUT / COMPUTER SCIENCE 2026", 12, THEME["cyan"], 700, 'class="mono" letter-spacing="1.5"'),
        text(34, 76, "A versatile foundation for entry-level IT work.", 22, THEME["text"], 680),
        text(34, 109, "ABOUT ME", 11, THEME["blue"], 700, 'class="mono" letter-spacing="1.3"'),
        wrap_svg_text(34, 137, profile["about"], 92, 13, THEME["muted"], 450, 19),
        text(34, 228, "EDUCATION", 11, THEME["blue"], 700, 'class="mono" letter-spacing="1.3"'),
        wrap_svg_text(
            34,
            253,
            f'{education["degree"]} · {education["institution"]} · {education["years"]}',
            88,
            13,
            THEME["text"],
            550,
            17,
        ),
        badge(34, 287, f'CGPA {education["cgpa"]}', THEME["cyan"]),
        text(34, 324, "AVAILABILITY", 11, THEME["blue"], 700, 'class="mono" letter-spacing="1.3"'),
        wrap_svg_text(34, 349, profile["availability"], 88, 12, THEME["green"], 550, 17),
        '<path d="M710 94V360" stroke="' + THEME["line"] + '"/>',
        text(742, 109, "CAREER INTERESTS", 11, THEME["cyan"], 700, 'class="mono" letter-spacing="1.3"'),
    ]
    for index, interest in enumerate(profile["career_interests"]):
        y = 143 + index * 29
        body.append(f'<circle cx="748" cy="{y - 4}" r="3" fill="{THEME["cyan"]}"/>')
        body.append(text(762, y, interest, 13, THEME["text"], 500))
    return svg_document(
        1100,
        392,
        "About Pasupuleti Charanraj",
        profile["about"],
        "".join(body),
    )


def make_tech_stack(profile: dict[str, Any]) -> str:
    body = [
        text(32, 38, "TOOLKIT / 02", 12, THEME["cyan"], 700, 'class="mono" letter-spacing="1.7"'),
        text(32, 75, "The tools behind the systems.", 23, THEME["text"], 680),
    ]
    y = 116
    for group, items in profile["technology_groups"].items():
        body.append(text(34, y + 3, group.upper(), 11, THEME["muted"], 700, 'class="mono" letter-spacing="1.2"'))
        x = 245
        last_line_y = y
        for index, item in enumerate(items):
            tile_width = max(80, 37 + len(item) * 6.5)
            if x + tile_width > 1070:
                x = 245
                last_line_y += 40
            mark = TECH_MARKS.get(item, item[:2].upper())
            icon_color = THEME["blue"] if index % 2 == 0 else THEME["cyan"]
            mark_icon = text(x + 16, last_line_y, mark, 7, THEME["bg"], 800, 'text-anchor="middle"')
            body.append(
                f'<g><rect x="{x}" y="{last_line_y - 20}" width="{tile_width}" height="32" rx="8" '
                f'fill="{THEME["panel2"]}" stroke="{THEME["line"]}"/>'
                f'<rect x="{x + 7}" y="{last_line_y - 13}" width="18" height="18" rx="5" fill="{icon_color}" fill-opacity=".9"/>'
                f'{mark_icon}'
                f'{text(x + 32, last_line_y + 1, item, 12, THEME["text"], 550)}</g>'
            )
            x += tile_width + 9
        y = max(y + 59, last_line_y + 56)
    height = y + 20
    body.insert(0, f'<rect width="1100" height="{height}" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>')
    body.insert(1, f'<rect width="1100" height="{height}" rx="20" fill="url(#grid)"/>')
    return svg_document(1100, height, "Technology toolkit", "Grouped programming languages, backend and AI tools, databases, frontend and infrastructure.", "".join(body))


def make_stats(stats: dict[str, Any], username: str) -> str:
    metrics = [
        ("PUBLIC REPOSITORIES", str(stats["public_repository_count"]), "owned repositories"),
        ("FOLLOWERS", str(stats["followers"]), "GitHub profile"),
        ("STARS", str(stats["total_stars"]), "across owned public repos"),
        ("CONTRIBUTIONS", str(stats["contributions"]["total"]), "trailing 365 days"),
        ("CURRENT STREAK", f'{stats["contributions"]["current_streak"]} days', "consecutive contribution days"),
        ("LONGEST STREAK", f'{stats["contributions"]["longest_streak"]} days', "within trailing 365 days"),
    ]
    body = [f'<rect width="1100" height="246" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>',
            f'<rect width="1100" height="246" rx="20" fill="url(#grid)"/>',
            text(30, 36, "LIVE METRICS / 03", 12, THEME["cyan"], 700, 'class="mono" letter-spacing="1.6"'),
            text(30, 64, "Numbers from GitHub's API. Scope shown with each metric.", 16, THEME["muted"], 500)]
    positions = [(30, 88), (385, 88), (740, 88), (30, 158), (385, 158), (740, 158)]
    for (label, value, note), (x, y) in zip(metrics, positions):
        body.append(f'<rect x="{x}" y="{y}" width="330" height="58" rx="11" fill="{THEME["panel2"]}" stroke="{THEME["line"]}"/>')
        body.append(text(x + 14, y + 19, label, 10, THEME["muted"], 700, 'class="mono" letter-spacing="1"'))
        body.append(text(x + 14, y + 43, value, 20, THEME["text"], 700))
        body.append(text(x + 152, y + 42, note, 10, THEME["muted"], 450))
    body.append(text(30, 234, f'Public repositories: {username} · contributions: {stats["window_start"]} to {stats["today"]} · refreshed {stats["generated_at"][:10]} UTC', 9, THEME["muted"], 450, 'class="mono"'))
    return svg_document(1100, 246, "GitHub profile statistics", "Repository and follower counts, public repository stars, and contribution totals and streaks for the trailing 365 days.", "".join(body))


def make_languages(stats: dict[str, Any]) -> str:
    values = sorted(stats["languages"].items(), key=lambda pair: pair[1], reverse=True)[:6]
    total = sum(stats["languages"].values())
    body = [f'<rect width="1100" height="250" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>',
            f'<rect width="1100" height="250" rx="20" fill="url(#grid)"/>',
            text(30, 38, "LANGUAGE SIGNAL / 04", 12, THEME["cyan"], 700, 'class="mono" letter-spacing="1.6"'),
            text(30, 72, "Most-used languages by public source bytes.", 20, THEME["text"], 680)]
    if not values or total == 0:
        body.append(text(30, 132, "No language bytes were returned by the GitHub API.", 15, THEME["muted"]))
    else:
        body.append(f'<rect x="32" y="101" width="1036" height="12" rx="6" fill="{THEME["panel2"]}"/>')
        x, y = 32, 101
        for index, (language, size) in enumerate(values):
            width = max(22, (1036 * size / total))
            color = THEME["blue"] if index % 2 == 0 else THEME["cyan"]
            body.append(f'<rect x="{x}" y="{y}" width="{width:.2f}" height="12" rx="6" fill="{color}"/>')
            x += width
        y = 151
        for index, (language, size) in enumerate(values):
            col = index % 3
            row = index // 3
            x = 32 + col * 355
            y0 = y + row * 37
            percent = size * 100 / total
            color = THEME["blue"] if index % 2 == 0 else THEME["cyan"]
            body.append(f'<circle cx="{x + 5}" cy="{y0 - 4}" r="5" fill="{color}"/>')
            body.append(text(x + 18, y0, f"{language}  {percent:.1f}%", 13, THEME["text"], 550))
        body.append(text(32, 231, "Aggregated source bytes across owned public non-fork repositories; not commit counts.", 10, THEME["muted"], 450, 'class="mono"'))
    return svg_document(1100, 250, "Most-used programming languages", "Language proportions calculated from public source bytes in owned non-fork repositories.", "".join(body))


def make_contributions(stats: dict[str, Any]) -> str:
    day_map = {item["date"]: int(item["count"]) for item in stats["contributions"]["days"]}
    counts = [count for count in day_map.values()]
    maximum = max(counts, default=0)
    color_levels = ["#17212D", "#12384A", "#12616C", "#1B91A1", THEME["cyan"]]
    body = [f'<rect width="1200" height="222" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>',
            f'<rect width="1200" height="222" rx="20" fill="url(#grid)"/>',
            text(30, 38, "CONTRIBUTION MAP / 05", 12, THEME["cyan"], 700, 'class="mono" letter-spacing="1.6"'),
            text(30, 67, f'Public activity · trailing 365 days · {stats["window_start"]} — {stats["today"]}', 14, THEME["muted"], 500)]
    cell = 12
    gap = 4
    x0 = 34
    y0 = 91
    for index, (day_text, count) in enumerate(sorted(day_map.items())):
        day = date.fromisoformat(day_text)
        week = int((day - date.fromisoformat(stats["window_start"])).days + date.fromisoformat(stats["window_start"]).weekday()) // 7
        x = x0 + week * (cell + gap)
        y = y0 + day.weekday() * (cell + gap)
        level = 0 if count == 0 or maximum == 0 else min(4, 1 + int(4 * count / (maximum + 1)))
        delay = (week % 17) * 0.035
        body.append(
            f'<rect class="reveal" style="animation-delay:{delay:.3f}s" x="{x}" y="{y}" width="{cell}" height="{cell}" rx="3" '
            f'fill="{color_levels[level]}" aria-label="{day_text}: {count} contributions"><title>{day_text}: {count} contributions</title></rect>'
        )
    body.append(text(34, 207, "Less", 10, THEME["muted"]))
    for index, color in enumerate(color_levels):
        body.append(f'<rect x="{76 + index * 17}" y="197" width="11" height="11" rx="3" fill="{color}"/>')
    body.append(text(180, 207, "More", 10, THEME["muted"]))
    body.append(text(912, 207, f'{stats["contributions"]["total"]} contributions · GitHub GraphQL API', 10, THEME["muted"], 500, 'class="mono"'))
    return svg_document(1200, 222, "Contribution activity calendar", "Daily public GitHub contributions for the trailing 365 days. Motion is disabled for reduced-motion preferences.", "".join(body))


def make_activity(stats: dict[str, Any]) -> str:
    body = [f'<rect width="1100" height="300" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>',
            f'<rect width="1100" height="300" rx="20" fill="url(#grid)"/>',
            text(30, 38, "RECENT PUBLIC ACTIVITY / 06", 12, THEME["cyan"], 700, 'class="mono" letter-spacing="1.6"'),
            text(30, 66, "Latest events from the past 14 days.", 17, THEME["text"], 600)]
    activity = stats["activity"]
    if not activity:
        body.append(text(30, 115, "No public events were returned in this 14-day window.", 14, THEME["muted"]))
    else:
        y = 106
        for item in activity:
            event_type = re.sub(r"(?<!^)(?=[A-Z])", " ", item["type"]).replace("Event", "").strip()
            if item["count"] > 1:
                event_type += f' ×{item["count"]}'
            repo = item["repo"] or "GitHub"
            body.append(f'<circle cx="39" cy="{y - 5}" r="4" fill="{THEME["cyan"]}"/>')
            body.append(text(55, y, event_type, 13, THEME["text"], 600))
            body.append(f'<a href="{escape(item["url"])}">{text(225, y, repo, 12, THEME["blue"], 550, 'text-decoration="underline"')}</a>')
            body.append(text(948, y, item["date"], 11, THEME["muted"], 500, 'class="mono"'))
            y += 25
    body.append(text(30, 286, "Source: GitHub public events API · event list is capped by GitHub's public API.", 10, THEME["muted"], 450, 'class="mono"'))
    return svg_document(1100, 300, "Recent public GitHub activity", "Up to six recent GitHub event groups from the previous 14 days.", "".join(body))


def make_project_card(project: dict[str, Any], index: int) -> str:
    accent = THEME["blue"] if index % 2 == 0 else THEME["cyan"]
    feature_markup = []
    for row, feature in enumerate(project["features"]):
        feature_markup.append(f'<circle cx="36" cy="{137 + row * 25}" r="3" fill="{accent}"/>')
        feature_markup.append(wrap_svg_text(49, 142 + row * 25, feature, 92, 12, THEME["text"], 480, 15))
    description = wrap_svg_text(32, 103, project["description"], 100, 12, THEME["muted"])
    architecture = wrap_svg_text(878, 79, project["architecture"], 42, 11, THEME["text"], 550, 15)
    evidence = wrap_svg_text(878, 149, project["evidence"], 43, 11, THEME["muted"], 500, 15)
    body = f"""<rect width="1200" height="250" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>
  <rect width="1200" height="250" rx="20" fill="url(#grid)"/>
  <rect x="0" y="0" width="7" height="250" rx="4" fill="{accent}"/>
  {text(32, 37, project["eyebrow"], 11, accent, 700, 'class="mono" letter-spacing="1.5"')}
  {text(32, 77, project["name"], 29, THEME["text"], 740)}
  {description}
  {''.join(feature_markup)}
  <path d="M845 24V226" stroke="{THEME["line"]}"/>
  {text(878, 48, "ARCHITECTURE", 10, THEME["muted"], 700, 'class="mono" letter-spacing="1.4"')}
  {architecture}
  {text(878, 122, "VERIFIED SCOPE", 10, accent, 700, 'class="mono" letter-spacing="1.4"')}
  {evidence}
  {text(878, 230, "OPEN PROJECT  ↗", 10, accent, 700, 'class="mono" letter-spacing="1"')}"""
    return svg_document(1200, 250, f'{project["name"]} — {project["eyebrow"]}', project["description"], body)


def make_footer(profile: dict[str, Any]) -> str:
    body = f"""<rect width="1100" height="116" rx="20" fill="url(#bg)" stroke="{THEME["line"]}"/>
  <rect width="1100" height="116" rx="20" fill="url(#grid)"/>
  <path d="M30 58H154L180 32H298" stroke="{THEME["blue"]}" stroke-opacity=".55" fill="none"/>
  <path d="M802 81H924L948 57H1070" stroke="{THEME["cyan"]}" stroke-opacity=".55" fill="none"/>
  <circle class="pulse" cx="155" cy="58" r="3" fill="{THEME["cyan"]}"/>
  <circle class="pulse" cx="948" cy="57" r="3" fill="{THEME["blue"]}"/>
  {text(550, 52, "Thanks for exploring my work.", 20, THEME["text"], 680, 'text-anchor="middle"')}
  {text(550, 80, profile["footer"], 13, THEME["muted"], 500, 'text-anchor="middle"')}"""
    return svg_document(1100, 116, "Open to entry-level IT opportunities", profile["footer"], body)


def markdown_readme(profile: dict[str, Any]) -> str:
    projects = profile["projects"]
    project_images = "\n\n".join(
        f'[![{escape(project["name"])} project card](assets/projects/{project["name"].lower()}.svg)]({project["repository"]})'
        for project in projects
    )
    project_summaries = "\n\n".join(
        f'### [{escape(project["name"])}]({project["repository"]})\n\n{escape(project["description"])}\n\n'
        f'**Architecture:** {escape(project["architecture"])}<br>\n'
        f'**Evidence and limits:** {escape(project["evidence"])}'
        for project in projects
    )
    certifications = "\n".join(f"- {escape(item)}" for item in profile["certifications"])
    career_interests = "\n".join(f"- {escape(item)}" for item in profile["career_interests"])
    username = profile["username"]
    return f"""<!-- Generated by scripts/generate_profile.py. Edit config/profile.json instead. -->
<p align="center">
  <img src="assets/banner.svg" alt="{escape(profile["name"])} — {escape(profile["headline"])}. {escape(profile["tagline"])}" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/{username}">GitHub</a>
  &nbsp;·&nbsp;
  <a href="{escape(profile["portfolio"])}">Portfolio</a>
  &nbsp;·&nbsp;
  <a href="https://github.com/{username}?tab=repositories">Public projects</a>
</p>

<p align="center">
  <strong>{escape(profile["headline"])}</strong><br />
  {escape(profile["tagline"])}
</p>

<p align="center">
  <img src="assets/about.svg" alt="About me: {escape(profile["about"])} Career interests: {escape(", ".join(profile["career_interests"]))} Availability: {escape(profile["availability"])}" width="100%" />
</p>

## About me

{escape(profile["about"])}

### Career interests

{career_interests}

**Availability:** {escape(profile["availability"])}

<p align="center">
  <img src="assets/tech-stack.svg" alt="Technical skills and tools across programming languages, AI, backend, data, frontend, cloud and development tooling" width="100%" />
</p>

## Selected work

{project_images}

{project_summaries}

## GitHub activity

<p align="center">
  <img src="assets/stats.svg" alt="Live GitHub profile statistics with metric scope and time period" width="100%" />
</p>

<p align="center">
  <img src="assets/languages.svg" alt="Programming language proportions by public source bytes" width="100%" />
</p>

<p align="center">
  <img src="assets/contributions.svg" alt="Animated GitHub contribution calendar for the trailing year" width="100%" />
</p>

<p align="center">
  <img src="assets/activity.svg" alt="Recent public GitHub activity for the past 14 days" width="100%" />
</p>

## Certifications & training

{certifications}

<p align="center">
  <img src="assets/footer.svg" alt="{escape(profile["footer"])}" width="100%" />
</p>

<sub>Metrics are generated from GitHub's REST and GraphQL APIs. Contribution totals and streaks cover the trailing 365 days; recent events cover the prior 14 days. Language shares use source bytes from owned public non-fork repositories. Data refreshes daily and can be refreshed manually with GitHub Actions.</sub>
"""


def write_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def generate(config_path: Path, output_root: Path, token: str, today: date | None = None) -> list[Path]:
    profile = load_config(config_path)
    today = today or datetime.now(timezone.utc).date()
    stats = fetch_user_data(profile["username"], token, today)
    avatar_bytes = None
    saved_avatar = None
    if profile.get("saved_banner_avatar"):
        saved_avatar = load_saved_avatar(config_path.parent / profile["saved_banner_avatar"])
    else:
        avatar_bytes, avatar_type = request_bytes(profile["avatar_url"], token)
        if avatar_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise RuntimeError(f"Unsupported GitHub profile image type: {avatar_type}")
    assets = output_root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    generated = {
        assets / "banner.svg": make_banner(profile, avatar_bytes, saved_avatar=saved_avatar),
        assets / "about.svg": make_about(profile),
        assets / "tech-stack.svg": make_tech_stack(profile),
        assets / "stats.svg": make_stats(stats, profile["username"]),
        assets / "languages.svg": make_languages(stats),
        assets / "contributions.svg": make_contributions(stats),
        assets / "activity.svg": make_activity(stats),
        assets / "footer.svg": make_footer(profile),
    }
    for path, content in generated.items():
        ET.fromstring(content)
        write_file(path, content)
        outputs.append(path)
    for index, project in enumerate(profile["projects"]):
        path = assets / "projects" / f'{project["name"].lower()}.svg'
        content = make_project_card(project, index)
        ET.fromstring(content)
        write_file(path, content)
        outputs.append(path)
    readme = output_root / "README.md"
    write_file(readme, markdown_readme(profile))
    outputs.append(readme)
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "profile.json")
    parser.add_argument("--output", type=Path, default=ROOT)
    arguments = parser.parse_args()
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_ENTERPRISE_TOKEN", "")
    try:
        outputs = generate(arguments.config, arguments.output, token)
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"profile generation failed: {error}", file=sys.stderr)
        return 1
    for path in outputs:
        print(path.relative_to(arguments.output.resolve()).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
